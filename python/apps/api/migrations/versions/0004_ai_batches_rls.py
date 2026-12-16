"""row-level security on ai_batches

Revision ID: 0004
Revises: 0003

A batch and its collected results belong to one organization. Postgres now shows a transaction only
the batches of the organization it is scoped to (tsp.db.scope_org), or all of them for the
collector job (tsp.db.scope_all_orgs). No data changes.
"""

from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "0004"
down_revision = "0003"


def upgrade() -> None:
    for stmt in org_policy_sql("ai_batches"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in drop_org_policy_sql("ai_batches"):
        op.execute(stmt)
