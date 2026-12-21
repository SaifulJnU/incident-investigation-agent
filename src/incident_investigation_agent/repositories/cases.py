"""Read and write the case file stored in Postgres."""

from __future__ import annotations

import re
import uuid
from datetime import datetime

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session, selectinload, sessionmaker

from incident_investigation_agent.db.models import (
    Approval,
    EvidenceItem,
    Hypothesis,
    HypothesisEvidence,
    Incident,
    OutboxMessage,
    TimelineEvent,
    ToolStep,
    IncidentService,
    InvestigationRun,
    StatusChange,
    utcnow,
)
from incident_investigation_agent.domain.evidence import Evidence, earliest_observed


ACTIVE_RUN = ("queued", "running")
# One transaction lock for every Investigate that might insert a queued row.
# Held until that request commits, so two callers cannot both pass the cap.
QUEUE_LOCK_KEY = 48291001
_SERVICE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,118}$")


def lock_queue(session: Session) -> None:
    """Hold the queue lock until this transaction ends.

    Investigate counts waiting runs and then inserts. A worker counts running
    runs and then claims. The same lock keeps those two decisions from both
    passing.
    """
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        session.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": QUEUE_LOCK_KEY},
        )


def clean_related(owner: str, names: list[str], *, limit: int) -> list[str]:
    """Keep each related service once, drop the owner, and stop past the cap."""
    cleaned: list[str] = []
    for raw in names:
        name = raw.strip()
        if not name or name == owner:
            continue
        if not _SERVICE_NAME.fullmatch(name):
            raise ValueError(
                "A service name must start with a letter or digit and use only "
                "letters, digits, dots, underscores, or hyphens."
            )
        if name in cleaned:
            continue
        cleaned.append(name)
    if len(cleaned) > limit:
        raise ValueError(f"A case can name at most {limit} related services.")
    return cleaned


class DbCaseStore:
    """Same add/list surface as the CLI case file, backed by Postgres."""

    def __init__(self, factory: sessionmaker[Session], incident_id: uuid.UUID) -> None:
        self.factory = factory
        self.incident_id = incident_id

    def add(self, kind: str, summary: str, source: str) -> Evidence:
        with self.factory() as session:
            text = summary.strip()
            item = EvidenceItem(
                incident_id=self.incident_id,
                kind=kind.strip().lower(),
                summary=text,
                source=(source or "operator").strip(),
                recorded_at=utcnow(),
                observed_at=earliest_observed(text),
            )
            session.add(item)
            session.commit()
            return _evidence(item)

    def list(self) -> list[Evidence]:
        with self.factory() as session:
            rows = session.scalars(
                select(EvidenceItem)
                .where(EvidenceItem.incident_id == self.incident_id)
                .order_by(EvidenceItem.recorded_at)
            ).all()
            return [_evidence(row) for row in rows]


CASE_STATUSES = ("open", "investigating", "mitigated", "resolved")
# One response from the case list. The next page starts before the last row.
CASE_PAGE_SIZE = 50


def list_incidents(
    session: Session,
    services: frozenset[str] | None = None,
    status: str | None = None,
    *,
    before: datetime | None = None,
    before_id: uuid.UUID | None = None,
    limit: int = CASE_PAGE_SIZE,
) -> tuple[list[Incident], bool]:
    """Newest start time first. A second case with the same start follows by id.

    `before` and `before_id` together are the last case already shown. The extra
    row is not returned; it only says whether another page exists.
    """
    statement = (
        select(Incident)
        .options(selectinload(Incident.service_links))
        .order_by(Incident.started_at.desc(), Incident.id.desc())
    )
    if services is not None:
        if not services:
            return [], False
        statement = statement.where(Incident.service.in_(services))
    if status is not None:
        statement = statement.where(Incident.status == status)
    if before is not None and before_id is not None:
        statement = statement.where(
            or_(
                Incident.started_at < before,
                and_(Incident.started_at == before, Incident.id < before_id),
            )
        )
    rows = list(session.scalars(statement.limit(limit + 1)).all())
    more = len(rows) > limit
    return rows[:limit], more


def incident_counts(session: Session, services: frozenset[str] | None = None) -> dict[str, int]:
    counts = {name: 0 for name in CASE_STATUSES}
    if services is not None and not services:
        counts["all"] = 0
        return counts
    statement = select(Incident.status, func.count()).group_by(Incident.status)
    if services is not None:
        statement = statement.where(Incident.service.in_(services))
    for status, count in session.execute(statement):
        counts[str(status)] = int(count)
    counts["all"] = sum(counts[name] for name in CASE_STATUSES)
    return counts


