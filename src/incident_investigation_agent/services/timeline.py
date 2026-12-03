"""Ordered UTC events and the one gap sentence the note is allowed to quote."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from incident_investigation_agent.db.models import TimelineEvent
from incident_investigation_agent.domain.evidence import earliest_observed
from incident_investigation_agent.repositories.cases import save_timeline

_SHA = re.compile(r"\b(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b", re.IGNORECASE)
_CLOCK = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
_ERROR = re.compile(r"(?i)(\btimed out\b|\btimeout\b|\bstatus=500\b|\bERROR\b)")


@dataclass(frozen=True)
class ClockEvent:
    observed_at: datetime
    kind: str
    summary: str
    evidence_id: str
    sha: str = ""


def events_from(evidence: list) -> list[ClockEvent]:
    """One event per timestamped line. A commit keeps its whole diff on that event."""
    events: list[ClockEvent] = []
    for item in evidence:
        if not _citable(item):
            continue
        summary = str(getattr(item, "summary", "") or "").strip()
        if not summary:
            continue
        evidence_id = str(getattr(item, "id", "") or "")
        if str(getattr(item, "kind", "") or "") == "change":
            when = _aware(earliest_observed(summary))
            if when is None:
                continue
            found = _SHA.search(summary)
            events.append(
                ClockEvent(
                    observed_at=when,
                    kind="change",
                    summary=summary,
                    evidence_id=evidence_id,
                    sha=found.group(0).lower() if found else "",
                )
            )
            continue
        lines = [line.strip() for line in summary.splitlines() if line.strip()]
        for line in lines:
            when = _aware(earliest_observed(line))
            if when is None:
                continue
            events.append(
                ClockEvent(
                    observed_at=when,
                    kind="error" if _ERROR.search(line) else "other",
                    summary=line,
                    evidence_id=evidence_id,
                )
            )
    events.sort(key=lambda item: (item.observed_at, item.kind, item.evidence_id))
    return events


def gap_sentence(events: list[ClockEvent]) -> str | None:
    """The commit time and the first error after it. Empty when either is missing."""
    changes = [item for item in events if item.kind == "change"]
    if not changes:
        return None
    change = changes[0]
    errors = [
        item
        for item in events
        if item.kind == "error" and item.observed_at >= change.observed_at
    ]
    if not errors:
        return None
    error = errors[0]
    name = change.sha or "the change"
    return (
        f"commit {name} at {_clock(change.observed_at)}, "
        f"first {_label(error.summary)} at {_clock(error.observed_at)}."
    )


def align_note(note: str, sentence: str | None) -> str:
    """Keep the computed gap. Drop a line that states a different one."""
    if not sentence:
        return note
    kept = [line for line in note.splitlines() if not _invented(line, sentence)]
    body = "\n".join(kept).strip()
    if sentence not in body:
        body = f"{body}\nGap: {sentence}" if body else f"Gap: {sentence}"
    return body


def record_timeline(factory: sessionmaker, incident_id, run_id, evidence: list) -> str | None:
    """Store the clock for this run once. A second finish does not copy it."""
    events = events_from(evidence)
    sentence = gap_sentence(events)
    with factory() as session:
        existing = session.scalar(select(TimelineEvent.id).where(TimelineEvent.run_id == run_id))
        if existing is not None:
            stored = session.scalar(
                select(TimelineEvent.summary).where(
                    TimelineEvent.run_id == run_id,
                    TimelineEvent.kind == "gap",
                )
            )
            return stored or sentence
        save_timeline(session, incident_id, run_id, events, sentence)
        session.commit()
    return sentence


def _invented(line: str, sentence: str) -> bool:
    if sentence in line:
        return False
    lowered = line.lower()
    if lowered.startswith("gap:"):
        return True
    return "commit" in lowered and _CLOCK.search(line) is not None


def _citable(item: object) -> bool:
    source = str(getattr(item, "source", "") or "")
    summary = str(getattr(item, "summary", "") or "")
    if source == "worker":
        return False
    if "search limit" in summary:
        return False
    return True


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _label(summary: str) -> str:
    lowered = summary.lower()
    if "timeout" in lowered or "timed out" in lowered:
        if any(word in lowered for word in ("database", "connection", "pool", "vault")):
            return "database timeout"
        return "timeout"
    if "500" in lowered:
        return "HTTP 500"
    return "error"


def _clock(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%H:%M:%S UTC")
