"""Finding published stories: search, topics, the month archive and related stories."""

from datetime import UTC, datetime
from xml.etree import ElementTree

import pytest
from cms_support import ORG, OTHER
from sqlalchemy import text
from test_cms_public_stories import ANN, BO, client, publish
from tsp.cms import CmsError, CmsService, Principal, StoryAccess, build_router


@pytest.fixture
def svc(session, clock):
    return CmsService(session, clock=clock)


async def tagged(svc, clock, slug, *topics, org=ORG, body=None):
    item = await publish(svc, clock, slug, org=org)
    if body is not None:
        await svc.save_version(org, item.id, "en", title=slug.title(), body=body, created_by="ann")
        await svc.submit(org, item.id, ANN)
        await svc.approve(org, item.id, BO)
        item = await svc.publish(org, item.id, BO, kind="update", public_note="Rewritten.")
    if topics:
        await svc.set_topics(org, item.id, topics, ANN)
    return item


def slugs(response):
    assert response.status_code == 200, response.text
    return [s["slug"] for s in response.json()["stories"]]


async def test_search_wants_every_word_in_the_title_summary_or_body(db, svc, clock, session):
    await tagged(svc, clock, "pancakes")
    await tagged(
        svc, clock, "budget", body=[{"type": "list", "items": ["the CITY budget rose 5%"]}]
    )
    await tagged(svc, clock, "paren", body=[{"type": "image", "caption": "शहर का बजट"}])
    await tagged(
        svc, clock, "quoted", body=[{"type": "paragraph", "text": 'She said "wait" \\ then left'}]
    )
    await tagged(svc, clock, "theirs", org=OTHER)
    await session.commit()
    async with client(db) as c:

        async def found(q):
            return slugs(await c.get("/public/cms/stories", params={"q": q}))

        assert await found("pancakes") == ["pancakes"]  # the title
        assert await found("about budg") == []  # the new version dropped its summary
        assert await found("city BUDGET") == ["budget"]  # list items, any case, any order
        assert await found("city pancakes") == []
        assert await found("बजट") == ["paren"]  # a caption
        assert await found("5%") == ["budget"]
        assert await found("%") == ["budget"]  # not a wildcard
        assert await found("_") == []
        assert await found('"wait"') == ["quoted"]  # quotes and backslashes are as written
        assert await found("\\") == ["quoted"]
        assert await found(",") == []  # no punctuation of the stored form is searched
        assert await found("[") == []
        assert await found("paragraph") == []  # block types and keys are not text
        assert await found("   ") == ["quoted", "paren", "budget", "pancakes"]
        page = (await c.get("/public/cms/stories", params={"q": "milk", "limit": 1})).json()
        assert page["total"] == 1
        assert (await c.get("/public/cms/stories", params={"q": "a" * 201})).status_code == 422


async def test_with_an_access_check_search_sees_only_the_preview(db, svc, clock, session):
    await tagged(svc, clock, "pancakes")
    await session.commit()

    def access():
        async def check(story) -> StoryAccess:
            return StoryAccess(full=False, reason="wall")

        return check

    for preview_blocks, hits in ((2, ["pancakes"]), (1, []), (0, [])):
        async with client(db, access=access, preview_blocks=preview_blocks) as c:
            # "Whisk" is in the second block, "ten minutes" in the fourth.
            assert slugs(await c.get("/public/cms/stories", params={"q": "whisk"})) == hits
            assert slugs(await c.get("/public/cms/stories", params={"q": "ten minutes"})) == []
            assert slugs(await c.get("/public/cms/stories", params={"q": "About"})) == ["pancakes"]


async def test_topics_filter_the_list_and_are_counted(db, svc, clock, session):
    await tagged(svc, clock, "pancakes", "Breakfast", "  Eggs ")
    await tagged(svc, clock, "omelette", "eggs")
    await tagged(svc, clock, "knives", "tools")
    await tagged(svc, clock, "theirs", "eggs", org=OTHER)
    gone = await tagged(svc, clock, "gone", "tools")
    await svc.unpublish(ORG, gone.id, "wrong", BO)
    await session.commit()
    async with client(db) as c:
        assert slugs(await c.get("/public/cms/stories", params={"topic": "EGGS"})) == [
            "omelette",
            "pancakes",
        ]
        either = await c.get("/public/cms/stories", params=[("topic", "tools"), ("topic", "eggs")])
        assert slugs(either) == ["knives", "omelette", "pancakes"]
        r = await c.get("/public/cms/topics")
        assert r.headers["cache-control"] == "public, max-age=60"
        assert r.json()["topics"] == [
            {"topic": "eggs", "count": 2},
            {"topic": "breakfast", "count": 1},
            {"topic": "tools", "count": 1},
        ]
        story = (await c.get("/public/cms/stories/pancakes")).json()
        assert story["topics"] == ["breakfast", "eggs"]


