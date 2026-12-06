"""Turn a case and a model result into the text the worker stores."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from incident_investigation_agent.infrastructure.redact import redact


@dataclass(frozen=True)
class IncidentBrief:
    title: str
    service: str
    severity: str
    summary: str
    started_at: datetime


# The worker strips this line before the note call. Gather still sees the brief above it.
BRIEF_TAIL = "Searches run before this note is written."


def investigation_prompt(brief: IncidentBrief, evidence: list) -> str:
    lines = [
        f"Incident: {brief.title}",
        f"Service: {brief.service}",
        f"Severity: {brief.severity}",
        f"Started: {brief.started_at.isoformat()}",
        f"What we know: {brief.summary}",
    ]
    if evidence:
        lines.append("Evidence already recorded:")
        for item in evidence:
            ident = f", evidence id: {item.id}" if getattr(item, "id", "") else ""
            lines.append(f"- [{item.kind}] {item.summary} (source: {item.source}{ident})")
    lines.append(BRIEF_TAIL)
    return "\n".join(lines)


def case_started_at(prompt: str) -> datetime | None:
    """Read the ``Started:`` line the worker writes. A brief without one has no case time.

    Only the brief is read. A note added later cannot move the window.
    """
    head = prompt.split(BRIEF_TAIL)[0] if BRIEF_TAIL in prompt else prompt
    for line in head.splitlines():
        if not line.startswith("Started:"):
            continue
        raw = line.split(":", 1)[1].strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed
    return None


_NOTE_LIMIT = "This run did not change the service. It only stored this note."
_ROOT = re.compile(r"(?i)\bconfirmed\s+root\s+cause\b|\broot\s+cause\b")
_ACTED = re.compile(
    r"(?i)\b(?:I|we|this run|the worker)\s+(?:have\s+|has\s+)?"
    r"(?:restarted|rolled back|deployed|committed|pushed)\b"
)
_TOOL_LINE = re.compile(r"(?i)(<\s*/?\s*tool|\btool_call\b|\bfunction_call\b)")


def keep_note(text: str, secrets: Iterable[str] = ()) -> str:
    """Store the note, with secrets removed and without a claim that this run acted.

    A line that is a tool call is dropped. A note that says this run restarted,
    rolled back, deployed, committed, or pushed keeps the other lines and records
    that the run did not change the service. Advice to roll back stays as written.
    """
    lines = []
    dropped_tool = False
    for line in redact(text, secrets).splitlines():
        if _TOOL_LINE.search(line):
            dropped_tool = True
            continue
        lines.append(line)
    body = _ROOT.sub("hypothesis", "\n".join(lines)).strip()
    claimed = _ACTED.search(body) is not None
    if not body:
        if dropped_tool:
            return _NOTE_LIMIT
        raise RuntimeError("The model returned an empty note.")
    if (dropped_tool or claimed) and _NOTE_LIMIT not in body:
        return f"{body}\n{_NOTE_LIMIT}"
    return body


class InvestigationReport(BaseModel):
    """The investigation hypothesis. This is not a confirmed root cause.

    The leading cause cites at least one evidence id a tool returned.
    """

    impact: str = Field(min_length=1, max_length=500)
    leading_cause: str = Field(min_length=1, max_length=500)
    evidence_ids: list[UUID]
    alternative: str = Field(min_length=1, max_length=500)
    alternative_evidence_ids: list[UUID] = Field(default_factory=list)
    confidence: str
    next_checks: str = Field(min_length=1, max_length=500)
    safest_mitigation: str = Field(min_length=1, max_length=500)

    @field_validator("impact", "leading_cause", "alternative", "next_checks", "safest_mitigation")
    @classmethod
    def one_line(cls, value: str) -> str:
        text = " ".join(value.split())
        if not text:
            raise ValueError("This line is empty.")
        return text

    @field_validator("confidence")
    @classmethod
    def known_confidence(cls, value: str) -> str:
        word = value.strip().lower().strip(".,")
        if word not in {"low", "medium", "high"}:
            raise ValueError("Confidence is low, medium, or high.")
        return word

    @model_validator(mode="after")
    def leading_cause_cites_evidence(self):
        if not self.evidence_ids:
            raise ValueError("A leading cause needs an evidence id.")
        return self

    def as_note(self) -> str:
        """The labeled lines the case already stores. keep_note still runs on this text."""
        lines = [
            f"Impact: {self.impact}",
            f"Leading cause: {self.leading_cause} Evidence id: {_ids(self.evidence_ids)}",
            f"Alternative: {self.alternative}",
            f"Confidence: {self.confidence}",
            f"Next checks: {self.next_checks}",
            f"Safest mitigation: {self.safest_mitigation}",
        ]
        if self.alternative_evidence_ids:
            lines[2] = f"{lines[2]} Evidence id: {_ids(self.alternative_evidence_ids)}"
        return "\n".join(lines)


def _ids(values: list[UUID]) -> str:
    return " ".join(str(item) for item in values)


def note_from_result(result: object) -> str:
    """Use the report object when the last step returned one. Otherwise keep the text."""
    report = getattr(result, "structured_output", None)
    if isinstance(report, InvestigationReport):
        return report.as_note()
    return message_text(result)


def message_text(result: object) -> str:
    message = getattr(result, "message", None)
    if isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            return content.strip()
        if isinstance(content, list):
            parts = [
                str(block.get("text", "")).strip()
                for block in content
                if isinstance(block, dict) and str(block.get("text", "")).strip()
            ]
            if parts:
                return "\n".join(parts)
    text = str(result).strip()
    if text:
        return text
    raise RuntimeError("The model returned an empty note.")
