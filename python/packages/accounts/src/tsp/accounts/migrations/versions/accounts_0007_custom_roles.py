"""custom roles: named permission sets assigned to members

Revision ID: accounts_0007
Revises: accounts_0006

A member keeps their base role (member, admin or owner) for the hierarchy and may also carry one
custom role, which then decides which registered permissions they hold. No data changes.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "accounts_0007"
down_revision = "accounts_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "org_roles",
        sa.Column(
            "org_id", sa.Text, sa.ForeignKey("orgs.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("name", sa.Text, primary_key=True),
        sa.Column("permissions", postgresql.JSONB, nullable=False, server_default="[]"),
        sa.Column("created_by", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    for stmt in org_policy_sql("org_roles"):
        op.execute(stmt)
    op.add_column("memberships", sa.Column("custom_role", sa.Text))


def downgrade() -> None:
    op.drop_column("memberships", "custom_role")
    for stmt in drop_org_policy_sql("org_roles"):
        op.execute(stmt)
    op.drop_table("org_roles")
