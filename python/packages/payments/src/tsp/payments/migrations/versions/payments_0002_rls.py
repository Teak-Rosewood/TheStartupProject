"""row-level security on billing tables

Revision ID: payments_0002
Revises: payments_0001

Billing profiles, customers, subscriptions, payments, invoices and credits belong to one
organization. Postgres now shows a transaction only the rows of the organization it is scoped to
(tsp.db.scope_org), or all of them for gateway webhooks and staff work (tsp.db.scope_all_orgs).
Plans, refunds, transfers, webhook events and invoice sequences are not per organization and stay
as they are. No data changes.
"""

from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "payments_0002"
down_revision = "payments_0001"
branch_labels = None
depends_on = None

TABLES = (
    "billing_profiles",
    "payment_customers",
    "subscriptions",
    "payments",
    "invoices",
    "credit_accounts",
    "credit_ledger",
)


def upgrade() -> None:
    for table in TABLES:
        for stmt in org_policy_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in reversed(TABLES):
        for stmt in drop_org_policy_sql(table):
            op.execute(stmt)
