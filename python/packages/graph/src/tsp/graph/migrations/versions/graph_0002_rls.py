"""row-level security on the knowledge graph

Revision ID: graph_0002
Revises: graph_0001

Every graph table belongs to one organization. Postgres now shows a transaction only the rows of the
organization it is scoped to (tsp.db.scope_org), or all of them for maintenance
(tsp.db.scope_all_orgs). GraphService, SeriesService and enrich_on_demand scope their session to the
organization they are given. No data changes.
"""

from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "graph_0002"
down_revision = "graph_0001"
branch_labels = None
depends_on = None

TABLES = (
    "g_entities",
    "g_aliases",
    "g_documents",
    "g_claims",
    "g_links",
    "g_stances",
    "g_series",
    "g_observations",
    "g_enrichments",
)


def upgrade() -> None:
    for table in TABLES:
        for stmt in org_policy_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in reversed(TABLES):
        for stmt in drop_org_policy_sql(table):
            op.execute(stmt)
