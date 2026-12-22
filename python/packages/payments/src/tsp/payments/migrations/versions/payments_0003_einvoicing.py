"""e-invoicing: the IRN and acknowledgement on invoices, city and PIN code on billing profiles

Revision ID: payments_0003
Revises: payments_0002

GST e-invoicing needs the buyer's city and PIN code, and stores what the Invoice Registration
Portal returns on the invoice itself. All columns are nullable; no data changes. The invoices
table's row-level security covers the new columns.
"""

import sqlalchemy as sa
from alembic import op

revision = "payments_0003"
down_revision = "payments_0002"
branch_labels = None
depends_on = None

PROFILE = ("city", "pincode")
INVOICE_TEXT = ("irn", "irn_status", "irn_ack_no", "irn_signed_qr", "irn_error")
INVOICE_TIME = ("irn_ack_at", "irn_tried_at", "irn_cancelled_at")


def upgrade() -> None:
    for name in PROFILE:
        op.add_column("billing_profiles", sa.Column(name, sa.Text))
    for name in INVOICE_TEXT:
        op.add_column("invoices", sa.Column(name, sa.Text))
    for name in INVOICE_TIME:
        op.add_column("invoices", sa.Column(name, sa.DateTime(timezone=True)))


def downgrade() -> None:
    for name in (*INVOICE_TIME, *INVOICE_TEXT):
        op.drop_column("invoices", name)
    for name in PROFILE:
        op.drop_column("billing_profiles", name)
