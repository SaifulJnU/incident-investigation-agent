"""Request and response bodies for the case file API."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

Severity = Literal["sev1", "sev2", "sev3", "sev4"]
Status = Literal["open", "investigating", "mitigated", "resolved"]
EvidenceKind = Literal["symptom", "log", "timeline", "change", "hypothesis"]
RunStatus = Literal["queued", "running", "completed", "failed"]


def _blank(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("must not be blank")
    return cleaned


class IncidentCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    service: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,118}$")
    summary: str = Field(min_length=1)
    severity: Severity
    started_at: datetime | None = None
    related_services: list[str] = Field(default_factory=list)

    @field_validator("title", "service", "summary")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return _blank(value)

    @field_validator("related_services")
    @classmethod
    def strip_related(cls, value: list[str]) -> list[str]:
        return [item.strip() for item in value if item.strip()]


class IncidentPatch(BaseModel):
    status: Status | None = None
    severity: Severity | None = None
    summary: str | None = None
    related_services: list[str] | None = None

    @field_validator("summary")
    @classmethod
    def strip_summary(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _blank(value)


class EvidenceCreate(BaseModel):
    kind: EvidenceKind
    summary: str = Field(min_length=1)

    @field_validator("summary")
    @classmethod
    def strip_summary(cls, value: str) -> str:
        return _blank(value)


class EvidenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: EvidenceKind
    summary: str
    source: str
    recorded_at: datetime
    observed_at: datetime | None = None


class HypothesisOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    run_id: UUID
    role: Literal["leading", "alternative"]
    text: str
    confidence: Literal["low", "medium", "high"]
    status: Literal["hypothesis"]
    evidence_ids: list[UUID]
    created_at: datetime


class TimelineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: Literal["change", "error", "other"]
    summary: str
    observed_at: datetime
    evidence_id: UUID | None = None


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: RunStatus
    provider: str
    model_name: str
    report: str | None
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    requested_by: str
    requested_by_name: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: str | None = None


class IncidentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    summary: str
    service: str
    severity: Severity
    status: Status
    started_at: datetime
    created_at: datetime
    updated_at: datetime
    opened_by: str
    opened_by_name: str
    mitigated_by: str
    mitigated_by_name: str
    mitigated_at: datetime | None
    resolved_by: str
    resolved_by_name: str
    resolved_at: datetime | None
    related_services: list[str] = Field(default_factory=list)


class StatusChangeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    from_status: Status | None
    to_status: Status
    actor: str
    actor_name: str
    changed_at: datetime


class IncidentPage(BaseModel):
    cases: list[IncidentOut]
    next_before: datetime | None = None
    next_before_id: UUID | None = None


class StepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    run_id: UUID
    name: str
    arguments: str
    status: Literal["completed", "failed"]
    error: str = ""
    evidence_id: UUID | None = None


class ApprovalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    run_id: UUID
    action: Literal["rollback"]
    target: str
    status: Literal["waiting"]


class IncidentDetail(IncidentOut):
    evidence: list[EvidenceOut]
    hypotheses: list[HypothesisOut] = Field(default_factory=list)
    timeline: list[TimelineOut] = Field(default_factory=list)
    gap: str | None = None
    steps: list[StepOut] = Field(default_factory=list)
    approvals: list[ApprovalOut] = Field(default_factory=list)
    runs: list[RunOut]
    status_changes: list[StatusChangeOut]