def get_incident(session: Session, incident_id: uuid.UUID) -> Incident | None:
    return session.get(Incident, incident_id)


def incident_for_pagerduty(session: Session, incident_id: str) -> Incident | None:
    """The case already opened for this PagerDuty incident, if one exists."""
    if not incident_id:
        return None
    return session.scalars(
        select(Incident).where(Incident.pagerduty_incident_id == incident_id)
    ).first()


def incident_for_slack(session: Session, message_id: str) -> Incident | None:
    """The case already opened for this Slack message, if one exists."""
    if not message_id:
        return None
    return session.scalars(
        select(Incident).where(Incident.slack_message_id == message_id)
    ).first()


def hypotheses_for(session: Session, incident_id: uuid.UUID) -> list[Hypothesis]:
    rows = list(
        session.scalars(
            select(Hypothesis)
            .where(Hypothesis.incident_id == incident_id)
            .options(selectinload(Hypothesis.links))
            .order_by(Hypothesis.created_at, Hypothesis.id)
        ).all()
    )
    rows.sort(key=lambda row: (0 if row.role == "leading" else 1, row.created_at, str(row.id)))
    return rows


def timeline_for(session: Session, incident_id: uuid.UUID) -> list[TimelineEvent]:
    return list(
        session.scalars(
            select(TimelineEvent)
            .where(TimelineEvent.incident_id == incident_id)
            .order_by(TimelineEvent.position, TimelineEvent.observed_at, TimelineEvent.id)
        ).all()
    )


def save_timeline(session: Session, incident_id, run_id, events, sentence: str | None) -> None:
    """Write the clock. An evidence id that is not on this case is left empty."""
    valid = set(
        session.scalars(select(EvidenceItem.id).where(EvidenceItem.incident_id == incident_id)).all()
    )
    for position, event in enumerate(events):
        evidence_id = _evidence_id(event.evidence_id, valid)
        session.add(
            TimelineEvent(
                incident_id=incident_id,
                run_id=run_id,
                evidence_id=evidence_id,
                observed_at=event.observed_at,
                kind=event.kind if event.kind in {"change", "error", "other"} else "other",
                summary=event.summary[:2000],
                position=position,
            )
        )
    if sentence:
        moment = events[-1].observed_at if events else utcnow()
        session.add(
            TimelineEvent(
                incident_id=incident_id,
                run_id=run_id,
                evidence_id=None,
                observed_at=moment,
                kind="gap",
                summary=sentence[:2000],
                position=len(events),
            )
        )


def _evidence_id(raw: str, valid: set[uuid.UUID]) -> uuid.UUID | None:
    try:
        evidence_id = uuid.UUID(str(raw))
    except ValueError:
        return None
    if evidence_id not in valid:
        return None
    return evidence_id


def enqueue_outbox(session: Session, run_id) -> OutboxMessage:
    """Remember a run that still needs a JetStream message. Same transaction as the insert."""
    row = OutboxMessage(run_id=run_id, created_at=utcnow())
    session.add(row)
    session.flush()
    return row


def pending_outbox(session: Session) -> list[OutboxMessage]:
    return list(
        session.scalars(
            select(OutboxMessage)
            .where(OutboxMessage.published_at.is_(None))
            .order_by(OutboxMessage.created_at, OutboxMessage.id)
        ).all()
    )


def mark_outbox_published(session: Session, run_id) -> None:
    row = session.scalar(select(OutboxMessage).where(OutboxMessage.run_id == run_id))
    if row is not None and row.published_at is None:
        row.published_at = utcnow()


def steps_for(session: Session, incident_id) -> list[ToolStep]:
    return list(
        session.scalars(
            select(ToolStep)
            .where(ToolStep.incident_id == incident_id)
            .order_by(ToolStep.position, ToolStep.created_at, ToolStep.id)
        ).all()
    )


def find_step(session: Session, run_id, name: str, arguments: str) -> ToolStep | None:
    return session.scalar(
        select(ToolStep).where(
            ToolStep.run_id == run_id,
            ToolStep.name == name,
            ToolStep.arguments == arguments,
        )
    )


