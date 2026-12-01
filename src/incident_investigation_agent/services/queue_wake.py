"""Wake a worker when a run is queued. Postgres NOTIFY, otherwise a short sleep."""

from __future__ import annotations

import logging
import time

from sqlalchemy import text
from sqlalchemy.orm import Session

log = logging.getLogger("incident_investigation_agent.worker")

NOTIFY_CHANNEL = "investigation_queued"


def notify_queued(session: Session) -> None:
    """Ask listening workers to claim. The notice is sent when this transaction commits."""
    bind = session.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return
    session.execute(text(f"NOTIFY {NOTIFY_CHANNEL}"))


class QueueWake:
    """A worker's listen connection. A non-Postgres URL just sleeps."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self._conn = None

    def wait(self, seconds: float) -> None:
        if not self.database_url.startswith("postgresql"):
            time.sleep(seconds)
            return
        try:
            self._ensure()
            for _notice in self._conn.notifies(timeout=seconds, stop_after=1):
                return
        except Exception:
            log.exception("queue listen failed")
            self.close()
            time.sleep(seconds)

    def close(self) -> None:
        conn = self._conn
        self._conn = None
        if conn is None:
            return
        try:
            conn.close()
        except Exception:
            log.exception("queue listen close failed")

    def _ensure(self) -> None:
        if self._conn is not None and not self._conn.closed:
            return
        import psycopg

        dsn = self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)
        self._conn = psycopg.connect(dsn, autocommit=True)
        self._conn.execute(f"LISTEN {NOTIFY_CHANNEL}")
