"""webhook endpoints that keep failing are turned off

Revision ID: notify_0003
Revises: notify_0002

``failures`` counts failed deliveries in a row; ``disabled_at`` and ``disabled_reason`` say when
and why an endpoint was turned off, automatically or by an admin.
"""

import sqlalchemy as sa
from alembic import op

revision = "notify_0003"
down_revision = "notify_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "webhook_endpoints",
        sa.Column("failures", sa.Integer, server_default="0", nullable=False),
    )
    op.add_column("webhook_endpoints", sa.Column("disabled_at", sa.DateTime(timezone=True)))
    op.add_column("webhook_endpoints", sa.Column("disabled_reason", sa.Text))


def downgrade() -> None:
    op.drop_column("webhook_endpoints", "disabled_reason")
    op.drop_column("webhook_endpoints", "disabled_at")
    op.drop_column("webhook_endpoints", "failures")
