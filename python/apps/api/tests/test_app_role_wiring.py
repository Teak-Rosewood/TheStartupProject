"""Migrate on start as the owner, serve as the ordinary app role: the deployed configuration."""

import asyncio
import logging
import os
from pathlib import Path

import pytest
from api_support import ALL_TABLES
from fastapi.testclient import TestClient
from sqlalchemy import make_url, text
from tsp.auth import Claims
from tsp.db import Database, role_problems, url_as
from tsp.server import Settings, current_user

DB = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
MIGRATIONS = Path(__file__).parents[1] / "migrations"
MODULES = "tsp.audit,tsp.compliance,tsp.accounts,tsp.payments,tsp.jobs,tsp.notify,tsp.growth,tsp.flags,tsp.storage,tsp.metering,tsp.cms"
ROLE, PASSWORD = "tsp_app_deployed", "deployed-pass"
ANN = "aaaaaaaa-0000-0000-0000-00000000000a"


async def _drop():
    d = Database(DB)
    async with d.session() as s:
        await s.execute(text("ALTER TABLE IF EXISTS audit_log DISABLE TRIGGER USER"))
        for fk in ("fk_cms_items_current", "fk_cms_items_published"):
            await s.execute(text(f"ALTER TABLE IF EXISTS cms_items DROP CONSTRAINT IF EXISTS {fk}"))
        await s.execute(text(f"DROP TABLE IF EXISTS {ALL_TABLES} CASCADE"))
        await s.execute(text("DROP FUNCTION IF EXISTS tsp_audit_log_immutable() CASCADE"))
    await d.dispose()


def deployed_env() -> dict[str, str]:
    """The variables ECS injects: shared host/port/name, the app's own user, the owner's user."""
    owner = make_url(DB)
    return {
        "DB_HOST": owner.host or "127.0.0.1",
        "DB_PORT": str(owner.port or 5432),
        "DB_NAME": owner.database or "test",
        "DB_USER": ROLE,
        "DB_PASSWORD": PASSWORD,
        "DB_MIGRATE_USER": owner.username or "postgres",
        "DB_MIGRATE_PASSWORD": owner.password or "",
        "TSP_MIGRATE_ON_START": "1",
        "TSP_MIGRATIONS": str(MIGRATIONS),
        "TSP_MIGRATE_MODULES": MODULES,
        "TSP_ENV": "prod",
    }


@pytest.fixture
def deployed(monkeypatch):
    try:
        asyncio.run(_drop())
    except Exception:
        pytest.skip("local services not running (docker compose up -d)")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for k, v in deployed_env().items():
        monkeypatch.setenv(k, v)
    yield Settings.from_env()
    asyncio.run(_drop())


def test_migrate_on_start_provisions_the_app_role_and_the_api_serves_as_it(deployed, caplog):
    import tsp_api.main as main

    assert deployed.database_url == url_as(DB, ROLE, PASSWORD)
    main.migrate_on_start(deployed)

    async def check():
        app = Database(deployed.database_url)
        try:
            async with app.engine.connect() as conn:
                assert await role_problems(conn) == []
                who = (await conn.execute(text("SELECT current_user"))).scalar()
                assert who == ROLE
                # rows only: the schema stays the owner's
                with pytest.raises(Exception, match="permission denied"):
                    await conn.execute(text("CREATE TABLE tsp_app_role_probe (id int)"))
        finally:
            await app.dispose()

    asyncio.run(check())

    caplog.set_level(logging.WARNING, logger="tsp.server")
    app = main.build_app()
    app.dependency_overrides[current_user] = lambda: Claims(
        sub=ANN,
        token_use="id",
        email="ann@example.com",
        raw={"email": "ann@example.com", "email_verified": True},
    )
    with TestClient(app) as c:
        org = c.post("/api/orgs", json={"name": "Food Co"})
        assert org.status_code == 201, org.text
        item = c.post("/api/cms/items", json={"type": "recipe", "slug": "pancakes"})
        assert item.status_code == 201, item.text  # a table under row-level security
        assert c.get("/api/cms/items").json()["items"][0]["slug"] == "pancakes"
    assert "row-level security is not enforced" not in caplog.text


def test_without_a_separate_owner_nothing_is_provisioned_and_production_warns(
    deployed, monkeypatch, caplog
):
    import tsp_api.main as main

    # the old single-user setup: the app connects as the owner, a superuser here
    monkeypatch.setenv("DB_USER", make_url(DB).username or "")
    monkeypatch.setenv("DB_PASSWORD", make_url(DB).password or "")
    for k in ("DB_MIGRATE_USER", "DB_MIGRATE_PASSWORD"):
        monkeypatch.delenv(k)
    settings = Settings.from_env()
    assert settings.migration_database_url is None
    main.migrate_on_start(settings)
    caplog.set_level(logging.WARNING, logger="tsp.server")
    with TestClient(main.build_app()):
        pass
    assert "row-level security is not enforced" in caplog.text
