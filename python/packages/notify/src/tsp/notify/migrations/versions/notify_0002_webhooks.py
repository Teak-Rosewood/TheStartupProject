"""outbound webhooks: endpoints and deliveries, with row-level security

Revision ID: notify_0002
Revises: notify_0001

Both tables belong to one organization: a transaction sees only the rows of the organization it
is scoped to (tsp.db.scope_org), or all of them for maintenance (tsp.db.scope_all_orgs).
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "notify_0002"
down_revision = "notify_0001"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "webhook_endpoints",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("org_id", sa.Text, nullable=False),
        sa.Column("url", sa.Text, nullable=False),
        sa.Column("events", ARRAY(sa.Text), nullable=False),
        sa.Column("description", sa.Text, server_default="", nullable=False),
        sa.Column("secret", sa.Text, nullable=False),
        sa.Column("previous_secret", sa.Text),
        sa.Column("previous_secret_until", TS),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_webhook_endpoints_org_id", "webhook_endpoints", ["org_id"])
    op.create_table(
        "webhook_deliveries",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("org_id", sa.Text, nullable=False),
        sa.Column(
            "endpoint_id",
            sa.Text,
            sa.ForeignKey("webhook_endpoints.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("event", sa.Text, nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("status", sa.Text, server_default="pending", nullable=False),
        sa.Column("attempts", sa.Integer, server_default="0", nullable=False),
        sa.Column("next_attempt_at", TS),
        sa.Column("last_status", sa.Integer),
        sa.Column("last_error", sa.Text),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("delivered_at", TS),
    )
    op.create_index(
        "ix_webhook_deliveries_org_created", "webhook_deliveries", ["org_id", "created_at"]
    )
    op.create_index("ix_webhook_deliveries_endpoint_id", "webhook_deliveries", ["endpoint_id"])
    for table in ("webhook_endpoints", "webhook_deliveries"):
        for stmt in org_policy_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in ("webhook_deliveries", "webhook_endpoints"):
        for stmt in drop_org_policy_sql(table):
            op.execute(stmt)
        op.drop_table(table)
