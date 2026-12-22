"""row-level security on the sources tables

Revision ID: sources_0002
Revises: sources_0001

A source belongs to one organization or, with no ``org_id``, to the platform. Postgres now shows a
transaction scoped to an organization (tsp.db.scope_org) its own sources and the platform's, and
lets it write only its own. The runner, the checks, the jobs, the operator routes and the command
line look across organizations (tsp.db.scope_all_orgs) where they need to. Cursors, runs, items and
checks follow their source. No data changes.
"""

from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "sources_0002"
down_revision = "sources_0001"
branch_labels = None
depends_on = None

CHILDREN = ("src_cursors", "src_runs", "src_items", "src_checks")
_PARENT = "EXISTS (SELECT 1 FROM src_sources p WHERE p.id = source_id AND {})"
_OWN = _PARENT.format("p.org_id = current_setting('app.org_id', true)")
_PLATFORM = _PARENT.format("p.org_id IS NULL")


def upgrade() -> None:
    for stmt in org_policy_sql("src_sources"):
        op.execute(stmt)
    op.execute("CREATE POLICY platform_read ON src_sources FOR SELECT USING (org_id IS NULL)")
    for table in CHILDREN:
        for stmt in org_policy_sql(table, _OWN):
            op.execute(stmt)
        op.execute(f"CREATE POLICY platform_read ON {table} FOR SELECT USING ({_PLATFORM})")


def downgrade() -> None:
    for table in (*CHILDREN, "src_sources"):
        op.execute(f"DROP POLICY IF EXISTS platform_read ON {table}")
        for stmt in drop_org_policy_sql(table):
            op.execute(stmt)
