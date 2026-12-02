"""Turn a note into hypothesis rows that cite stored evidence.

Confidence is a rule on those rows. A cause with no evidence id that exists on
the case stays low, and the row says the evidence is missing. The status is
always hypothesis.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from incident_investigation_agent.db.models import Hypothesis
from incident_investigation_agent.repositories.cases import save_hypotheses

_UUID = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)
_TOKEN = re.compile(r"\b\d+\.\d+\.\d+\b|\b[0-9a-f]{7,40}\b", re.IGNORECASE)
_QUOTED = re.compile(r'"([^"]{12,})"')
_SKIP_ALT = re.compile(
    r"(?i)^(unknown|none|n/?a|not checked|no alternative|nothing else)\b"
)
_ID_LABEL = re.compile(r"(?i)\bevidence\s+ids?\s*:\s*")
_ROOT = re.compile(r"(?i)\bconfirmed\s+root\s+cause\b|\broot\s+cause\b")

MISSING_CAUSE = "The evidence for this cause is missing."
MISSING_ALTERNATIVE = "The evidence for this alternative is missing."


@dataclass(frozen=True)
class HypothesisDraft:
    role: str
    text: str
    confidence: str
    evidence_ids: tuple[str, ...]


def build_hypotheses(note: str, evidence: list) -> list[HypothesisDraft]:
    """One leading row, and an alternative row when the note names one."""
    by_id = {}
    for item in evidence:
        item_id = str(getattr(item, "id", "") or "")
        if item_id:
            by_id[item_id.lower()] = item
    stated = _confidence(note)
    leading = _line(note, "Leading cause")
    drafts = [_one("leading", leading, stated, by_id, MISSING_CAUSE)]
    alternative = _line(note, "Alternative")
    if alternative and _SKIP_ALT.match(alternative) is None:
        drafts.append(_one("alternative", alternative, stated, by_id, MISSING_ALTERNATIVE))
    return drafts


def record_hypotheses(factory: sessionmaker, incident_id, run_id, note: str, evidence: list) -> None:
    """Store the rows for this run once. A second finish does not copy them."""
    drafts = build_hypotheses(note, evidence)
    with factory() as session:
        existing = session.scalar(select(Hypothesis.id).where(Hypothesis.run_id == run_id))
        if existing is not None:
            return
        save_hypotheses(session, incident_id, run_id, drafts)
        session.commit()


def calibrate(stated: str | None, source_count: int, *, alternative: bool) -> str:
    """High needs two different sources. An alternative never rises above medium."""
    if source_count < 1:
        return "low"
    if alternative:
        return "low" if stated == "low" else "medium"
    if stated == "low":
        return "low"
    if source_count >= 2 and stated == "high":
        return "high"
    if stated in {"medium", "high"}:
        return "medium"
    return "medium" if source_count >= 2 else "low"


def _one(
    role: str,
    sentence: str,
    stated: str | None,
    by_id: dict,
    missing: str,
) -> HypothesisDraft:
    cited = _cited(sentence, by_id) if sentence else []
    shown = _plain(sentence) if sentence else ""
    if not cited:
        text = missing if not shown else f"{missing} The note suggested: {shown}."
        return HypothesisDraft(role, _clip(text), "low", ())
    sources = {str(getattr(by_id[item_id], "source", "") or "") for item_id in cited}
    sources.discard("")
    confidence = calibrate(stated, len(sources), alternative=role == "alternative")
    text = shown or "The cited evidence supports this hypothesis."
    return HypothesisDraft(role, _clip(text), confidence, tuple(cited))


def _cited(sentence: str, by_id: dict) -> list[str]:
    found: list[str] = []
    for match in _UUID.finditer(sentence):
        item_id = match.group(0).lower()
        if item_id in by_id and _citable(by_id[item_id]) and item_id not in found:
            found.append(item_id)
    if found:
        return found
    needles = [token.lower() for token in _TOKEN.findall(sentence)]
    needles.extend(piece.lower() for piece in _QUOTED.findall(sentence))
    needles = [needle for needle in needles if len(needle) >= 6]
    if not needles:
        return []
    for item_id, item in by_id.items():
        if not _citable(item):
            continue
        summary = str(getattr(item, "summary", "") or "").lower()
        if any(needle in summary for needle in needles):
            found.append(item_id)
    return found


def _citable(item: object) -> bool:
    source = str(getattr(item, "source", "") or "")
    summary = str(getattr(item, "summary", "") or "")
    if source == "worker":
        return False
    if "search limit" in summary:
        return False
    return True


def _line(note: str, label: str) -> str:
    prefix = label.lower()
    for raw in note.splitlines():
        head, sep, tail = raw.strip().partition(":")
        if sep and head.lower() == prefix:
            return tail.strip()
    return ""


def _confidence(note: str) -> str | None:
    line = _line(note, "Confidence")
    if not line:
        return None
    word = line.split()[0].lower().strip(".,")
    if word in {"low", "medium", "high"}:
        return word
    return None


def _plain(sentence: str) -> str:
    cleaned = _ROOT.sub("hypothesis", sentence)
    cleaned = _ID_LABEL.sub("", cleaned)
    cleaned = _UUID.sub("", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" ,;.")
    return cleaned


def _clip(value: str) -> str:
    if len(value) <= 2000:
        return value
    return value[:1997] + "..."
