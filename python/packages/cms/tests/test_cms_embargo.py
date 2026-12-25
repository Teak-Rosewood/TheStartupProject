"""Embargoes: a published story stays out of every reader surface until its time."""

from datetime import timedelta, timezone

import httpx
import pytest
from cms_support import ORG, URL
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tsp.audit import Actor
from tsp.cms import CmsError, CmsService, Principal, build_public_router, build_router
from tsp.db import Database
from tsp.server import Settings, create_app, db_session

ANN, BO = Actor("ann", "editor"), Actor("bo", "reviewer")
BODY = [{"type": "paragraph", "text": "Words."}]


@pytest.fixture
def svc(session, clock):
    return CmsService(session, clock=clock)


async def published(svc, clock, slug):
    clock.at += timedelta(hours=1)
    item = await svc.create(ORG, "article", slug, "ann")
    await svc.save_version(ORG, item.id, "en", title=slug.title(), body=BODY, created_by="ann")
    await svc.submit(ORG, item.id, ANN)
    await svc.approve(ORG, item.id, BO)
    await svc.publish(ORG, item.id, BO)
    return item


def client(db, **kw):
    app = create_app(Settings())
    app.state.db = db
    app.include_router(build_public_router(db_session, ORG, base_url="https://f.example", **kw))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_an_embargoed_story_is_hidden_until_its_time(db, svc, clock, session):
    open_ = await published(svc, clock, "open")
    held = await published(svc, clock, "held")
    until = clock.at + timedelta(hours=5)
    await svc.set_embargo(
        ORG, held.id, until.astimezone(timezone(timedelta(hours=5, minutes=30))), BO
    )
    await session.commit()
    assert svc.embargoed(await svc.get(ORG, held.id)) and not svc.embargoed(open_)
    async with client(db, service_factory=lambda s: CmsService(s, clock=clock)) as c:
        assert [s["slug"] for s in (await c.get("/public/cms/stories")).json()["stories"]] == [
            "open"
        ]
        assert (await c.get("/public/cms/stories/held")).status_code == 404
        assert (await c.get("/public/cms/stories/held/related")).status_code == 404
        assert "Held" not in (await c.get("/public/cms/stories.rss")).text
        assert (await c.get("/public/cms/stories/open")).status_code == 200
    clock.at = until  # the embargo ends by itself
    async with client(db, service_factory=lambda s: CmsService(s, clock=clock)) as c:
        slugs = [s["slug"] for s in (await c.get("/public/cms/stories")).json()["stories"]]
        assert slugs == ["held", "open"]
        assert (await c.get("/public/cms/stories/held")).status_code == 200
    # lifting it, and the audit trail
    await svc.set_embargo(ORG, held.id, clock.at + timedelta(days=1), BO)
    await svc.set_embargo(ORG, held.id, None, BO)
    assert not svc.embargoed(await svc.get(ORG, held.id))
    with pytest.raises(CmsError, match="timezone"):
        await svc.set_embargo(ORG, held.id, clock.at.replace(tzinfo=None), BO)


async def test_corrections_of_an_embargoed_story_are_not_public(svc, clock):
    item = await published(svc, clock, "held")
    await svc.add_note(ORG, item.id, "correction", "Fixed a date.", BO)
    assert [c["slug"] for c in await svc.corrections(ORG)] == ["held"]
    await svc.set_embargo(ORG, item.id, clock.at + timedelta(days=1), BO)
    assert await svc.corrections(ORG) == []


async def test_only_reviewers_set_an_embargo_over_the_api(db, svc, clock, session):
    item = await published(svc, clock, "held")
    await session.commit()
    app = FastAPI()
    who = {"p": Principal(ORG, "bo", frozenset({"reviewer"}))}

    async def sess():
        d = Database(URL)
        try:
            async with d.session() as s:
                yield s
        finally:
            await d.dispose()

    app.include_router(build_router(lambda: who["p"], sess), prefix="/api")
    c = TestClient(app)
    at = (clock.at + timedelta(days=1)).isoformat()
    got = c.put(f"/api/cms/items/{item.id}/embargo", json={"until": at})
    assert got.status_code == 200 and got.json()["embargo_until"].startswith(at[:16])
    assert (
        c.put(
            f"/api/cms/items/{item.id}/embargo", json={"until": "2026-03-02T09:00:00"}
        ).status_code
        == 409
    )
    assert c.put(f"/api/cms/items/{item.id}/embargo", json={}).json()["embargo_until"] is None
    who["p"] = Principal(ORG, "ann", frozenset({"editor"}))
    assert c.put(f"/api/cms/items/{item.id}/embargo", json={"until": at}).status_code == 403
