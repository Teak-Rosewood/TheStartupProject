"""trial extension and winback offers

Revision ID: paywall_0005b
Revises: paywall_0004

One row per offer made to a reader. Per organization, so it gets the same row-level security as
the other paywall tables. Rollback drops the table and the offers recorded in it.
"""

import sqlalchemy as sa
from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "paywall_0005b"
down_revision = "paywall_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "pw_offers",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("org_id", sa.Text, nullable=False),
        sa.Column("user_id", sa.Text, nullable=False),
        sa.Column("rule_code", sa.Text, nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("days", sa.Integer, server_default="0", nullable=False),
        sa.Column("discount_percent", sa.Integer, server_default="0", nullable=False),
        sa.Column("state", sa.Text, server_default="granted", nullable=False),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("redeemed_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_pw_offers_user", "pw_offers", ["org_id", "user_id"])
    for stmt in org_policy_sql("pw_offers"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in drop_org_policy_sql("pw_offers"):
        op.execute(stmt)
    op.drop_table("pw_offers")
