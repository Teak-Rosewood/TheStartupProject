"""shared row policy on vector_chunks

Revision ID: vector_0004
Revises: vector_0003

vector_chunks got its policy in vector_0001, before tsp.db had a shared one, so it matched only
app.org_id: a transaction scoped to every organization (tsp.db.scope_all_orgs, used by erasure
and other maintenance) saw no chunks. The policy is now the shared one, like every other tenant
table. No data changes.
"""

from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "vector_0004"
down_revision = "vector_0003"
branch_labels = None
depends_on = None

_OLD = (
    "CREATE POLICY org_isolation ON vector_chunks "
    "USING (org_id = current_setting('app.org_id', true)) "
    "WITH CHECK (org_id = current_setting('app.org_id', true))"
)


def upgrade() -> None:
    for stmt in drop_org_policy_sql("vector_chunks") + org_policy_sql("vector_chunks"):
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS org_isolation ON vector_chunks")
    op.execute(_OLD)
