"""row-level security on the rest of the CMS

Revision ID: cms_0005
Revises: cms_0004

Items, their versions, language variants, publish check results, review records, the corrections
log, disclosure wording and restricted-mode windows. Postgres now shows a transaction only the rows
of the organization it is scoped to (tsp.db.scope_org), or all of them for maintenance
(tsp.db.scope_all_orgs). Versions, variants and reviews inherit their item's visibility, and check
results their version's. The complaints desk has had this since cms_0004. No data changes.
"""

from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "cms_0005"
down_revision = "cms_0004"
branch_labels = None
depends_on = None

OWN_ORG = ("cms_items", "cms_corrections", "cms_disclosure_templates", "cms_windows")
ITEM_USING = "EXISTS (SELECT 1 FROM cms_items i WHERE i.id = item_id)"
OF_ITEM = ("cms_versions", "cms_variants", "cms_reviews")
CHECKS_USING = "EXISTS (SELECT 1 FROM cms_versions v WHERE v.id = version_id)"


def upgrade() -> None:
    stmts = [s for t in OWN_ORG for s in org_policy_sql(t)]
    stmts += [s for t in OF_ITEM for s in org_policy_sql(t, using=ITEM_USING)]
    stmts += org_policy_sql("cms_check_results", using=CHECKS_USING)
    for stmt in stmts:
        op.execute(stmt)


def downgrade() -> None:
    stmts = drop_org_policy_sql("cms_check_results")
    stmts += [s for t in reversed(OF_ITEM) for s in drop_org_policy_sql(t)]
    stmts += [s for t in reversed(OWN_ORG) for s in drop_org_policy_sql(t)]
    for stmt in stmts:
        op.execute(stmt)
