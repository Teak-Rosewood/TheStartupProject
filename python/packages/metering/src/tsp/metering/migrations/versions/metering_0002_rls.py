"""row-level security on usage_records

Revision ID: metering_0002
Revises: metering_0001

Usage records say what each organization called and spent. Postgres now shows a transaction only
the records of the organization it is scoped to (tsp.db.scope_org), or all of them for maintenance
(tsp.db.scope_all_orgs). No data changes.
"""

from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "metering_0002"
down_revision = "metering_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for stmt in org_policy_sql("usage_records"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in drop_org_policy_sql("usage_records"):
        op.execute(stmt)
