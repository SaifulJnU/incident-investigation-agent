"""PagerDuty incident id on a case, so a repeated webhook stays one case."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0012_pagerduty_intake"
down_revision = "0011_run_cost"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "incidents",
        sa.Column("pagerduty_incident_id", sa.String(40), nullable=True),
    )
    op.create_index(
        "uq_incident_pagerduty",
        "incidents",
        ["pagerduty_incident_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_incident_pagerduty", table_name="incidents")
    op.drop_column("incidents", "pagerduty_incident_id")
