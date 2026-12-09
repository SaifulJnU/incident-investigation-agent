"""Claim a queued run, ask the agent, and store the incident note."""

from __future__ import annotations

import logging
import time
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.core.logging import bind_investigation
from incident_investigation_agent.core.tracing import fail_span, inside_span, investigation_span
from incident_investigation_agent.db.models import Incident, InvestigationRun, WorkerBeat, utcnow
from incident_investigation_agent.db.session import database_ready
from incident_investigation_agent.infrastructure.redact import configured_secrets, redact
from incident_investigation_agent.repositories.cases import (
    DbCaseStore,
    lock_queue,
    move_status,
    running_run_count,
)
from incident_investigation_agent.services.cost import clear_usage, cost_usd, take_usage
from incident_investigation_agent.services.heartbeat import worker_alive
from incident_investigation_agent.services.agent import investigate_case
from incident_investigation_agent.services.approval import record_approval
from incident_investigation_agent.services.hypothesis import record_hypotheses
from incident_investigation_agent.services.steps import StepBook, reset_steps, use_steps
from incident_investigation_agent.services.timeline import align_note, record_timeline
from incident_investigation_agent.infrastructure.connectors.catalog import word_labels
from incident_investigation_agent.services.gather import SearchBatch, gather
from incident_investigation_agent.domain.evidence import EvidenceStore
from incident_investigation_agent.services.report import (
    BRIEF_TAIL,
    IncidentBrief,
    case_started_at,
    investigation_prompt,
    keep_note,
)

log = logging.getLogger("incident_investigation_agent.worker")

TIMEOUT_ERROR = "This run passed the time limit before it finished."
WORKER_STOPPED_ERROR = "The worker stopped before this run finished."

_ABANDONED_ERROR = {
    "timeout": TIMEOUT_ERROR,
    "worker-stopped": WORKER_STOPPED_ERROR,
}


def release_stale_runs(session: Session, *, older_than_minutes: int) -> int:
    """Fail runs a crashed worker left behind.

    A crash does not get a stop signal, so the row stays ``running`` until
    this cutoff. The unique active-run index then refuses a new investigation.
    """
    cutoff = utcnow() - timedelta(minutes=older_than_minutes)
    runs = list(
        session.scalars(
            select(InvestigationRun).where(
                InvestigationRun.status == "running",
                InvestigationRun.started_at.is_not(None),
                InvestigationRun.started_at < cutoff,
            )
        ).all()
    )
    return _fail_abandoned(session, runs, reason="timeout")


def release_orphaned_runs(session: Session) -> int:
    """Fail running rows whose worker heartbeat is missing or stale.

    A live worker that is stuck still has a fresh heartbeat. That run waits
    until ``RUN_TIMEOUT_MINUTES``. A process that died frees its slot on the
    next loop, because the row names a heartbeat that is gone.
    """
    runs = list(
        session.scalars(
            select(InvestigationRun).where(
                InvestigationRun.status == "running",
                InvestigationRun.worker_name != "",
            )
        ).all()
    )
    stale = [run for run in runs if not worker_alive(session, name=run.worker_name)]
    return _fail_abandoned(session, stale, reason="worker-stopped")


def release_held_runs(session: Session, run_ids) -> int:
    """Fail runs this process still holds.

    A deploy stops the worker while a note is in progress. Those rows are
    released now, including a run that started moments ago. A run this
    process does not hold stays with whoever claimed it.
    """
    ids = list(run_ids)
    if not ids:
        return 0
    runs = list(
        session.scalars(
            select(InvestigationRun).where(
                InvestigationRun.id.in_(ids),
                InvestigationRun.status == "running",
            )
        ).all()
    )
    return _fail_abandoned(session, runs, reason="worker-stopped")


def _fail_abandoned(session: Session, runs, *, reason: str) -> int:
    """Fail runs that are still running. A finished note stays as it is."""
    now = utcnow()
    released = 0
    for run in runs:
        matched = session.scalars(
            update(InvestigationRun)
            .where(
                InvestigationRun.id == run.id,
                InvestigationRun.status == "running",
            )
            .values(
                status="failed",
                error=_ABANDONED_ERROR[reason],
                finished_at=now,
            )
            .returning(InvestigationRun.id)
            .execution_options(synchronize_session=False)
        ).first()
        session.expire(run)
        if matched is None:
            continue
        released += 1
        incident = session.get(Incident, run.incident_id)
        if incident is not None and incident.status == "investigating":
            move_status(session, incident, "open", actor="worker", actor_name="Worker", at=now)
        with bind_investigation(run.incident_id, run.id):
            log.info("investigation released reason=%s", reason)
    return released


