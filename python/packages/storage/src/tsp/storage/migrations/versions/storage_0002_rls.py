"""row-level security on files

Revision ID: storage_0002
Revises: storage_0001

Uploads belong to one organization. Postgres now shows a transaction only the files of the
organization it is scoped to (tsp.db.scope_org), or all of them for maintenance
(tsp.db.scope_all_orgs). No data changes.
"""

from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "storage_0002"
down_revision = "storage_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for stmt in org_policy_sql("files"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in drop_org_policy_sql("files"):
        op.execute(stmt)
