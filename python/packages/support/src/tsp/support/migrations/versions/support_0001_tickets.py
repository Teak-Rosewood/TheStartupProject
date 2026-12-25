"""support tickets and messages

Revision ID: support_0001
Revises:

Both tables carry ``org_id`` and are protected by row-level security: a transaction sees only the
tickets of the organization it is scoped to (tsp.db.scope_org), or all of them for the staff desk
(tsp.db.scope_all_orgs).
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "support_0001"
down_revision = None
branch_labels = ("support",)
depends_on = None

NOW = sa.func.now()


def upgrade() -> None:
    op.create_table(
        "support_tickets",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("org_id", sa.Text, nullable=False),
        sa.Column("requester", sa.Text, nullable=False),
        sa.Column("subject", sa.Text, nullable=False),
        sa.Column("status", sa.Text, server_default="open", nullable=False),
        sa.Column("priority", sa.Text, server_default="normal", nullable=False),
        sa.Column("assignee", sa.Text),
        sa.Column("tags", JSONB, server_default="[]", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("respond_by", sa.DateTime(timezone=True), nullable=False),
        sa.Column("first_response_at", sa.DateTime(timezone=True)),
        sa.Column("solved_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('open','pending','solved','closed')", name="ck_support_tickets_status"
        ),
        sa.CheckConstraint(
            "priority IN ('low','normal','high','urgent')", name="ck_support_tickets_priority"
        ),
    )
    op.create_index("ix_support_tickets_org_created", "support_tickets", ["org_id", "created_at"])
    op.create_index(
        "ix_support_tickets_status_respond_by", "support_tickets", ["status", "respond_by"]
    )
    op.create_table(
        "support_messages",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column(
            "ticket_id",
            sa.Text,
            sa.ForeignKey("support_tickets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("org_id", sa.Text, nullable=False),
        sa.Column("author", sa.Text, nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("meta", JSONB, server_default="{}", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.CheckConstraint("kind IN ('customer','staff','note')", name="ck_support_messages_kind"),
    )
    op.create_index("ix_support_messages_ticket", "support_messages", ["ticket_id", "id"])
    for table in ("support_tickets", "support_messages"):
        for stmt in org_policy_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in ("support_messages", "support_tickets"):
        for stmt in drop_org_policy_sql(table):
            op.execute(stmt)
    op.drop_table("support_messages")
    op.drop_table("support_tickets")