def save_step(
    session: Session,
    incident_id,
    run_id,
    *,
    name: str,
    arguments: str,
    status: str,
    error: str,
    evidence_id,
) -> ToolStep:
    """Store one finished call. A second save of the same call leaves the first row."""
    existing = find_step(session, run_id, name, arguments)
    if existing is not None:
        return existing
    position = session.scalar(
        select(func.count()).select_from(ToolStep).where(ToolStep.run_id == run_id)
    )
    evidence = _evidence_id(evidence_id, set(
        session.scalars(select(EvidenceItem.id).where(EvidenceItem.incident_id == incident_id)).all()
    ))
    row = ToolStep(
        incident_id=incident_id,
        run_id=run_id,
        name=name[:80],
        arguments=arguments,
        status=status if status in {"completed", "failed"} else "failed",
        error=(error or "")[:2000],
        evidence_id=evidence,
        position=int(position or 0),
        created_at=utcnow(),
    )
    session.add(row)
    session.flush()
    return row


def approvals_for(session: Session, incident_id) -> list[Approval]:
    return list(
        session.scalars(
            select(Approval)
            .where(Approval.incident_id == incident_id)
            .order_by(Approval.created_at, Approval.id)
        ).all()
    )


def save_approval(session: Session, incident_id, run_id, *, action: str, target: str) -> Approval | None:
    """Store one waiting rollback. A second suggestion for the same run is ignored."""
    if action != "rollback":
        return None
    existing = session.scalar(select(Approval).where(Approval.run_id == run_id))
    if existing is not None:
        return existing
    row = Approval(
        incident_id=incident_id,
        run_id=run_id,
        action="rollback",
        target=(target or "")[:200],
        status="waiting",
        created_at=utcnow(),
    )
    session.add(row)
    session.flush()
    return row


def save_hypotheses(session: Session, incident_id, run_id, drafts) -> None:
    """Write hypothesis rows. An evidence id that is not on this case is dropped."""
    valid = set(
        session.scalars(select(EvidenceItem.id).where(EvidenceItem.incident_id == incident_id)).all()
    )
    for draft in drafts:
        role = draft.role if draft.role in {"leading", "alternative"} else "leading"
        confidence = draft.confidence if draft.confidence in {"low", "medium", "high"} else "low"
        body = (draft.text or "").strip()
        if not body:
            body = (
                "The evidence for this alternative is missing."
                if role == "alternative"
                else "The evidence for this cause is missing."
            )
        row = Hypothesis(
            incident_id=incident_id,
            run_id=run_id,
            role=role,
            body=body,
            confidence=confidence,
            status="hypothesis",
            created_at=utcnow(),
        )
        session.add(row)
        session.flush()
        seen: set[uuid.UUID] = set()
        position = 0
        for raw in draft.evidence_ids:
            try:
                evidence_id = uuid.UUID(str(raw))
            except ValueError:
                continue
            if evidence_id not in valid or evidence_id in seen:
                continue
            seen.add(evidence_id)
            session.add(
                HypothesisEvidence(
                    hypothesis_id=row.id,
                    evidence_id=evidence_id,
                    position=position,
                )
            )
            position += 1
        if position == 0:
            row.confidence = "low"
            if not body.startswith("The evidence for this"):
                missing = (
                    "The evidence for this alternative is missing."
                    if role == "alternative"
                    else "The evidence for this cause is missing."
                )
                row.body = missing


def evidence_for(session: Session, incident_id: uuid.UUID) -> list[EvidenceItem]:
    return list(
        session.scalars(
            select(EvidenceItem)
            .where(EvidenceItem.incident_id == incident_id)
            .order_by(EvidenceItem.recorded_at)
        ).all()
    )


def runs_for(session: Session, incident_id: uuid.UUID) -> list[InvestigationRun]:
    return list(
        session.scalars(
            select(InvestigationRun)
            .where(InvestigationRun.incident_id == incident_id)
            .order_by(InvestigationRun.created_at.desc())
        ).all()
    )


def queued_run_count(session: Session, service: str) -> int:
    """How many runs are waiting for this service. On Postgres, the count waits out any insert still in flight."""
    lock_queue(session)
    value = session.scalar(
        select(func.count())
        .select_from(InvestigationRun)
        .join(Incident, Incident.id == InvestigationRun.incident_id)
        .where(
            InvestigationRun.status == "queued",
            Incident.service == service,
        )
    )
    return int(value or 0)


def queued_company_count(session: Session) -> int:
    """How many runs are waiting for the whole company."""
    value = session.scalar(
        select(func.count())
        .select_from(InvestigationRun)
        .where(InvestigationRun.status == "queued")
    )
    return int(value or 0)


