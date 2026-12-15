"""Published stories as the sample API mounts them: open to anyone without a paywall, and metered by
the paywall when it is on, so a walled reader gets only the opening of the story."""

import asyncio
import os
from pathlib import Path

import pytest
from api_support import ALL_TABLES, app_db
from fastapi.testclient import TestClient
from sqlalchemy import text
from tsp.audit import Actor
from tsp.cms import CmsService
from tsp.db import Database, upgrade

DB = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
APP_DB = app_db(DB)
MIGRATIONS = Path(__file__).parents[1] / "migrations"
MODULES = [
    "tsp.audit", "tsp.compliance", "tsp.accounts", "tsp.payments", "tsp.jobs", "tsp.notify",
    "tsp.growth", "tsp.flags", "tsp.storage", "tsp.metering", "tsp.cms", "tsp.paywall",
]  # fmt: skip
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


def make(monkeypatch, secret):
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
    return main.build_app()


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


async def _count(sql: str) -> int:
    d = Database(DB)
    async with d.session() as s:
        n = (await s.execute(text(sql))).scalar_one()
    await d.dispose()
    return int(n)
