"""Queue index, the worker that holds a run, and related services."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007_queue_and_related"
down_revision = "0006_worker_beat_name"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "investigation_runs",
        sa.Column("worker_name", sa.String(length=128), nullable=False, server_default=""),
    )
    op.create_index(
        "ix_investigation_runs_queued",
        "investigation_runs",
        ["created_at", "id"],
        unique=False,
        postgresql_where=sa.text("status = 'queued'"),
    )
    op.create_table(
        "incident_services",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("incident_id", sa.Uuid(), nullable=False),
        sa.Column("service", sa.String(length=120), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.CheckConstraint(
            "role IN ('owner', 'related')",
            name="ck_incident_service_role",
        ),
        sa.ForeignKeyConstraint(["incident_id"], ["incidents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_incident_services_incident_id",
        "incident_services",
        ["incident_id"],
    )
    op.create_index(
        "uq_incident_service",
        "incident_services",
        ["incident_id", "service"],
        unique=True,
    )
    op.execute(
        """
        INSERT INTO incident_services (id, incident_id, service, role)
        SELECT gen_random_uuid(), id, service, 'owner'
        FROM incidents
        """
    )


def downgrade() -> None:
    op.drop_index("uq_incident_service", table_name="incident_services")
    op.drop_index("ix_incident_services_incident_id", table_name="incident_services")
    op.drop_table("incident_services")
    op.drop_index("ix_investigation_runs_queued", table_name="investigation_runs")
    op.drop_column("investigation_runs", "worker_name")
