"""row-level security on vector_collections and vector_documents

Revision ID: vector_0003
Revises: vector_0002

Collections and documents (titles, sources and text waiting to be indexed) belong to one
organization, like their chunks. Postgres now shows a transaction only the rows of the organization
it is scoped to (tsp.db.scope_org), or all of them for maintenance (tsp.db.scope_all_orgs). Account
erasure looks across organizations that way. No data changes.
"""

from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "vector_0003"
down_revision = "vector_0002"
branch_labels = None
depends_on = None

TABLES = ("vector_collections", "vector_documents")


def upgrade() -> None:
    for table in TABLES:
        for stmt in org_policy_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in reversed(TABLES):
        for stmt in drop_org_policy_sql(table):
            op.execute(stmt)
