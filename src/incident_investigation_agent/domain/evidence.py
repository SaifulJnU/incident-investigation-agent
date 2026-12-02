"""Evidence a case keeps. Storage and the model are outside this module."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

EVIDENCE_KINDS = frozenset({"symptom", "log", "timeline", "change", "hypothesis"})

# A clock time written by a log line, a commit, or a metric. The earliest one is the event time.
_STAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?"
)


@dataclass(frozen=True)
class Evidence:
    kind: str
    summary: str
    source: str
    recorded_at: str
    id: str = ""
    observed_at: str = ""


def earliest_observed(text: str) -> datetime | None:
    """The earliest timestamp in a tool result. Empty when the result has no clock time."""
    found: list[datetime] = []
    for match in _STAMP.finditer(text):
        parsed = _parse_stamp(match.group(0))
        if parsed is not None:
            found.append(parsed)
    if not found:
        return None
    return min(found)


def _parse_stamp(raw: str) -> datetime | None:
    value = raw.replace(" ", "T")
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    if len(value) >= 5 and value[-5] in "+-" and value[-3] != ":":
        value = value[:-2] + ":" + value[-2:]
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


class EvidenceStore(Protocol):
    def add(self, kind: str, summary: str, source: str) -> Evidence: ...

    def list(self) -> list[Evidence]: ...
