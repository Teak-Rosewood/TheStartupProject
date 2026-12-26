"""poll result snapshots over time

Revision ID: engage_0004
Revises: engage_0003

One row per poll and hour holds the aggregate as it stood then (``before``, ``after`` and
``mean_shift`` are null while fewer than ``min_k`` people are behind them), so a chart can show how a
crowd's position moved. Row-level security, like every engage table.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "engage_0004"
down_revision = "engage_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "en_poll_snapshots",
        sa.Column(
            "poll_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("en_polls.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("at", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("org_id", sa.Text, nullable=False),
        sa.Column("n_before", sa.Integer, nullable=False),
        sa.Column("n_after", sa.Integer, nullable=False),
        sa.Column("before", postgresql.JSONB),
        sa.Column("after", postgresql.JSONB),
        sa.Column("mean_shift", postgresql.JSONB),
    )
    for stmt in org_policy_sql("en_poll_snapshots"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in drop_org_policy_sql("en_poll_snapshots"):
        op.execute(stmt)
    op.drop_table("en_poll_snapshots")
