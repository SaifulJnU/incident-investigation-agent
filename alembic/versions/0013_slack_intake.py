"""Slack message id on a case, so a repeated channel message stays one case."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0013_slack_intake"
down_revision = "0012_pagerduty_intake"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "incidents",
        sa.Column("slack_message_id", sa.String(80), nullable=True),
    )
    op.create_index(
        "uq_incident_slack",
        "incidents",
        ["slack_message_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_incident_slack", table_name="incidents")
    op.drop_column("incidents", "slack_message_id")
