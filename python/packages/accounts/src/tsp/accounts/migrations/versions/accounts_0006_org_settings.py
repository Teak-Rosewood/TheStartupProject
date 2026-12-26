"""per-organization settings and their change history

Revision ID: accounts_0006
Revises: accounts_0005

Settings are key/value pairs (JSON) an organization's admins set; every change is kept in the
history table. Both tables are per organization and get row-level security.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "accounts_0006"
down_revision = "accounts_0005"
branch_labels = None
depends_on = None

TABLES = ("org_settings", "org_setting_history")


def upgrade() -> None:
    op.create_table(
        "org_settings",
        sa.Column(
            "org_id", sa.Text, sa.ForeignKey("orgs.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("key", sa.Text, primary_key=True),
        sa.Column("value", postgresql.JSONB, nullable=False),
        sa.Column("updated_by", sa.Text),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_table(
        "org_setting_history",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("org_id", sa.Text, sa.ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key", sa.Text, nullable=False),
        sa.Column("before", postgresql.JSONB),
        sa.Column("after", postgresql.JSONB),
        sa.Column("changed_by", sa.Text),
        sa.Column("changed_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_org_setting_history_org_key", "org_setting_history", ["org_id", "key"])
    for table in TABLES:
        for stmt in org_policy_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in reversed(TABLES):
        for stmt in drop_org_policy_sql(table):
            op.execute(stmt)
    op.drop_table("org_setting_history")
    op.drop_table("org_settings")
