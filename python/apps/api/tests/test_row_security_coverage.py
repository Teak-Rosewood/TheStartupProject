"""Every organization-scoped table the image migrates must have row-level security, except the
ones listed below, which predate the policies (docs/status.md, Known issues). A new module that
adds an ``org_id`` table without a policy fails here instead of leaking across tenants live."""

import asyncio
import os
from pathlib import Path

import pytest
from api_support import ALL_TABLES
from sqlalchemy import text
from tsp.db import Database, upgrade

DB = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
MIGRATIONS = Path(__file__).parents[1] / "migrations"

# Organization-scoped tables still without row-level security. Their services filter by
# organization in every query. Remove a table from this list when its module adds a policy.
KNOWN_WITHOUT_POLICY = frozenset(
    {
        "ai_batches",
        "api_keys",
        "billing_profiles",
        "crawl_pages",
        "crawl_sources",
        "credit_accounts",
        "credit_ledger",
        "events",
        "files",
        "invites",
        "invoices",
        "memberships",
        "payment_customers",
        "payments",
        "subscriptions",
        "vector_collections",
        "vector_documents",
    }
)

TENANT_TABLES = text(
    """
    SELECT c.relname,
           c.relrowsecurity AND EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid)
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p')
      AND EXISTS (
        SELECT 1 FROM pg_attribute a
        WHERE a.attrelid = c.oid AND a.attname = 'org_id' AND NOT a.attisdropped
      )
    ORDER BY 1
    """
)


async def _drop(d: Database) -> None:
    async with d.session() as s:
        await s.execute(text("ALTER TABLE IF EXISTS audit_log DISABLE TRIGGER USER"))
        for fk in ("fk_cms_items_current", "fk_cms_items_published"):
            await s.execute(text(f"ALTER TABLE IF EXISTS cms_items DROP CONSTRAINT IF EXISTS {fk}"))
        await s.execute(text(f"DROP TABLE IF EXISTS {ALL_TABLES} CASCADE"))
        await s.execute(text("DROP FUNCTION IF EXISTS tsp_audit_log_immutable() CASCADE"))


def test_every_org_scoped_table_has_row_level_security():
    from tsp_api.main import MIGRATE_MODULES

    async def tables() -> dict[str, bool]:
        d = Database(DB)
        try:
            await d.ping()
        except Exception:
            pytest.skip("local services not running (docker compose up -d)")
        try:
            await _drop(d)
            await asyncio.to_thread(upgrade, DB, MIGRATIONS, modules=list(MIGRATE_MODULES))
            async with d.session() as s:
                return {name: protected for name, protected in (await s.execute(TENANT_TABLES))}
        finally:
            await _drop(d)
            await d.dispose()

    found = asyncio.run(tables())
    assert found, "no organization-scoped tables found; did the migrations run?"
    unprotected = {t for t, ok in found.items() if not ok}
    new = sorted(unprotected - KNOWN_WITHOUT_POLICY)
    assert not new, (
        f"{new} have an org_id column but no row-level security policy. Add one in the module's "
        "migration (see the paywall_0002 or engage_0003 migrations) and scope its queries with "
        "tsp.db.scope_org."
    )
    fixed = sorted(KNOWN_WITHOUT_POLICY - unprotected)
    assert not fixed, f"{fixed} are protected now (or gone); remove them from KNOWN_WITHOUT_POLICY"
