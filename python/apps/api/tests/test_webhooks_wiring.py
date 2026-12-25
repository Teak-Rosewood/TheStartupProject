"""Webhooks as the sample API mounts them: admins register endpoints, the guard refuses private
addresses, and a delivery runs as the app's own database role under row-level security."""

import asyncio
import os
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from api_support import ALL_TABLES, app_db
from fastapi.testclient import TestClient
from sqlalchemy import text
from tsp.auth import Claims
from tsp.db import Database, upgrade
from tsp.notify import WebhookDelivery, verify_signature
from tsp.server import current_user

DB = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
APP_DB = app_db(DB)
MIGRATIONS = Path(__file__).parents[1] / "migrations"
MODULES = ["tsp.audit", "tsp.compliance", "tsp.accounts", "tsp.payments", "tsp.jobs", "tsp.notify"]


async def _drop():
    d = Database(DB)
    async with d.session() as s:
        await s.execute(text("ALTER TABLE IF EXISTS audit_log DISABLE TRIGGER USER"))
        await s.execute(text(f"DROP TABLE IF EXISTS {ALL_TABLES} CASCADE"))
        await s.execute(text("DROP FUNCTION IF EXISTS tsp_audit_log_immutable() CASCADE"))
    await d.dispose()


@dataclass
class Target:
    url: str
    scheme: str
    host: str
    port: int
    ip: str


@pytest.fixture
def app(monkeypatch):
    try:
        asyncio.run(_drop())
    except Exception:
        pytest.skip("local services not running (docker compose up -d)")
    asyncio.run(asyncio.to_thread(upgrade, DB, MIGRATIONS, modules=MODULES, app_url=APP_DB))
    import tsp_api.main as main
    import tsp_api.notifications as notifications

    real = notifications.webhook_guard

    async def guard(url):
        if httpx.URL(url).host == "hooks.example.com":  # no DNS in tests
            return Target(url, "https", "hooks.example.com", 443, "93.184.216.34")
        return await real(url)

    monkeypatch.setattr(notifications, "webhook_guard", guard)
    monkeypatch.setenv("DATABASE_URL", APP_DB)
    monkeypatch.setattr(main, "build_llm", lambda: None)
    a = main.build_app()
    a.dependency_overrides[current_user] = lambda: Claims(
        sub="ann", token_use="id", email="a@example.com", raw={}
    )
    yield a
    asyncio.run(_drop())


def test_admins_register_endpoints_and_deliveries_are_signed(app):
    with TestClient(app) as c:
        org = c.post("/api/orgs", json={"name": "Food Co"}).json()["id"]
        events = c.get(f"/api/orgs/{org}/webhooks/events").json()["events"]
        assert {"invoice.paid", "document.indexed", "credits.low"} <= set(events), events
        private = c.post(f"/api/orgs/{org}/webhooks", json={"url": "https://127.0.0.1/hook",
                                                            "events": ["*"]})  # fmt: skip
        assert private.status_code == 400 and "non-public" in private.json()["error"]["message"]
        made = c.post(f"/api/orgs/{org}/webhooks",
                      json={"url": "https://hooks.example.com/in", "events": ["*"]})  # fmt: skip
        assert made.status_code == 201, made.text
        endpoint, secret = made.json()["id"], made.json()["secret"]
        delivery = c.post(f"/api/orgs/{org}/webhooks/{endpoint}/test").json()["delivery_id"]
        assert c.get(f"/api/orgs/{org}/webhook-deliveries").json()[0]["status"] == "pending"
        assert c.get("/api/orgs/someone-else/webhooks").status_code in (403, 404)

        seen: list[httpx.Request] = []

        def receiver(request):
            seen.append(request)
            return httpx.Response(204)

        hooks = app.state.webhooks
        hooks.client = httpx.AsyncClient(transport=httpx.MockTransport(receiver))

        async def run():
            d = Database(APP_DB)  # the app's own role: row-level security binds
            try:
                async with d.session() as s:
                    assert await hooks.deliver(s, delivery) == "delivered"
                async with d.session() as s:
                    await s.execute(text("SELECT set_config('app.org_id', 'someone-else', true)"))
                    assert await s.get(WebhookDelivery, delivery) is None
            finally:
                await d.dispose()

        asyncio.run(run())
        [req] = seen
        assert req.headers["host"] == "hooks.example.com"
        assert verify_signature(secret, req.headers["webhook-signature"], req.content)
        assert c.get(f"/api/orgs/{org}/webhook-deliveries").json()[0]["status"] == "delivered"


def test_an_account_awaiting_deletion_cannot_use_organization_routes(app):
    with TestClient(app) as c:
        org = c.post("/api/orgs", json={"name": "Food Co"}).json()["id"]
        hooks = f"/api/orgs/{org}/webhooks"
        assert c.get(hooks).status_code == 200
        assert c.get("/api/me/notifications").status_code == 200
        assert c.post("/api/me/delete").status_code == 202
        for path in (hooks, "/api/me/notifications", f"/api/orgs/{org}/files"):
            r = c.get(path)
            assert r.status_code == 403, path
            assert r.json()["error"]["type"] == "account_pending_deletion", path
        # the way back stays open
        assert c.post("/api/me/delete/cancel").json() == {"cancelled": True}
        assert c.get("/api/me/notifications").status_code == 200
