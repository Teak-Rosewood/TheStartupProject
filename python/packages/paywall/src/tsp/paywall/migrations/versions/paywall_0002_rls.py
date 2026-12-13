"""row-level security on every paywall table

Revision ID: paywall_0002
Revises: paywall_0001

Paywall policies, reading history, gift links, credit balances and unlocks are per organization.
Postgres now shows a transaction only the rows of the organization it is scoped to
(tsp.db.scope_org), or all of them for maintenance (tsp.db.scope_all_orgs). No data changes.
"""

from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "paywall_0002"
down_revision = "paywall_0001"
branch_labels = None
depends_on = None

TABLES = ("pw_policies", "pw_reads", "pw_gifts", "pw_credits", "pw_unlocks")


def upgrade() -> None:
    for stmt in [s for t in TABLES for s in org_policy_sql(t)]:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in [s for t in reversed(TABLES) for s in drop_org_policy_sql(t)]:
        op.execute(stmt)
