"""The optional trend and graph routes as the sample API wires them: off by default, and for members only."""

import asyncio
import os
from pathlib import Path

import pytest
from api_support import ALL_TABLES, app_db
from fastapi.testclient import TestClient
from sqlalchemy import text
from tsp.auth import Claims
from tsp.db import Database, upgrade
from tsp.server import current_user

DB = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
APP_DB = app_db(DB)
MIGRATIONS = Path(__file__).parents[1] / "migrations"
MODULES = [
    "tsp.audit",
    "tsp.compliance",
    "tsp.accounts",
    "tsp.payments",
    "tsp.jobs",
    "tsp.notify",
    "tsp.growth",
    "tsp.flags",
    "tsp.storage",
    "tsp.metering",
    "tsp.sources",
    "tsp.trends",
    "tsp.graph",
]
ANN = "aaaaaaaa-0000-0000-0000-00000000000a"
OTHER = "00000000000000000000000000000000"


async def _drop():
    d = Database(DB)
    async with d.session() as s:
        await s.execute(text("ALTER TABLE IF EXISTS audit_log DISABLE TRIGGER USER"))
        await s.execute(text(f"DROP TABLE IF EXISTS {ALL_TABLES} CASCADE"))
        await s.execute(text("DROP FUNCTION IF EXISTS tsp_audit_log_immutable() CASCADE"))
    await d.dispose()


def make_client(monkeypatch, routes: bool):
    try:
        asyncio.run(_drop())
    except Exception:
        pytest.skip("local services not running (docker compose up -d)")
    asyncio.run(asyncio.to_thread(upgrade, DB, MIGRATIONS, modules=MODULES, app_url=APP_DB))
    import tsp_api.main as main

    monkeypatch.setenv("DATABASE_URL", APP_DB)
    monkeypatch.setenv("TSP_JOBS_INLINE", "1")
    if routes:
        monkeypatch.setenv("CONTENT_ROUTES", "1")
    app = main.build_app()
    app.dependency_overrides[current_user] = lambda: Claims(
        sub=ANN,
        token_use="id",
        email="ann@example.com",
        raw={"email": "ann@example.com", "email_verified": True},
    )
    return app


@pytest.fixture
def client(monkeypatch):
    with TestClient(make_client(monkeypatch, True)) as c:
        yield c
    asyncio.run(_drop())


def test_members_read_trends_and_graph_and_others_are_refused(client):
    org = client.post("/api/orgs", json={"name": "Acme"}).json()["id"]
    assert client.get(f"/api/orgs/{org}/trends/candidates").json() == []
    assert client.get("/api/graph/entities", params={"org_id": org, "q": "x"}).json() == []
    assert client.get(f"/api/orgs/{OTHER}/trends/candidates").status_code == 404
    assert client.get("/api/graph/entities", params={"org_id": OTHER, "q": "x"}).status_code == 404
    assert client.post(f"/api/orgs/{org}/trends/candidates/nope/pick").status_code == 404


def test_the_routes_are_not_there_unless_switched_on(monkeypatch):
    with TestClient(make_client(monkeypatch, False)) as c:
        org = c.post("/api/orgs", json={"name": "Acme"}).json()["id"]
        assert c.get(f"/api/orgs/{org}/trends/candidates").status_code == 404
        assert c.get("/api/graph/entities", params={"org_id": org, "q": "x"}).status_code == 404
    asyncio.run(_drop())
