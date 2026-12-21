"""Postgres records for a case file. The agent writes evidence; people close the case."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Incident(Base):
    __tablename__ = "incidents"
    __table_args__ = (
        CheckConstraint(
            "severity IN ('sev1', 'sev2', 'sev3', 'sev4')",
            name="ck_incident_severity",
        ),
        CheckConstraint(
            "status IN ('open', 'investigating', 'mitigated', 'resolved')",
            name="ck_incident_status",
        ),
        Index("ix_incidents_status", "status"),
        Index("uq_incident_pagerduty", "pagerduty_incident_id", unique=True),
        Index("uq_incident_slack", "slack_message_id", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text())
    service: Mapped[str] = mapped_column(String(120))
    severity: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(20), default="open")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    opened_by: Mapped[str] = mapped_column(String(200), default="")
    opened_by_name: Mapped[str] = mapped_column(String(200), default="")
    pagerduty_incident_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    slack_message_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    mitigated_by: Mapped[str] = mapped_column(String(200), default="")
    mitigated_by_name: Mapped[str] = mapped_column(String(200), default="")
    mitigated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[str] = mapped_column(String(200), default="")
    resolved_by_name: Mapped[str] = mapped_column(String(200), default="")
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    service_links: Mapped[list["IncidentService"]] = relationship(
        back_populates="incident",
        cascade="all, delete-orphan",
        order_by="IncidentService.service",
    )

    @property
    def related_services(self) -> list[str]:
        """Services searched beside the owner. The owner stays on ``service``."""
        return [row.service for row in self.service_links if row.role == "related"]


class StatusChange(Base):
    """One status edit. The case row still stores only the latest actor."""

    __tablename__ = "status_changes"
    __table_args__ = (
        CheckConstraint(
            "from_status IS NULL OR from_status IN ('open', 'investigating', 'mitigated', 'resolved')",
            name="ck_status_change_from",
        ),
        CheckConstraint(
            "to_status IN ('open', 'investigating', 'mitigated', 'resolved')",
            name="ck_status_change_to",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    incident_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        index=True,
    )
    from_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    to_status: Mapped[str] = mapped_column(String(20))
    actor: Mapped[str] = mapped_column(String(200), default="")
    actor_name: Mapped[str] = mapped_column(String(200), default="")
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EvidenceItem(Base):
    __tablename__ = "evidence"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('symptom', 'log', 'timeline', 'change', 'hypothesis')",
            name="ck_evidence_kind",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    incident_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        index=True,
    )
    kind: Mapped[str] = mapped_column(String(20))
    summary: Mapped[str] = mapped_column(Text())
    source: Mapped[str] = mapped_column(String(200), default="operator")
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class IncidentService(Base):
    """The owning service, plus the related services this case may search."""

    __tablename__ = "incident_services"
    __table_args__ = (
        CheckConstraint(
            "role IN ('owner', 'related')",
            name="ck_incident_service_role",
        ),
        Index("uq_incident_service", "incident_id", "service", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    incident_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        index=True,
    )
    service: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(16))
    incident: Mapped[Incident] = relationship(back_populates="service_links")


class InvestigationRun(Base):
    __tablename__ = "investigation_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed')",
            name="ck_run_status",
        ),
        Index(
            "uq_incident_active_run",
            "incident_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
            sqlite_where=text("status IN ('queued', 'running')"),
        ),
        Index(
            "ix_investigation_runs_queued",
            "created_at",
            "id",
            postgresql_where=text("status = 'queued'"),
            sqlite_where=text("status = 'queued'"),
        ),
        CheckConstraint(
            "input_tokens IS NULL OR input_tokens >= 0",
            name="ck_run_input_tokens",
        ),
        CheckConstraint(
            "output_tokens IS NULL OR output_tokens >= 0",
            name="ck_run_output_tokens",
        ),
        CheckConstraint(
            "cost_usd IS NULL OR cost_usd >= 0",
            name="ck_run_cost",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    incident_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        index=True,
    )
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    worker_name: Mapped[str] = mapped_column(String(128), default="")
    provider: Mapped[str] = mapped_column(String(32), default="")
    model_name: Mapped[str] = mapped_column(String(512), default="")
    requested_by: Mapped[str] = mapped_column(String(200), default="")
    requested_by_name: Mapped[str] = mapped_column(String(200), default="")
    report: Mapped[str | None] = mapped_column(Text(), nullable=True)
    error: Mapped[str | None] = mapped_column(Text(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)


class TimelineEvent(Base):
    """One timestamp taken from a tool result, in UTC. The gap row is computed."""

    __tablename__ = "timeline_events"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('change', 'error', 'other', 'gap')",
            name="ck_timeline_kind",
        ),
        Index("ix_timeline_events_run_id", "run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    incident_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        index=True,
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("investigation_runs.id", ondelete="CASCADE"),
    )
    evidence_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evidence.id", ondelete="SET NULL"),
        nullable=True,
    )
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    kind: Mapped[str] = mapped_column(String(16))
    summary: Mapped[str] = mapped_column(Text())
    position: Mapped[int] = mapped_column(Integer, default=0)


class Hypothesis(Base):
    """One possible cause. Status stays hypothesis. It never becomes a confirmed cause."""

    __tablename__ = "hypotheses"
    __table_args__ = (
        CheckConstraint(
            "role IN ('leading', 'alternative')",
            name="ck_hypothesis_role",
        ),
        CheckConstraint(
            "confidence IN ('low', 'medium', 'high')",
            name="ck_hypothesis_confidence",
        ),
        CheckConstraint(
            "status = 'hypothesis'",
            name="ck_hypothesis_status",
        ),
        Index("ix_hypotheses_run_id", "run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    incident_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        index=True,
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("investigation_runs.id", ondelete="CASCADE"),
    )
    role: Mapped[str] = mapped_column(String(16))
    body: Mapped[str] = mapped_column("text", Text())
    confidence: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(16), default="hypothesis")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    links: Mapped[list["HypothesisEvidence"]] = relationship(
        back_populates="hypothesis",
        cascade="all, delete-orphan",
        order_by="HypothesisEvidence.position",
    )


class HypothesisEvidence(Base):
    """The evidence row a hypothesis cites, in the order it was cited."""

    __tablename__ = "hypothesis_evidence"

    hypothesis_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("hypotheses.id", ondelete="CASCADE"),
        primary_key=True,
    )
    evidence_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evidence.id", ondelete="CASCADE"),
        primary_key=True,
    )
    position: Mapped[int] = mapped_column(Integer, default=0)
    hypothesis: Mapped[Hypothesis] = relationship(back_populates="links")


class OutboxMessage(Base):
    """One JetStream publish for a run. Written in the same transaction as the insert."""

    __tablename__ = "investigation_outbox"
    __table_args__ = (Index("uq_outbox_run", "run_id", unique=True),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("investigation_runs.id", ondelete="CASCADE"),
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ToolStep(Base):
    """One read-only tool call. A finished step is the checkpoint for a resumed run."""

    __tablename__ = "tool_steps"
    __table_args__ = (
        CheckConstraint(
            "status IN ('completed', 'failed')",
            name="ck_tool_step_status",
        ),
        Index("uq_tool_step_call", "run_id", "name", "arguments", unique=True),
        Index("ix_tool_steps_incident_id", "incident_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    incident_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("investigation_runs.id", ondelete="CASCADE"),
    )
    name: Mapped[str] = mapped_column(String(80))
    arguments: Mapped[str] = mapped_column(Text())
    status: Mapped[str] = mapped_column(String(16))
    error: Mapped[str] = mapped_column(Text(), default="")
    evidence_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evidence.id", ondelete="SET NULL"),
        nullable=True,
    )
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Approval(Base):
    """A suggested rollback. Status stays waiting. No worker performs it."""

    __tablename__ = "approvals"
    __table_args__ = (
        CheckConstraint("action = 'rollback'", name="ck_approval_action"),
        CheckConstraint("status = 'waiting'", name="ck_approval_status"),
        Index("uq_approval_run", "run_id", unique=True),
        Index("ix_approvals_incident_id", "incident_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    incident_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("investigation_runs.id", ondelete="CASCADE"),
    )
    action: Mapped[str] = mapped_column(String(40))
    target: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), default="waiting")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class WorkerBeat(Base):
    """One row per worker process. Health is up when any row is still fresh."""

    __tablename__ = "worker_beats"

    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    beat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
