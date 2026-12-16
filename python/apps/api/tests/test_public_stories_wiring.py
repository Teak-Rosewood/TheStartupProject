"""Published stories as the sample API mounts them: open to anyone without a paywall, and metered by
the paywall when it is on, so a walled reader gets only the opening of the story. Subscribers get
every story whole, and a signed-in reader sent the whole story has a read receipt to ping."""

import asyncio
import os
from pathlib import Path

import pytest
from api_support import ALL_TABLES, app_db
from fastapi.testclient import TestClient
from sqlalchemy import text
from tsp.audit import Actor
from tsp.auth import Claims
from tsp.cms import CmsService
from tsp.db import Database, upgrade
from tsp.server import current_user

DB = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
APP_DB = app_db(DB)
MIGRATIONS = Path(__file__).parents[1] / "migrations"
MODULES = [
    "tsp.audit", "tsp.compliance", "tsp.accounts", "tsp.payments", "tsp.jobs", "tsp.notify",
    "tsp.growth", "tsp.flags", "tsp.storage", "tsp.metering", "tsp.cms", "tsp.paywall",
    "tsp.pipeline", "tsp.engage",
]  # fmt: skip
ANN = "aaaaaaaa-0000-0000-0000-00000000000a"
RAZORPAY = {"RAZORPAY_KEY_ID": "rzp", "RAZORPAY_KEY_SECRET": "s", "RAZORPAY_WEBHOOK_SECRET": "w"}
BODY = [
    {"type": "paragraph", "text": "Whisk the eggs."},
    {"type": "paragraph", "text": "Add the milk."},
    {"type": "paragraph", "text": "Rest the batter for ten minutes."},
]


async def _drop():
    d = Database(DB)
    async with d.session() as s:
        await s.execute(text("ALTER TABLE IF EXISTS audit_log DISABLE TRIGGER USER"))
        for fk in ("fk_cms_items_current", "fk_cms_items_published"):
            await s.execute(text(f"ALTER TABLE IF EXISTS cms_items DROP CONSTRAINT IF EXISTS {fk}"))
        await s.execute(text(f"DROP TABLE IF EXISTS {ALL_TABLES} CASCADE"))
        await s.execute(text("DROP FUNCTION IF EXISTS tsp_audit_log_immutable() CASCADE"))
    await d.dispose()


async def _seed(policy: bool):
    d = Database(APP_DB)  # the content goes in as the app does, under row-level security
    async with d.session() as s:
        svc = CmsService(s)
        for slug in ("pancakes", "waffles"):
            item = await svc.create("pub", "article", slug, "ann")
            await svc.save_version(
                "pub", item.id, "en", title=slug.title(), body=BODY, created_by="ann"
            )
            await svc.submit("pub", item.id, Actor("ann", "editor"))
            await svc.approve("pub", item.id, Actor("bo", "reviewer"))
            await svc.publish("pub", item.id, Actor("bo", "reviewer"))
    await d.dispose()
    if policy:
        d = Database(DB)
        async with d.session() as s:
            await s.execute(
                text(
                    "insert into pw_policies (id, org_id, name, free_items, window_days)"
                    " values ('p', 'pub', 'w', 1, 7)"
                )
            )
        await d.dispose()


async def _subscribe(sub: str, plan: str) -> None:
    """``sub`` owns an organization with an active subscription to ``plan``."""
    d = Database(DB)
    async with d.session() as s:
        for code in ("reader_monthly", "pro_monthly"):
            await s.execute(
                text(
                    "insert into plans (code, name, kind, amount, interval)"
                    " values (:c, :c, 'subscription', 100, 'month') on conflict do nothing"
                ),
                {"c": code},
            )
        await s.execute(
            text("insert into users (sub, email) values (:u, 'ann@example.com')"), {"u": sub}
        )
        await s.execute(text("insert into orgs (id, name, slug) values ('home', 'Ann', 'ann')"))
        await s.execute(
            text("insert into memberships (org_id, user_sub, role) values ('home', :u, 'owner')"),
            {"u": sub},
        )
        await s.execute(
            text(
                "insert into subscriptions (id, org_id, plan_code, provider,"
                " provider_subscription_id, status, current_period_end)"
                " values ('s1', 'home', :p, 'razorpay', 's1', 'active', now() + interval '20 days')"
            ),
            {"p": plan},
        )
    await d.dispose()


