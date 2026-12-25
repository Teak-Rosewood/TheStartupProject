"""passage count on vector_documents

Revision ID: vector_0005
Revises: vector_0004

The plan's passage limit counted rows of vector_chunks, which only the pgvector store fills. Each
document now records how many passages it has. Documents already in vector_chunks are counted here;
those held by another store count from when they are next indexed.
"""

import sqlalchemy as sa
from alembic import op
from tsp.db.rls import SCOPE_SETTING

revision = "vector_0005"
down_revision = "vector_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "vector_documents",
        sa.Column("chunk_count", sa.Integer, nullable=False, server_default="0"),
    )
    op.execute(f"SELECT set_config('{SCOPE_SETTING}', 'all', true)")  # row security is forced
    op.execute(
        "UPDATE vector_documents d SET chunk_count = c.n FROM "
        "(SELECT document_id, count(*) AS n FROM vector_chunks GROUP BY document_id) c "
        "WHERE c.document_id = d.id"
    )
    op.execute(f"SELECT set_config('{SCOPE_SETTING}', '', true)")


def downgrade() -> None:
    op.drop_column("vector_documents", "chunk_count")