def claim_next(session: Session) -> InvestigationRun | None:
    run = session.scalars(
        select(InvestigationRun)
        .where(InvestigationRun.status == "queued")
        .order_by(InvestigationRun.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).first()
    if run is None:
        return None
    now = utcnow()
    run.status = "running"
    run.started_at = now
    incident = session.get(Incident, run.incident_id)
    if incident is not None and incident.status == "open":
        actor, name = _requester(run)
        move_status(session, incident, "investigating", actor=actor, actor_name=name, at=now)
    return run


def claim_available(
    session: Session,
    *,
    batch: int,
    max_running: int,
    worker_name: str = "",
) -> list[InvestigationRun]:
    """Claim up to ``batch`` runs, and never past the in-flight cap."""
    lock_queue(session)
    room = max_running - running_run_count(session)
    limit = min(batch, room)
    if limit < 1:
        return []
    return claim_batch(session, limit, worker_name=worker_name)


def claim_batch(session: Session, limit: int, worker_name: str = "") -> list[InvestigationRun]:
    """Claim several queued runs, one service before a second from the same service.

    The oldest checkout runs must not fill the batch while payments is waiting.
    A service with no neighbour still fills the spare slots. Each run stays tied
    to its own case.
    """
    if limit < 1:
        return []
    ranked = (
        select(
            InvestigationRun.id.label("id"),
            InvestigationRun.created_at.label("created_at"),
            func.row_number()
            .over(
                partition_by=Incident.service,
                order_by=(InvestigationRun.created_at, InvestigationRun.id),
            )
            .label("place"),
        )
        .join(Incident, Incident.id == InvestigationRun.incident_id)
        .where(InvestigationRun.status == "queued")
        .subquery()
    )
    ids = list(
        session.scalars(
            select(ranked.c.id)
            .order_by(ranked.c.place, ranked.c.created_at, ranked.c.id)
            .limit(limit)
        ).all()
    )
    if not ids:
        return []
    locked = {
        run.id: run
        for run in session.scalars(
            select(InvestigationRun)
            .where(
                InvestigationRun.id.in_(ids),
                InvestigationRun.status == "queued",
            )
            .with_for_update(skip_locked=True)
        ).all()
    }
    runs = [locked[run_id] for run_id in ids if run_id in locked]
    now = utcnow()
    for run in runs:
        run.status = "running"
        run.started_at = now
        run.worker_name = (worker_name or "")[:128]
        incident = session.get(Incident, run.incident_id)
        if incident is not None and incident.status == "open":
            actor, name = _requester(run)
            move_status(session, incident, "investigating", actor=actor, actor_name=name, at=now)
    return runs


def execute(factory: sessionmaker[Session], settings: Settings, run_id, investigate=None) -> None:
    model_name = settings.active_model()
    with factory() as session:
        now = utcnow()
        incident_id = session.scalars(
            update(InvestigationRun)
            .where(
                InvestigationRun.id == run_id,
                InvestigationRun.status.notin_(("completed", "failed")),
            )
            .values(
                status="running",
                started_at=func.coalesce(InvestigationRun.started_at, now),
                provider=settings.model_provider,
                model_name=model_name,
            )
            .returning(InvestigationRun.incident_id)
            .execution_options(synchronize_session=False)
        ).first()
        if incident_id is None:
            session.rollback()
            return
        incident = session.get(Incident, incident_id)
        if incident is None:
            session.rollback()
            missing = True
        else:
            missing = False
            if incident.status == "open":
                actor, name = _requester(session.get(InvestigationRun, run_id))
                move_status(session, incident, "investigating", actor=actor, actor_name=name, at=now)
            brief = IncidentBrief(
                title=incident.title,
                service=incident.service,
                severity=incident.severity,
                summary=incident.summary,
                started_at=incident.started_at,
            )
            service_name = incident.service
            related = tuple(incident.related_services)
            session.commit()

    if missing:
        with bind_investigation(None, run_id):
            with investigation_span(None, run_id) as span:
                fail_span(span)
                log.error("investigation failed reason=case-not-found")
        _finish(factory, run_id, status="failed", error="Case not found.")
        return

    store = DbCaseStore(factory, incident_id)
    prompt = investigation_prompt(brief, store.list())
    runner = investigate or investigate_text
    started = time.perf_counter()
    token = use_steps(StepBook(factory, incident_id, run_id))
    clear_usage()
    try:
        with bind_investigation(incident_id, run_id):
            with investigation_span(incident_id, run_id, service_name) as span:
                log.info(
                    "investigation started service=%s provider=%s",
                    service_name,
                    settings.model_provider,
                )
                try:
                    report = runner(settings, store, prompt, service_name, related)
                    sentence = record_timeline(factory, incident_id, run_id, store.list())
                    report = align_note(report, sentence)
                    record_hypotheses(factory, incident_id, run_id, report, store.list())
                    record_approval(factory, incident_id, run_id, report, service_name)
                except Exception as exc:
                    fail_span(span)
                    safe = redact(str(exc), configured_secrets(settings))[:2000]
                    detail = safe.splitlines()[0][:300] if safe else exc.__class__.__name__
                    log.error("investigation failed error=%s", detail)
                    usage = take_usage()
                    priced = cost_usd(
                        usage,
                        settings.model_input_per_million,
                        settings.model_output_per_million,
                    )
                    _finish(
                        factory,
                        run_id,
                        status="failed",
                        error=safe or exc.__class__.__name__,
                        usage=usage,
                        cost=priced,
                    )
                    return
                usage = take_usage()
                priced = cost_usd(
                    usage,
                    settings.model_input_per_million,
                    settings.model_output_per_million,
                )
                tokens_in, tokens_out, cost_text = _usage_log(usage, priced)
                if _finish(
                    factory,
                    run_id,
                    status="completed",
                    report=report,
                    usage=usage,
                    cost=priced,
                ):
                    log.info(
                        "investigation completed seconds=%.2f tokens_in=%s tokens_out=%s cost=%s",
                        time.perf_counter() - started,
                        tokens_in,
                        tokens_out,
                        cost_text,
                    )
                    return
                log.info(
                    "investigation already finished seconds=%.2f tokens_in=%s tokens_out=%s cost=%s",
                    time.perf_counter() - started,
                    tokens_in,
                    tokens_out,
                    cost_text,
                )
    finally:
        reset_steps(token)


def run_once(factory: sessionmaker[Session], settings: Settings, investigate=None) -> bool:
    runner = investigate or investigate_text
    with factory() as session:
        run = claim_next(session)
        if run is None:
            session.rollback()
            return False
        run_id = run.id
        session.commit()
    execute(factory, settings, run_id, runner)
    return True


def investigate_text(
    settings: Settings,
    store: EvidenceStore,
    prompt: str,
    service: str | None,
    related: tuple[str, ...] = (),
) -> str:
    """Let the investigation agent search, then store its note.

    The console worker and the command line both use this. A ``Started`` line
    in the brief is the case time those searches use. The model chooses the
    queries. The tools are read-only. A run that already has a span keeps that
    span. A command-line run opens one.
    """
    if inside_span():
        return _write_note(settings, store, prompt, service, related)
    with investigation_span(None, None, service or ""):
        return _write_note(settings, store, prompt, service, related)


def _write_note(
    settings: Settings,
    store: EvidenceStore,
    prompt: str,
    service: str | None,
    related: tuple[str, ...] = (),
) -> str:
    brief = prompt.split(BRIEF_TAIL)[0].rstrip() if BRIEF_TAIL in prompt else prompt.rstrip()
    ask = f"{brief}\n\nSearch the services on this case, read the lines, then write the note."
    note = investigate_case(
        settings,
        store,
        ask,
        service,
        related,
        case_started_at(prompt),
    )
    return keep_note(note, configured_secrets(settings))


def _record_findings(store, findings) -> None:
    """Skip a line the case already has, so a second run does not copy it."""
    existing = {item.summary for item in store.list()}
    for item in findings:
        summary = item.summary.strip()
        if not summary or summary in existing:
            continue
        store.add(item.kind, summary, item.source)
        existing.add(summary)


def _note_prompt(prompt: str, batch: SearchBatch) -> str:
    """The span, the words, how many lines came back, any empty queries, and any query that did not finish, then one copy of each matching line."""
    base = prompt.split(BRIEF_TAIL)[0].rstrip() if BRIEF_TAIL in prompt else prompt.rstrip()
    parts = [base, ""]
    if batch.spans:
        parts.append("What was searched:")
        parts.extend(item.summary for item in batch.spans)
        parts.append("")
    parts.append("Matching lines:")
    grouped = _grouped_findings(batch.findings)
    if grouped:
        for name, lines in grouped:
            parts.append(name)
            parts.extend(lines)
            parts.append("")
    elif batch.findings:
        parts.extend(item.summary for item in batch.findings)
    else:
        parts.append("No matching lines.")
    if batch.unchecked:
        parts.extend(["", "Sources that were not checked:"])
        parts.extend(batch.unchecked)
    other = _other_misses(batch.misses)
    if other:
        parts.extend(["", "No match for " + ", ".join(other) + "."])
    parts.extend(["", "Write the incident note from these lines."])
    return "\n".join(parts)


def _grouped_findings(findings: tuple) -> list[tuple[str, list[str]]] | None:
    """One block per service when this run searched more than the owner."""
    if not any(item.service for item in findings):
        return None
    order: list[str] = []
    buckets: dict[str, list[str]] = {}
    for item in findings:
        name = item.service or "service"
        if name not in buckets:
            order.append(name)
            buckets[name] = []
        buckets[name].append(item.summary)
    return [(name, buckets[name]) for name in order]


def _other_misses(misses: tuple[str, ...]) -> tuple[str, ...]:
    """Word-search misses are already a timeline sentence. Keep the rest."""
    return tuple(miss for miss in misses if miss.split(" ", 1)[0] not in word_labels())


def _usage_log(usage, cost) -> tuple[str, str, str]:
    if usage is None:
        return "-", "-", "-"
    cost_text = "-" if cost is None else f"{cost:.6f}"
    return str(usage.input_tokens), str(usage.output_tokens), cost_text


def _finish(
    factory: sessionmaker[Session],
    run_id,
    *,
    status: str,
    report: str | None = None,
    error: str | None = None,
    usage=None,
    cost=None,
) -> bool:
    """Store this outcome once. A later finish leaves the first note in place."""
    values = {
        "status": status,
        "report": report,
        "error": error,
        "finished_at": utcnow(),
    }
    if usage is not None:
        values["input_tokens"] = usage.input_tokens
        values["output_tokens"] = usage.output_tokens
        values["cost_usd"] = cost
    with factory() as session:
        now = values["finished_at"]
        incident_id = session.scalars(
            update(InvestigationRun)
            .where(
                InvestigationRun.id == run_id,
                InvestigationRun.status.notin_(("completed", "failed")),
            )
            .values(**values)
            .returning(InvestigationRun.incident_id)
            .execution_options(synchronize_session=False)
        ).first()
        if incident_id is None:
            session.rollback()
            return False
        incident = session.get(Incident, incident_id)
        if incident is not None and incident.status == "investigating":
            move_status(session, incident, "open", actor="worker", actor_name="Worker", at=now)
        session.commit()
        return True


def _requester(run: InvestigationRun | None) -> tuple[str, str]:
    """The person who clicked Investigate, or the worker when that person is unknown."""
    subject = (run.requested_by if run is not None else "").strip()
    name = (run.requested_by_name if run is not None else "").strip()
    if subject or name:
        return subject, name
    return "worker", "Worker"


def wait_for_database(factory: sessionmaker[Session]) -> None:
    for _ in range(60):
        if database_ready(factory):
            try:
                with factory() as session:
                    session.execute(select(InvestigationRun).limit(1))
                    session.execute(select(WorkerBeat).limit(1))
                return
            except Exception:
                log.info("waiting for schema")
        time.sleep(1)
    raise SystemExit("Database schema is not ready.")