def running_run_count(session: Session) -> int:
    """How many runs are in flight. A queued run does not count."""
    value = session.scalar(
        select(func.count())
        .select_from(InvestigationRun)
        .where(InvestigationRun.status == "running")
    )
    return int(value or 0)


def active_run(session: Session, incident_id: uuid.UUID) -> InvestigationRun | None:
    return session.scalars(
        select(InvestigationRun)
        .where(
            InvestigationRun.incident_id == incident_id,
            InvestigationRun.status.in_(ACTIVE_RUN),
        )
        .limit(1)
    ).first()


def open_incident(
    session: Session,
    *,
    title: str,
    summary: str,
    service: str,
    severity: str,
    started_at: datetime,
    opened_by: str = "",
    opened_by_name: str = "",
    related: list[str] | None = None,
    pagerduty_incident_id: str | None = None,
    slack_message_id: str | None = None,
) -> Incident:
    incident = Incident(
        title=title,
        summary=summary,
        service=service,
        severity=severity,
        status="open",
        started_at=started_at,
        created_at=utcnow(),
        updated_at=utcnow(),
        opened_by=opened_by,
        opened_by_name=opened_by_name,
        pagerduty_incident_id=pagerduty_incident_id,
        slack_message_id=slack_message_id,
    )
    session.add(incident)
    session.flush()
    incident.service_links.append(
        IncidentService(
            incident_id=incident.id,
            service=service,
            role="owner",
        )
    )
    for name in related or []:
        incident.service_links.append(
            IncidentService(
                incident_id=incident.id,
                service=name,
                role="related",
            )
        )
    session.add(
        StatusChange(
            incident_id=incident.id,
            from_status=None,
            to_status="open",
            actor=(opened_by or "")[:200],
            actor_name=(opened_by_name or "")[:200],
            changed_at=incident.created_at,
        )
    )
    session.flush()
    return incident


def replace_related(session: Session, incident: Incident, names: list[str]) -> None:
    """Replace the related services. The owner row stays."""
    owner = [row for row in list(incident.service_links) if row.role == "owner"]
    if not owner:
        owner = [
            IncidentService(
                incident_id=incident.id,
                service=incident.service,
                role="owner",
            )
        ]
        session.add(owner[0])
    incident.service_links = owner + [
        IncidentService(incident_id=incident.id, service=name, role="related")
        for name in names
    ]
    session.flush()


def move_status(
    session: Session,
    incident: Incident,
    status: str,
    *,
    actor: str,
    actor_name: str,
    at: datetime | None = None,
) -> bool:
    """Append one status edit. The same status again writes nothing."""
    if incident.status == status:
        return False
    when = at or utcnow()
    session.add(
        StatusChange(
            incident_id=incident.id,
            from_status=incident.status,
            to_status=status,
            actor=(actor or "")[:200],
            actor_name=(actor_name or "")[:200],
            changed_at=when,
        )
    )
    incident.status = status
    incident.updated_at = when
    return True


def status_changes_for(session: Session, incident_id: uuid.UUID) -> list[StatusChange]:
    return list(
        session.scalars(
            select(StatusChange)
            .where(StatusChange.incident_id == incident_id)
            .order_by(StatusChange.changed_at, StatusChange.id)
        ).all()
    )


def add_evidence(
    session: Session,
    incident_id: uuid.UUID,
    *,
    kind: str,
    summary: str,
    source: str,
) -> EvidenceItem:
    item = EvidenceItem(
        incident_id=incident_id,
        kind=kind,
        summary=summary,
        source=source,
        recorded_at=utcnow(),
        observed_at=earliest_observed(summary),
    )
    session.add(item)
    session.flush()
    return item


def queue_run(
    session: Session,
    incident: Incident,
    *,
    provider: str,
    model_name: str,
    requested_by: str = "",
    requested_by_name: str = "",
) -> InvestigationRun:
    run = InvestigationRun(
        incident_id=incident.id,
        status="queued",
        provider=provider,
        model_name=model_name,
        requested_by=requested_by,
        requested_by_name=requested_by_name,
        created_at=utcnow(),
    )
    session.add(run)
    session.flush()
    return run


def _evidence(item: EvidenceItem) -> Evidence:
    recorded = item.recorded_at
    stamp = recorded.isoformat() if isinstance(recorded, datetime) else str(recorded)
    observed = item.observed_at
    observed_stamp = observed.isoformat() if isinstance(observed, datetime) else ""
    return Evidence(
        kind=item.kind,
        summary=item.summary,
        source=item.source,
        recorded_at=stamp,
        id=str(item.id),
        observed_at=observed_stamp,
    )
