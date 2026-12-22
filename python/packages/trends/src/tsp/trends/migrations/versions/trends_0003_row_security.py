"""row-level security on the trends tables

Revision ID: trends_0003
Revises: trends_0002

Topics, signals and candidates belong to one organization. Postgres now shows a transaction only the
rows of the organization it is scoped to (tsp.db.scope_org), or all of them for maintenance
(tsp.db.scope_all_orgs): listing the organizations with topics and pruning old signals. No data
changes.
"""

from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "trends_0003"
down_revision = "trends_0002"
branch_labels = None
depends_on = None

TABLES = ("tr_topics", "tr_signals", "tr_candidates")


def upgrade() -> None:
    for table in TABLES:
        for stmt in org_policy_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in reversed(TABLES):
        for stmt in drop_org_policy_sql(table):
            op.execute(stmt)
