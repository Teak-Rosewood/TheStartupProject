"""Series: ordered groups of stories, for the editor and for readers. Runs as an ordinary role."""

from datetime import timedelta

import httpx
import pytest
from cms_support import ORG, OTHER
from sqlalchemy import select
from tsp.audit import Actor, AuditLog
from tsp.cms import CmsError, CmsService, build_public_router
from tsp.server import Settings, create_app, db_session

ANN, BO = Actor("ann", "editor"), Actor("bo", "reviewer")
BODY = [{"type": "paragraph", "text": "Words."}]


@pytest.fixture
def svc(session, clock):
    return CmsService(session, clock=clock)


async def story(svc, clock, slug, *, publish=True, org=ORG):
    clock.at += timedelta(hours=1)
    item = await svc.create(org, "article", slug, "ann")
    await svc.save_version(org, item.id, "en", title=slug.title(), body=BODY, created_by="ann")
    if publish:
        await svc.submit(org, item.id, ANN)
        await svc.approve(org, item.id, BO)
        await svc.publish(org, item.id, BO)
    return item


def client(db):
    app = create_app(Settings())
    app.state.db = db
    app.include_router(build_public_router(db_session, ORG, base_url="https://f.example"))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_a_series_keeps_its_order_and_readers_see_published_parts_only(
    db, svc, clock, session
):
    a = await story(svc, clock, "part-a")
    b = await story(svc, clock, "part-b")
    c = await story(svc, clock, "part-c")
    draft = await story(svc, clock, "part-d", publish=False)
    series = await svc.create_series(ORG, "explainer", "The explainer", ANN, "In parts")
    await svc.set_series_items(ORG, series.id, [c.id, draft.id, a.id, b.id], ANN)
    assert [i.slug for i in await svc.series_items(ORG, series.id)] == [
        "part-c", "part-d", "part-a", "part-b",
    ]  # fmt: skip
    assert [(s.slug, n) for s, n in await svc.list_series(ORG)] == [("explainer", 4)]
    assert (await svc.series_of(a))[1] == 3  # its place counts the draft before it
    await svc.set_series_items(ORG, series.id, [a.id, b.id, c.id, draft.id], ANN)  # reorder
    await session.commit()
    async with client(db) as http:
        got = await http.get("/public/cms/series/explainer")
        assert got.status_code == 200 and got.headers["cache-control"] == "public, max-age=60"
        body = got.json()
        assert (body["title"], body["description"]) == ("The explainer", "In parts")
        assert [s["slug"] for s in body["stories"]] == ["part-a", "part-b", "part-c"]
        assert (await http.get("/public/cms/series/nope")).status_code == 404


async def test_rules_for_slugs_membership_and_organizations(svc, clock):
    a = await story(svc, clock, "a")
    other = await story(svc, clock, "theirs", org=OTHER)
    one = await svc.create_series(ORG, "one", "One", ANN)
    two = await svc.create_series(ORG, "two", "Two", ANN)
    with pytest.raises(CmsError, match="already used"):
        await svc.create_series(ORG, "one", "Again", ANN)
    with pytest.raises(CmsError, match="slug"):
        await svc.create_series(ORG, "bad slug!", "Bad", ANN)
    await svc.create_series(OTHER, "one", "Their one", ANN)  # slugs are per organization
    await svc.set_series_items(ORG, one.id, [a.id], ANN)
    with pytest.raises(CmsError, match="already in another series: a"):
        await svc.set_series_items(ORG, two.id, [a.id], ANN)
    with pytest.raises(CmsError, match="once"):
        await svc.set_series_items(ORG, one.id, [a.id, a.id], ANN)
    with pytest.raises(LookupError):
        await svc.set_series_items(ORG, one.id, [other.id], ANN)  # another organization's story
    with pytest.raises(LookupError):
        await svc.set_series_items(OTHER, one.id, [], ANN)  # another organization's series
    await svc.set_series_items(ORG, one.id, [], ANN)  # emptied: free to join another
    await svc.set_series_items(ORG, two.id, [a.id], ANN)
    assert (await svc.series_of(a))[0].slug == "two"
    log = (await svc.s.execute(select(AuditLog.action))).scalars().all()
    assert log.count("cms.series.create") == 3 and log.count("cms.series.items") == 3
