"""coupon codes and their redemptions

Revision ID: payments_0004
Revises: payments_0003

Coupons are a catalogue you define (not per organization); each redemption belongs to the
organization that used it and is hidden from the others by row-level security.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "payments_0004"
down_revision = "payments_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "coupons",
        sa.Column("code", sa.Text, primary_key=True),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("value", sa.BigInteger, nullable=False),
        sa.Column("currency", sa.Text),
        sa.Column("plan_codes", postgresql.JSONB, nullable=False, server_default="[]"),
        sa.Column("max_uses", sa.Integer),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("active", sa.Boolean, nullable=False, server_default="true"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('percent', 'fixed')", name="coupons_kind"),
        sa.CheckConstraint("value > 0", name="coupons_value"),
    )
    op.create_table(
        "coupon_redemptions",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("code", sa.Text, sa.ForeignKey("coupons.code"), nullable=False, index=True),
        sa.Column("org_id", sa.Text, nullable=False, index=True),
        sa.Column("payment_id", sa.Text, nullable=False, unique=True),
        sa.Column("discount", sa.BigInteger, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    for stmt in org_policy_sql("coupon_redemptions"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in drop_org_policy_sql("coupon_redemptions"):
        op.execute(stmt)
    op.drop_table("coupon_redemptions")
    op.drop_table("coupons")
