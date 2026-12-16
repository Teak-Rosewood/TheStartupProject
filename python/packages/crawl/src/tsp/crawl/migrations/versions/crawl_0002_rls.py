"""row-level security on crawl_sources and crawl_pages

Revision ID: crawl_0002
Revises: crawl_0001

A crawl source and its pages belong to one organization. Postgres now shows a transaction only the
rows of the organization it is scoped to (tsp.db.scope_org), or all of them for maintenance
(tsp.db.scope_all_orgs): the refresh schedule and account export and erasure. No data changes.
"""

from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "crawl_0002"
down_revision = "crawl_0001"
branch_labels = None
depends_on = None

TABLES = ("crawl_sources", "crawl_pages")


def upgrade() -> None:
    for table in TABLES:
        for stmt in org_policy_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in reversed(TABLES):
        for stmt in drop_org_policy_sql(table):
            op.execute(stmt)
