"""near-duplicate signature on vector_documents

Revision ID: vector_0006
Revises: vector_0005

A MinHash signature of each document's text, kept so a new document can be compared with the
collection without reading every body again. Empty for documents indexed before this. A document
skipped as a near-duplicate of another gets the new status ``duplicate``.
"""

import sqlalchemy as sa
from alembic import op
from tsp.db.rls import SCOPE_SETTING

revision = "vector_0006"
down_revision = "vector_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("vector_documents", sa.Column("signature", sa.Text, nullable=True))
    op.drop_constraint("ck_vector_documents_status", "vector_documents", type_="check")
    op.create_check_constraint(
        "ck_vector_documents_status",
        "vector_documents",
        "status IN ('pending','ready','failed','deleting','duplicate')",
    )


def downgrade() -> None:
    op.execute(f"SELECT set_config('{SCOPE_SETTING}', 'all', true)")  # row security is forced
    op.execute("DELETE FROM vector_documents WHERE status = 'duplicate'")
    op.execute(f"SELECT set_config('{SCOPE_SETTING}', '', true)")
    op.drop_constraint("ck_vector_documents_status", "vector_documents", type_="check")
    op.create_check_constraint(
        "ck_vector_documents_status",
        "vector_documents",
        "status IN ('pending','ready','failed','deleting')",
    )
    op.drop_column("vector_documents", "signature")