async def test_months_are_those_of_the_publications_time_zone(db, svc, clock, session):
    clock.at = datetime(2026, 2, 10, tzinfo=UTC)
    await tagged(svc, clock, "february", "news")
    clock.at = datetime(2026, 3, 31, 18, 0, tzinfo=UTC)  # published 19:00 UTC, 00:30 in India
    await tagged(svc, clock, "midnight")
    await session.commit()
    async with client(db, timezone="Asia/Kolkata") as c:
        assert (await c.get("/public/cms/months")).json()["months"] == [
            {"month": "2026-04", "count": 1},
            {"month": "2026-02", "count": 1},
        ]
        assert (await c.get("/public/cms/months", params={"topic": "news"})).json()["months"] == [
            {"month": "2026-02", "count": 1}
        ]
        assert slugs(await c.get("/public/cms/stories", params={"month": "2026-04"})) == [
            "midnight"
        ]
        assert slugs(await c.get("/public/cms/stories", params={"month": "2026-03"})) == []
        for bad in ("2026-13", "2026-4", "9999-12", "0000-01", "april"):
            r = await c.get("/public/cms/stories", params={"month": bad})
            assert r.status_code == 422, bad
        assert slugs(await c.get("/public/cms/stories", params={"month": "2199-12"})) == []
    async with client(db) as c:  # UTC
        assert slugs(await c.get("/public/cms/stories", params={"month": "2026-03"})) == [
            "midnight"
        ]


async def test_related_stories_share_topics_most_first(db, svc, clock, session):
    await tagged(svc, clock, "pancakes", "breakfast", "eggs")
    await tagged(svc, clock, "waffles", "breakfast", "eggs")
    await tagged(svc, clock, "omelette", "eggs")
    await tagged(svc, clock, "porridge", "breakfast")
    await tagged(svc, clock, "knives", "tools")
    await tagged(svc, clock, "plain")
    await tagged(svc, clock, "theirs", "eggs", org=OTHER)
    await session.commit()
    async with client(db) as c:
        assert slugs(await c.get("/public/cms/stories/pancakes/related")) == [
            "waffles",
            "porridge",
            "omelette",
        ]
        one = await c.get("/public/cms/stories/pancakes/related", params={"limit": 1})
        assert slugs(one) == ["waffles"]
        assert slugs(await c.get("/public/cms/stories/plain/related")) == []
        assert (await c.get("/public/cms/stories/theirs/related")).status_code == 404
        assert (await c.get("/public/cms/stories/nope/related")).status_code == 404


async def test_the_stories_feed_is_well_formed_and_carries_no_story_text(db, svc, clock, session):
    await tagged(svc, clock, "pancakes", "eggs & milk")
    await tagged(svc, clock, "knives", "tools")
    odd = await tagged(svc, clock, "odd")
    await svc.save_version(
        ORG,
        odd.id,
        "en",
        title="Salt <b>\x0b & pepper",
        body=[{"type": "paragraph", "text": "x"}],
        created_by="ann",
    )
    await svc.submit(ORG, odd.id, ANN)
    await svc.approve(ORG, odd.id, BO)
    await svc.publish(ORG, odd.id, BO, kind="update", public_note="Retitled.")
    await tagged(svc, clock, "theirs", org=OTHER)
    await session.commit()
    async with client(db) as c:
        r = await c.get("/public/cms/stories.rss")
        assert r.status_code == 200 and r.headers["content-type"].startswith("application/rss+xml")
        assert r.headers["cache-control"] == "public, max-age=300"
        channel = ElementTree.fromstring(r.content).find("channel")
        assert channel is not None and channel.findtext("title") == "Latest stories"
        items = channel.findall("item")
        assert [i.findtext("title") for i in items] == ["Salt <b> & pepper", "Knives", "Pancakes"]
        assert items[1].findtext("link", "").endswith("/knives") and items[1].findtext("pubDate")
        assert [t.text for t in items[2].findall("category")] == ["eggs & milk"]
        assert "Whisk" not in r.text  # never the body, so a paywall holds
        tools = await c.get("/public/cms/stories.rss", params={"topic": "Tools"})
        only = ElementTree.fromstring(tools.content).findall("channel/item")
        assert [i.findtext("title") for i in only] == ["Knives"]


async def test_editors_replace_topics_and_it_is_audited(db, svc, clock, session):
    item = await tagged(svc, clock, "pancakes")
    await session.commit()
    who = {"p": Principal(ORG, "ann", frozenset({"editor"}))}

    async def sess():
        async with db.session() as s:
            yield s

    async with client(db) as c:
        app = c._transport.app
        app.include_router(build_router(lambda: who["p"], sess), prefix="/api")
        url = f"/api/cms/items/{item.id}/topics"
        r = await c.put(url, json={"topics": ["City  Hall", "city hall", " ", "Money"]})
        assert r.status_code == 200 and r.json()["topics"] == ["city hall", "money"]
        assert r.json()["state"] == "published"  # no review needed
        too_many = await c.put(url, json={"topics": [f"t{n}" for n in range(11)]})
        assert too_many.status_code == 409
        assert (await c.put(url, json={"topics": ["x" * 41]})).status_code == 409
        who["p"] = Principal(ORG, "bo", frozenset({"reviewer"}))
        assert (await c.put(url, json={"topics": []})).status_code == 403
        who["p"] = Principal(OTHER, "ann", frozenset({"editor"}))
        assert (await c.put(url, json={"topics": []})).status_code == 404
    rows = await session.execute(text("SELECT count(*) FROM audit_log WHERE action LIKE '%topics'"))
    assert rows.scalar_one() == 1
    with pytest.raises(CmsError):
        await svc.set_topics(ORG, item.id, ["x" * 41], ANN)
