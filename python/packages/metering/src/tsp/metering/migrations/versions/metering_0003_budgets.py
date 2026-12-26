"""monthly credit budgets with alert marks

Revision ID: metering_0003
Revises: metering_0002

One row per organization that set a monthly budget in credits. ``alerted_period`` and
``alerted_level`` remember the highest alert already sent for a month (80 or 100), so each
threshold fires once a month. The table has the usual organization policy.
"""

import sqlalchemy as sa
from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "metering_0003"
down_revision = "metering_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "usage_budgets",
        sa.Column("org_id", sa.Text, primary_key=True),
        sa.Column("monthly_credits", sa.BigInteger, nullable=False),
        sa.Column("alerted_period", sa.Text),
        sa.Column("alerted_level", sa.Integer, nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    for stmt in org_policy_sql("usage_budgets"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in drop_org_policy_sql("usage_budgets"):
        op.execute(stmt)
    op.drop_table("usage_budgets")
