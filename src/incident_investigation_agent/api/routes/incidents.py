"""Case file routes. They validate input, call the repository, and return DTOs."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from incident_investigation_agent.api.dependencies import get_db, get_principal
from incident_investigation_agent.api.schemas import (
    EvidenceCreate,
    IncidentCreate,
    IncidentDetail,
    IncidentOut,
    IncidentPage,
    IncidentPatch,
    RunOut,
    Status,
)
from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.db.models import Approval, utcnow
from incident_investigation_agent.domain.access import Principal
from incident_investigation_agent.services.cost import cost_text
from incident_investigation_agent.repositories.cases import (
    CASE_PAGE_SIZE,
    active_run,
    add_evidence,
    approvals_for,
    clean_related,
    enqueue_outbox,
    evidence_for,
    get_incident,
    hypotheses_for,
    steps_for,
    timeline_for,
    incident_counts,
    list_incidents,
    move_status,
    open_incident,
    queue_run,
    queued_company_count,
    queued_run_count,
    replace_related,
    runs_for,
    status_changes_for,
)
from incident_investigation_agent.services.export import render_markdown
from incident_investigation_agent.services.queue_wake import notify_queued

router = APIRouter()
log = logging.getLogger("incident_investigation_agent.api")


@router.get("/api/incidents", response_model=IncidentPage)
def incidents(
    status: Status | None = None,
    before: datetime | None = None,
    before_id: uuid.UUID | None = None,
    session: Session = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    if (before is None) != (before_id is None):
        raise HTTPException(
            status_code=422,
            detail="The next page needs both a start time and a case id.",
        )
    if before is not None and before.tzinfo is None:
        before = before.replace(tzinfo=timezone.utc)
    cases, more = list_incidents(
        session,
        principal.list_scope(),
        status=status,
        before=before,
        before_id=before_id,
        limit=CASE_PAGE_SIZE,
    )
    last = cases[-1] if more and cases else None
    return {
        "cases": cases,
        "next_before": last.started_at if last is not None else None,
        "next_before_id": last.id if last is not None else None,
    }


@router.get("/api/incidents/counts")
def counts(
    session: Session = Depends(get_db),
    principal: Principal = Depends(get_principal),
) -> dict[str, int]:
    return incident_counts(session, principal.list_scope())


@router.post("/api/incidents", response_model=IncidentOut, status_code=201)
def create_incident(
    body: IncidentCreate,
    request: Request,
    session: Session = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    if not principal.may_access(body.service):
        raise HTTPException(status_code=403, detail="You cannot open a case for this service.")
    settings: Settings = request.app.state.settings
    related = _related(principal, body.service, body.related_services, settings.max_related_services)
    started = body.started_at or utcnow()
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    return open_incident(
        session,
        title=body.title,
        summary=body.summary,
        service=body.service,
        severity=body.severity,
        started_at=started,
        opened_by=principal.subject,
        opened_by_name=principal.name,
        related=related,
    )


@router.get("/api/incidents/{incident_id}", response_model=IncidentDetail)
def incident_detail(
    incident_id: uuid.UUID,
    session: Session = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    return _detail(session, _require(session, incident_id, principal))


@router.get("/api/incidents/{incident_id}/report.md")
def export_report(
    incident_id: uuid.UUID,
    session: Session = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    incident = _require(session, incident_id, principal)
    body = render_markdown(_detail(session, incident))
    return Response(content=body, media_type="text/markdown; charset=utf-8")


@router.post("/api/incidents/{incident_id}/approvals/{approval_id}/execute")
def execute_approval(
    incident_id: uuid.UUID,
    approval_id: uuid.UUID,
    session: Session = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    """Refuse. A waiting rollback is a record, not a command this product can run."""
    incident = _require(session, incident_id, principal)
    row = session.get(Approval, approval_id)
    if row is None or row.incident_id != incident.id:
        raise HTTPException(status_code=404, detail="Suggestion not found.")
    raise HTTPException(
        status_code=409,
        detail="This product does not execute a rollback. A person does that outside this case.",
    )


@router.patch("/api/incidents/{incident_id}", response_model=IncidentOut)
def update_incident(
    incident_id: uuid.UUID,
    body: IncidentPatch,
    request: Request,
    session: Session = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    incident = _require(session, incident_id, principal)
    if body.status is not None:
        _mark(session, incident, body.status, principal)
    if body.severity is not None:
        incident.severity = body.severity
    if body.summary is not None:
        incident.summary = body.summary
    if body.related_services is not None:
        settings: Settings = request.app.state.settings
        replace_related(
            session,
            incident,
            _related(principal, incident.service, body.related_services, settings.max_related_services),
        )
    incident.updated_at = utcnow()
    session.flush()
    return incident


@router.post(
    "/api/incidents/{incident_id}/evidence",
    response_model=IncidentDetail,
    status_code=201,
)
def create_evidence(
    incident_id: uuid.UUID,
    body: EvidenceCreate,
    session: Session = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    incident = _require(session, incident_id, principal)
    add_evidence(
        session,
        incident.id,
        kind=body.kind,
        summary=body.summary,
        source=_actor(principal),
    )
    incident.updated_at = utcnow()
    session.flush()
    return _detail(session, incident)


@router.post(
    "/api/incidents/{incident_id}/investigate",
    response_model=RunOut,
    status_code=202,
)
def investigate(
    incident_id: uuid.UUID,
    request: Request,
    session: Session = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    incident = _require(session, incident_id, principal)
    if incident.status == "resolved":
        raise HTTPException(status_code=409, detail="This case is resolved.")
    if active_run(session, incident.id) is not None:
        raise HTTPException(
            status_code=409,
            detail="An investigation is already running for this case.",
        )
    settings: Settings = request.app.state.settings
    waiting = queued_run_count(session, incident.service)
    if waiting >= settings.max_queued_runs:
        log.info(
            "investigation refused case=%s service=%s reason=queue_full queued=%s",
            incident.id,
            incident.service,
            waiting,
        )
        raise HTTPException(
            status_code=429,
            detail=(
                "The investigation queue for this service is full. "
                "Wait for a run to start, then try again."
            ),
        )
    if queued_company_count(session) >= settings.max_queued_company:
        log.info(
            "investigation refused case=%s service=%s reason=company_queue_full",
            incident.id,
            incident.service,
        )
        raise HTTPException(
            status_code=429,
            detail=(
                "The investigation queue is full. "
                "Wait for a run to start, then try again."
            ),
        )
    model_name = settings.active_model()
    try:
        run = queue_run(
            session,
            incident,
            provider=settings.model_provider,
            model_name=model_name,
            requested_by=principal.subject,
            requested_by_name=principal.name,
        )
    except IntegrityError:
        session.rollback()
        raise HTTPException(
            status_code=409,
            detail="An investigation is already running for this case.",
        ) from None
    log.info(
        "investigation queued case=%s run=%s service=%s",
        incident.id,
        run.id,
        incident.service,
    )
    if settings.nats_url:
        enqueue_outbox(session, run.id)
        request.state.handoff_run_id = run.id
    else:
        notify_queued(session)
    return run


def _detail(session: Session, incident):
    clock = timeline_for(session, incident.id)
    return {
        "id": incident.id,
        "title": incident.title,
        "summary": incident.summary,
        "service": incident.service,
        "severity": incident.severity,
        "status": incident.status,
        "started_at": incident.started_at,
        "created_at": incident.created_at,
        "updated_at": incident.updated_at,
        "opened_by": incident.opened_by,
        "opened_by_name": incident.opened_by_name,
        "mitigated_by": incident.mitigated_by,
        "mitigated_by_name": incident.mitigated_by_name,
        "mitigated_at": incident.mitigated_at,
        "resolved_by": incident.resolved_by,
        "resolved_by_name": incident.resolved_by_name,
        "resolved_at": incident.resolved_at,
        "related_services": list(incident.related_services),
        "status_changes": [
            {
                "id": change.id,
                "from_status": change.from_status,
                "to_status": change.to_status,
                "actor": change.actor,
                "actor_name": change.actor_name,
                "changed_at": change.changed_at,
            }
            for change in status_changes_for(session, incident.id)
        ],
        "evidence": [
            {
                "id": item.id,
                "kind": item.kind,
                "summary": item.summary,
                "source": item.source,
                "recorded_at": item.recorded_at,
                "observed_at": item.observed_at,
            }
            for item in evidence_for(session, incident.id)
        ],
        "hypotheses": [
            {
                "id": row.id,
                "run_id": row.run_id,
                "role": row.role,
                "text": row.body,
                "confidence": row.confidence,
                "status": row.status,
                "evidence_ids": [link.evidence_id for link in row.links],
                "created_at": row.created_at,
            }
            for row in hypotheses_for(session, incident.id)
        ],
        "timeline": [
            {
                "id": row.id,
                "kind": row.kind,
                "summary": row.summary,
                "observed_at": row.observed_at,
                "evidence_id": row.evidence_id,
            }
            for row in clock
            if row.kind != "gap"
        ],
        "gap": next((row.summary for row in clock if row.kind == "gap"), None),
        "steps": [
            {
                "id": row.id,
                "run_id": row.run_id,
                "name": row.name,
                "arguments": row.arguments,
                "status": row.status,
                "error": row.error,
                "evidence_id": row.evidence_id,
            }
            for row in steps_for(session, incident.id)
        ],
        "approvals": [
            {
                "id": row.id,
                "run_id": row.run_id,
                "action": row.action,
                "target": row.target,
                "status": row.status,
            }
            for row in approvals_for(session, incident.id)
        ],
        "runs": [
            {
                "id": run.id,
                "status": run.status,
                "provider": run.provider,
                "model_name": run.model_name,
                "report": run.report,
                "error": run.error,
                "created_at": run.created_at,
                "started_at": run.started_at,
                "finished_at": run.finished_at,
                "requested_by": run.requested_by,
                "requested_by_name": run.requested_by_name,
                "input_tokens": run.input_tokens,
                "output_tokens": run.output_tokens,
                "cost_usd": cost_text(run.cost_usd),
            }
            for run in runs_for(session, incident.id)
        ],
    }


def _related(principal: Principal, owner: str, names: list[str], limit: int) -> list[str]:
    try:
        cleaned = clean_related(owner, names, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    for name in cleaned:
        if not principal.may_access(name):
            raise HTTPException(status_code=403, detail="You cannot open a case for this service.")
    return cleaned


def _actor(principal: Principal) -> str:
    """Name and login, so a note shows who wrote it."""
    name = principal.name.strip()
    subject = principal.subject.strip()
    if name and subject and name != subject:
        label = f"{name} ({subject})"
    else:
        label = name or subject or "operator"
    return label[:200]


def _mark(session: Session, incident, status: str, principal: Principal) -> None:
    """A person may close a case. They cannot reopen it or claim the worker's status."""
    if incident.status == "resolved":
        raise HTTPException(status_code=409, detail="This case is resolved.")
    if status not in {"mitigated", "resolved"}:
        raise HTTPException(
            status_code=409,
            detail="A person can only mark a case mitigated or resolved.",
        )
    if status == incident.status:
        raise HTTPException(status_code=409, detail="This case is already mitigated.")
    move_status(
        session,
        incident,
        status,
        actor=principal.subject,
        actor_name=principal.name,
    )
    if status == "mitigated":
        incident.mitigated_by = principal.subject
        incident.mitigated_by_name = principal.name
        incident.mitigated_at = utcnow()
    else:
        incident.resolved_by = principal.subject
        incident.resolved_by_name = principal.name
        incident.resolved_at = utcnow()


def _require(session: Session, incident_id: uuid.UUID, principal: Principal):
    incident = get_incident(session, incident_id)
    if incident is None or not principal.may_access(incident.service):
        raise HTTPException(status_code=404, detail="Case not found.")
    return incident
