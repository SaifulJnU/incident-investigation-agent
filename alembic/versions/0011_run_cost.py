"""Token counts and a dollar cost on a finished run."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0011_run_cost"
down_revision = "0010_handoff"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("investigation_runs", sa.Column("input_tokens", sa.Integer(), nullable=True))
    op.add_column("investigation_runs", sa.Column("output_tokens", sa.Integer(), nullable=True))
    op.add_column("investigation_runs", sa.Column("cost_usd", sa.Numeric(12, 6), nullable=True))
    op.create_check_constraint(
        "ck_run_input_tokens",
        "investigation_runs",
        "input_tokens IS NULL OR input_tokens >= 0",
    )
    op.create_check_constraint(
        "ck_run_output_tokens",
        "investigation_runs",
        "output_tokens IS NULL OR output_tokens >= 0",
    )
    op.create_check_constraint(
        "ck_run_cost",
        "investigation_runs",
        "cost_usd IS NULL OR cost_usd >= 0",
    )


def downgrade() -> None:
    op.drop_constraint("ck_run_cost", "investigation_runs", type_="check")
    op.drop_constraint("ck_run_output_tokens", "investigation_runs", type_="check")
    op.drop_constraint("ck_run_input_tokens", "investigation_runs", type_="check")
    op.drop_column("investigation_runs", "cost_usd")
    op.drop_column("investigation_runs", "output_tokens")
    op.drop_column("investigation_runs", "input_tokens")
