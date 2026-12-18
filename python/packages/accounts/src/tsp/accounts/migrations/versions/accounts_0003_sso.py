"""single sign-on connections and domains

Revision ID: accounts_0003
Revises: accounts_0002

An organization's own SAML or OIDC identity provider (sso_connections, one per organization) and
the email domains it claims (sso_domains). A domain counts once a DNS TXT record proves the
organization controls it; a verified domain belongs to one organization. Both tables are per
organization and get the same row-level security as memberships.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "accounts_0003"
down_revision = "accounts_0002"
branch_labels = None
depends_on = None

_TS = sa.DateTime(timezone=True)
TABLES = ("sso_connections", "sso_domains")


def upgrade() -> None:
    op.create_table(
        "sso_connections",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("org_id", sa.Text, sa.ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider", sa.Text, nullable=False, unique=True),
        sa.Column("protocol", sa.Text, nullable=False),
        sa.Column("settings", JSONB, server_default="{}", nullable=False),
        sa.Column("default_role", sa.Text, server_default="member", nullable=False),
        sa.Column("required", sa.Boolean, server_default="false", nullable=False),
        sa.Column("enabled", sa.Boolean, server_default="false", nullable=False),
        sa.Column("created_by", sa.Text, nullable=False),
        sa.Column("created_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("org_id", name="uq_sso_connections_org_id"),
        sa.CheckConstraint("protocol IN ('saml', 'oidc')", name="ck_sso_connections_protocol"),
        sa.CheckConstraint(
            "default_role IN ('member', 'admin')", name="ck_sso_connections_default_role"
        ),
    )
    op.create_table(
        "sso_domains",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("org_id", sa.Text, sa.ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("domain", sa.Text, nullable=False),
        sa.Column("token", sa.Text, nullable=False),
        sa.Column("created_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.Column("verified_at", _TS),
    )
    op.create_index("ix_sso_domains_org_domain", "sso_domains", ["org_id", "domain"], unique=True)
    op.create_index(
        "ux_sso_domains_verified",
        "sso_domains",
        ["domain"],
        unique=True,
        postgresql_where=sa.text("verified_at IS NOT NULL"),
    )
    for table in TABLES:
        for stmt in org_policy_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in reversed(TABLES):
        for stmt in drop_org_policy_sql(table):
            op.execute(stmt)
    op.drop_table("sso_domains")
    op.drop_table("sso_connections")
