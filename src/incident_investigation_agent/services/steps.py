"""Finished tool calls. A resumed run reads these and does not repeat them."""

from __future__ import annotations

import json
import uuid
from contextvars import ContextVar

from sqlalchemy.orm import sessionmaker

from incident_investigation_agent.repositories.cases import find_step, save_step

_current: ContextVar["StepBook | None"] = ContextVar("tool_steps", default=None)


def argument_key(service: str, query: str) -> str:
    """The same service and query always produce the same checkpoint key."""
    return json.dumps(
        {"query": query.strip(), "service": service.strip()},
        separators=(",", ":"),
        sort_keys=True,
    )


def use_steps(book: "StepBook"):
    return _current.set(book)


def reset_steps(token) -> None:
    _current.reset(token)


def current_steps() -> "StepBook | None":
    return _current.get()


class StepBook:
    """Writes each finished call before the next one starts."""

    def __init__(self, factory: sessionmaker, incident_id, run_id) -> None:
        self.factory = factory
        self.incident_id = incident_id
        self.run_id = run_id

    def replay(self, name: str, arguments: str) -> str | None:
        """The stored result of a finished call, or nothing when this call is new."""
        with self.factory() as session:
            row = find_step(session, self.run_id, name, arguments)
            if row is None:
                return None
            if row.evidence_id is not None:
                from incident_investigation_agent.db.models import EvidenceItem

                item = session.get(EvidenceItem, row.evidence_id)
                if item is not None and item.summary.strip():
                    return f"{item.summary}\nEvidence id: {item.id}"
            if row.error.strip():
                return row.error
            return f"{name} already finished."

    def record(
        self,
        name: str,
        arguments: str,
        *,
        status: str,
        error: str = "",
        evidence_id: str = "",
    ) -> None:
        with self.factory() as session:
            save_step(
                session,
                self.incident_id,
                self.run_id,
                name=name,
                arguments=arguments,
                status=status,
                error=error,
                evidence_id=evidence_id,
            )
            session.commit()


def evidence_id(value) -> str:
    if isinstance(value, uuid.UUID):
        return str(value)
    return str(value or "")
