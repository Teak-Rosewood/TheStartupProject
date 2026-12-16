"""row-level security on memberships, invites and API keys

Revision ID: accounts_0002
Revises: accounts_0001

Memberships, invites and API keys belong to one organization. Postgres now shows a transaction
only the rows of the organization it is scoped to (tsp.db.scope_org), or all of them
(tsp.db.scope_all_orgs) for the lookups that start from something other than an organization:
a person's own organizations, an invite token, an API key prefix, and account export and
erasure. Users and organizations themselves are not per organization and stay as they are.
No data changes.
"""

from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "accounts_0002"
down_revision = "accounts_0001"
branch_labels = None
depends_on = None

TABLES = ("memberships", "invites", "api_keys")


def upgrade() -> None:
    for table in TABLES:
        for stmt in org_policy_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in reversed(TABLES):
        for stmt in drop_org_policy_sql(table):
            op.execute(stmt)
