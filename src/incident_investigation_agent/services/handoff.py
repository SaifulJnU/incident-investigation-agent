"""Claim the run named on a JetStream message. The run row stays the record."""

from __future__ import annotations

import logging
import threading

from sqlalchemy.orm import Session, sessionmaker

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.db.models import Incident, InvestigationRun, utcnow
from incident_investigation_agent.repositories.cases import (
    mark_outbox_published,
    move_status,
    pending_outbox,
    running_run_count,
)
from incident_investigation_agent.services.heartbeat import worker_alive
from incident_investigation_agent.services.investigation import release_stale_runs

log = logging.getLogger("incident_investigation_agent.worker")


def publish_pending(factory: sessionmaker, handoff) -> int:
    """Send outbox rows that never reached JetStream. The message id is the run id."""
    with factory() as session:
        run_ids = [row.run_id for row in pending_outbox(session)]
    sent = 0
    for run_id in run_ids:
        handoff.publish(str(run_id))
        with factory() as session:
            mark_outbox_published(session, run_id)
            session.commit()
        sent += 1
    return sent


def room_for(factory: sessionmaker, settings: Settings) -> int:
    """How many more runs may be in flight. A run past the time limit is failed first."""
    with factory() as session:
        release_stale_runs(session, older_than_minutes=settings.run_timeout_minutes)
        running = running_run_count(session)
        session.commit()
    return max(0, settings.max_running_runs - running)


def decide(session: Session, run_id, worker_name: str) -> str:
    """What this delivery should do.

    ``start`` claims a queued run. ``resume`` takes a run whose heartbeat is gone.
    ``skip`` leaves a live run alone. ``done`` means the row is already finished
    or missing, so the message can be acknowledged.
    """
    run = session.get(InvestigationRun, run_id, with_for_update=True)
    if run is None or run.status in {"completed", "failed"}:
        return "done"
    if run.status == "running":
        if run.worker_name and worker_alive(session, name=run.worker_name):
            return "skip"
        run.worker_name = (worker_name or "")[:128]
        return "resume"
    if run.status != "queued":
        return "done"
    now = utcnow()
    run.status = "running"
    run.started_at = now
    run.worker_name = (worker_name or "")[:128]
    incident = session.get(Incident, run.incident_id)
    if incident is not None and incident.status == "open":
        subject = (run.requested_by or "").strip()
        name = (run.requested_by_name or "").strip()
        if not subject and not name:
            subject, name = "worker", "Worker"
        move_status(session, incident, "investigating", actor=subject, actor_name=name, at=now)
    return "start"


def deliver(factory: sessionmaker, settings: Settings, worker_name: str, message, execute_run) -> str:
    """Handle one delivery. Acknowledge only when the run is completed or failed."""
    with factory() as session:
        outcome = decide(session, _run_id(message.run_id), worker_name)
        session.commit()
    if outcome == "done":
        message.ack()
        return outcome
    if outcome == "skip":
        message.nak(5)
        return outcome
    stop = threading.Event()
    extender = threading.Thread(
        target=_extend,
        args=(message, stop),
        name="ack-extend",
        daemon=True,
    )
    try:
        message.working()
    except Exception:
        log.exception("could not extend the ack deadline")
    extender.start()
    try:
        execute_run(_run_id(message.run_id))
    finally:
        stop.set()
    with factory() as session:
        run = session.get(InvestigationRun, _run_id(message.run_id))
        status = run.status if run is not None else "failed"
    if status in {"completed", "failed"}:
        message.ack()
    else:
        message.nak(2)
    return outcome


def _extend(message, stop: threading.Event) -> None:
    while not stop.wait(10):
        try:
            message.working()
        except Exception:
            log.exception("could not extend the ack deadline")
            return


def _run_id(value):
    import uuid

    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))
