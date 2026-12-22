"""Every organization-scoped table the image migrates must have row-level security, except the
few listed below that are shared by design. A new module that adds an ``org_id`` table without a
policy fails here instead of leaking across tenants live."""

import asyncio
import os
from pathlib import Path

import pytest
from api_support import ALL_TABLES
from sqlalchemy import text
from tsp.db import Database, upgrade

DB = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
MIGRATIONS = Path(__file__).parents[1] / "migrations"

# Tables with an org_id column that are not tenant data, and why. Adding one here needs a reason
# a reviewer can check; anything holding a customer's own records gets a policy instead.
SHARED_BY_DESIGN = {
    "events": (
        "first-party product analytics: org_id is optional attribution, the collect route stores "
        "anonymous events with none, and only the staff metrics page and the retention job read it"
    ),
}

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


# The deployed worker adds these (TSP_MIGRATE_EXTRA_MODULES). Their libraries do not scope their
# sessions yet, so switching the worker on adds tables with no policy (docs/status.md). Only the
# worker reads and writes them: the sample API mounts no route over them.
WORKER_UNPROTECTED = {"src_sources", "tr_candidates", "tr_signals", "tr_topics"}


def migrated_tables(modules: list[str]) -> dict[str, bool]:
    """Each table with an ``org_id`` column after migrating ``modules``, and whether it has a
    policy."""

    async def tables() -> dict[str, bool]:
        d = Database(DB)
        try:
            await d.ping()
        except Exception:
            pytest.skip("local services not running (docker compose up -d)")
        try:
            await _drop(d)
            await asyncio.to_thread(upgrade, DB, MIGRATIONS, modules=modules)
            async with d.session() as s:
                return {name: protected for name, protected in (await s.execute(TENANT_TABLES))}
        finally:
            await _drop(d)
            await d.dispose()

    return asyncio.run(tables())


def test_every_org_scoped_table_has_row_level_security():
    from tsp_api.main import MIGRATE_MODULES

    found = migrated_tables(list(MIGRATE_MODULES))
    assert found, "no organization-scoped tables found; did the migrations run?"
    unprotected = {t for t, ok in found.items() if not ok}
    new = sorted(unprotected - SHARED_BY_DESIGN.keys())
    assert not new, (
        f"{new} have an org_id column but no row-level security policy. Add one in the module's "
        "migration (see the paywall_0002 or engage_0003 migrations) and scope its queries with "
        "tsp.db.scope_org."
    )
    stale = sorted(SHARED_BY_DESIGN.keys() - unprotected)
    assert not stale, f"{stale} are protected now (or gone); remove them from SHARED_BY_DESIGN"


def test_the_worker_tables_are_the_only_ones_it_adds_without_a_policy():
    from tsp_api.main import migrate_modules

    modules = migrate_modules({"TSP_MIGRATE_EXTRA_MODULES": "tsp.sources,tsp.trends,tsp.graph"})
    found = migrated_tables(modules)
    assert any(t.startswith("g_") for t in found), "the worker's modules did not migrate"
    unprotected = {t for t, ok in found.items() if not ok}
    assert unprotected == SHARED_BY_DESIGN.keys() | WORKER_UNPROTECTED
