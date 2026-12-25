"""a log of topic merges and splits

Revision ID: trends_0004
Revises: trends_0003
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "trends_0004"
down_revision = "trends_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tr_topic_changes",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("org_id", sa.Text, nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("source_keys", ARRAY(sa.Text), nullable=False),
        sa.Column("target_keys", ARRAY(sa.Text), nullable=False),
        sa.Column("actor", sa.Text),
        sa.Column("moved_signals", sa.Integer, nullable=False, server_default="0"),
        sa.Column("moved_candidates", sa.Integer, nullable=False, server_default="0"),
        sa.Column("details", JSONB, nullable=False, server_default="{}"),
        sa.CheckConstraint("kind IN ('merge', 'split')", name="ck_tr_topic_changes_kind"),
    )
    op.create_index("ix_tr_topic_changes_org_at", "tr_topic_changes", ["org_id", "at"])
    for stmt in org_policy_sql("tr_topic_changes"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in drop_org_policy_sql("tr_topic_changes"):
        op.execute(stmt)
    op.drop_table("tr_topic_changes")
