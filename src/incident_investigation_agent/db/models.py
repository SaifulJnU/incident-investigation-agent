"""Postgres records for a case file. The agent writes evidence; people close the case."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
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


class WorkerBeat(Base):
    """One row per worker process. Health is up when any row is still fresh."""

    __tablename__ = "worker_beats"

    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    beat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
