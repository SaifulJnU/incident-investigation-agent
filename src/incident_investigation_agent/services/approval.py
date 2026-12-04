"""A rollback suggestion stays waiting. Nothing in this product performs it."""

from __future__ import annotations

import re

from sqlalchemy.orm import sessionmaker

from incident_investigation_agent.repositories.cases import save_approval

_ROLLBACK = re.compile(r"(?i)\broll(?:\s|-)?back\b")


def record_approval(factory: sessionmaker, incident_id, run_id, note: str, service: str) -> None:
    """Store a waiting rollback when the note suggests one. A second pass does not copy it."""
    if not note or _ROLLBACK.search(note) is None:
        return
    target = (service or "").strip() or "the service on this case"
    with factory() as session:
        save_approval(session, incident_id, run_id, action="rollback", target=target)
        session.commit()
