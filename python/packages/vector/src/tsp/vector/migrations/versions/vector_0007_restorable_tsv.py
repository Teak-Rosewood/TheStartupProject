"""let a pg_dump of the search table restore

Revision ID: vector_0007
Revises: vector_0005

``tsp_tsv`` was stored as text and named ``tsp_norm_devanagari`` without a schema. ``pg_restore``
runs with an empty ``search_path``, so creating ``vector_chunks``, whose ``tsv`` column calls
``tsp_tsv``, failed. A ``RETURN`` body is parsed when the function is created, so the call is bound
to the function itself and a dump writes it with its schema. Stored values do not change.
"""

from alembic import op

revision = "vector_0007"
down_revision = "vector_0005"
branch_labels = None
depends_on = None

HEAD = """
CREATE OR REPLACE FUNCTION tsp_tsv(lang text, content text) RETURNS tsvector
LANGUAGE sql IMMUTABLE PARALLEL SAFE
"""

BODY = """CASE lang
  WHEN 'hi' THEN to_tsvector('simple', tsp_norm_devanagari(content))
  WHEN 'en' THEN to_tsvector('english', content)
  ELSE to_tsvector('simple', content)
END"""


def upgrade() -> None:
    op.execute(f"{HEAD} RETURN {BODY}")


def downgrade() -> None:
    op.execute(f"{HEAD} AS $$ SELECT {BODY} $$")