def make(monkeypatch, secret, *, reader=None, plan=None, subscriber_plans=None):
    try:
        asyncio.run(_drop())
    except Exception:
        pytest.skip("local services not running (docker compose up -d)")
    asyncio.run(asyncio.to_thread(upgrade, DB, MIGRATIONS, modules=MODULES, app_url=APP_DB))
    import tsp_api.main as main

    monkeypatch.setenv("DATABASE_URL", APP_DB)
    monkeypatch.setenv("CMS_PUBLIC_ORG", "pub")
    monkeypatch.setattr(main, "build_llm", lambda: None)
    if secret:
        monkeypatch.setenv("PAYWALL_SECRET", secret)
    else:
        monkeypatch.delenv("PAYWALL_SECRET", raising=False)
    asyncio.run(_seed(policy=bool(secret)))
    for k, v in RAZORPAY.items():
        if plan:
            monkeypatch.setenv(k, v)
        else:
            monkeypatch.delenv(k, raising=False)
    if subscriber_plans:
        monkeypatch.setenv("SUBSCRIBER_PLANS", subscriber_plans)
    else:
        monkeypatch.delenv("SUBSCRIBER_PLANS", raising=False)
    if plan:
        asyncio.run(_subscribe(ANN, plan))
    app = main.build_app()
    if reader:
        from tsp_api.growth import optional_sub

        app.dependency_overrides[optional_sub] = lambda: reader
        app.dependency_overrides[current_user] = lambda: Claims(
            sub=reader,
            token_use="id",
            email="ann@example.com",
            raw={"email": "ann@example.com", "email_verified": True},
        )
    return app


def test_stories_are_public_and_cacheable_without_a_paywall(monkeypatch):
    with TestClient(make(monkeypatch, None)) as c:
        page = c.get("/api/public/cms/stories")
        assert page.status_code == 200 and page.json()["total"] == 2
        story = c.get("/api/public/cms/stories/pancakes")
        assert story.json()["body"] == BODY and story.json()["access"] is None
        assert story.headers["cache-control"] == "public, max-age=60"
    asyncio.run(_drop())


def test_the_paywall_meters_stories_and_walls_after_the_free_ones(monkeypatch):
    with TestClient(make(monkeypatch, "x" * 32)) as c:
        first = c.get("/api/public/cms/stories/pancakes")
        assert first.headers["cache-control"] == "private, no-store"
        assert first.json()["body"] == BODY and first.json()["access"]["full"] is True
        assert first.json()["access"]["receipt"] is False  # nobody signed in, so no receipt
        assert "pw_m" in c.cookies  # the meter follows the reader
        again = c.get("/api/public/cms/stories/pancakes")  # a story already read stays open
        assert again.json()["preview"] is False
        walled = c.get("/api/public/cms/stories/waffles").json()
        assert walled["preview"] is True and walled["body"] == BODY[:2]
        assert walled["access"]["full"] is False and walled["access"]["reason"] == "wall"
        assert c.get("/api/public/cms/stories").json()["total"] == 2  # the list stays open
    reads = asyncio.run(_count("select count(*) from pw_reads"))
    assert reads >= 1
    asyncio.run(_drop())


def _ping(c, story):
    return c.post(
        f"/api/engage/receipts/{story['id']}/ping",
        json={"org_id": "pub", "dwell": 5, "scroll": 0.5},
    )


def test_subscribers_read_every_story_whole_and_their_reads_count(monkeypatch):
    with TestClient(make(monkeypatch, "x" * 32, reader=ANN, plan="pro_monthly")) as c:
        for slug in ("pancakes", "waffles"):
            story = c.get(f"/api/public/cms/stories/{slug}").json()
            assert story["body"] == BODY and story["preview"] is False
            assert story["access"]["reason"] == "entitled" and story["access"]["remaining"] == -1
            assert story["access"]["receipt"] is True
            assert _ping(c, story).status_code == 200  # the read receipt was started on serve
    assert asyncio.run(_count("select count(*) from pw_reads")) == 0  # subscribers are not metered
    assert asyncio.run(_count("select count(*) from en_receipts")) == 2
    asyncio.run(_drop())


def test_a_signed_in_reader_without_a_subscription_is_metered(monkeypatch):
    with TestClient(make(monkeypatch, "x" * 32, reader=ANN)) as c:
        first = c.get("/api/public/cms/stories/pancakes").json()
        assert first["access"]["reason"] == "free_quota" and first["access"]["receipt"] is True
        assert _ping(c, first).status_code == 200
        walled = c.get("/api/public/cms/stories/waffles").json()
        assert walled["preview"] is True and walled["access"]["receipt"] is False
        assert _ping(c, walled).status_code == 404  # a preview never starts a receipt
    asyncio.run(_drop())


def test_only_the_listed_plans_open_the_paywall(monkeypatch):
    app = make(
        monkeypatch, "x" * 32, reader=ANN, plan="pro_monthly", subscriber_plans="reader_monthly"
    )
    with TestClient(app) as c:
        assert c.get("/api/public/cms/stories/pancakes").json()["access"]["reason"] == "free_quota"
        walled = c.get("/api/public/cms/stories/waffles").json()
        assert walled["access"]["reason"] == "wall" and walled["preview"] is True
    asyncio.run(_drop())


async def _count(sql: str) -> int:
    d = Database(DB)
    async with d.session() as s:
        n = (await s.execute(text(sql))).scalar_one()
    await d.dispose()
    return int(n)
