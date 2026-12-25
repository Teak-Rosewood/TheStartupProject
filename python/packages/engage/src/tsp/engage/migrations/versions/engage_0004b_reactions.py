"""reader reactions: one per reader per item

Revision ID: engage_0004b
Revises: engage_0003
"""

import sqlalchemy as sa
from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "engage_0004b"
down_revision = "engage_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "en_reactions",
        sa.Column("user_id", sa.Text, primary_key=True),
        sa.Column("item_id", sa.Text, primary_key=True),
        sa.Column("org_id", sa.Text, nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_en_reactions_item", "en_reactions", ["org_id", "item_id", "kind"])
    for stmt in org_policy_sql("en_reactions"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in drop_org_policy_sql("en_reactions"):
        op.execute(stmt)
    op.drop_table("en_reactions")
