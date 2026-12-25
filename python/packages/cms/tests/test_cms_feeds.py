"""Story feeds: RSS, Atom and JSON Feed per topic and language, with conditional GET."""

import json
from email.utils import format_datetime
from xml.etree import ElementTree

import pytest
from cms_support import ORG
from test_cms_public_stories import ANN, client, publish
from tsp.cms import CmsService

ATOM = "{http://www.w3.org/2005/Atom}"


@pytest.fixture
def svc(session, clock):
    return CmsService(session, clock=clock)


async def seed(svc, clock, session):
    pan = await publish(svc, clock, "pancakes", hindi=True)  # English with a Hindi variant
    await svc.set_topics(ORG, pan.id, ["Food"], ANN)
    knv = await publish(svc, clock, "knives")
    await svc.set_topics(ORG, knv.id, ["Tools"], ANN)
    await session.commit()


async def test_three_formats_of_the_same_feed_with_their_own_types(db, svc, clock, session):
    await seed(svc, clock, session)
    async with client(db) as c:
        rss = await c.get("/public/cms/stories.rss")
        atom = await c.get("/public/cms/stories.atom")
        js = await c.get("/public/cms/stories.json")
    assert rss.headers["content-type"].startswith("application/rss+xml")
    assert atom.headers["content-type"].startswith("application/atom+xml")
    assert js.headers["content-type"].startswith("application/feed+json")
    titles = [
        i.findtext("title") for i in ElementTree.fromstring(rss.content).findall("channel/item")
    ]
    assert titles == ["Knives", "Pancakes"]
    root = ElementTree.fromstring(atom.content)
    assert [e.findtext(f"{ATOM}title") for e in root.findall(f"{ATOM}entry")] == titles
    assert root.find(f"{ATOM}link[@rel='self']").get("href").endswith("/public/cms/stories.atom")
    e = root.find(f"{ATOM}entry")
    assert (
        e.findtext(f"{ATOM}id").startswith("urn:uuid:")
        and e.find(f"{ATOM}category").get("term") == "tools"
    )
    feed = json.loads(js.content)
    assert feed["version"] == "https://jsonfeed.org/version/1.1"
    assert [i["title"] for i in feed["items"]] == titles
    assert feed["items"][0]["tags"] == ["tools"] and feed["items"][0]["url"].endswith("/knives")
    assert "Whisk" not in rss.text + atom.text + js.text  # never the body


async def test_topic_and_language_narrow_every_format(db, svc, clock, session):
    await seed(svc, clock, session)
    async with client(db) as c:
        food = json.loads(
            (await c.get("/public/cms/stories.json", params={"topic": "Food"})).content
        )
        assert [i["title"] for i in food["items"]] == ["Pancakes"]
        assert food["feed_url"].endswith("?topic=Food")
        hi = json.loads((await c.get("/public/cms/stories.json", params={"lang": "hi"})).content)
        assert [(i["title"], i["language"]) for i in hi["items"]] == [("पैनकेक", "hi")]
        assert hi["language"] == "hi"  # Knives has no Hindi variant, so it is not in the Hindi feed
        r = await c.get("/public/cms/stories.rss", params={"lang": "hi"})
        ch = ElementTree.fromstring(r.content).find("channel")
        assert ch.findtext("language") == "hi" and ch.findtext("item/title") == "पैनकेक"
        a = await c.get("/public/cms/stories.atom", params={"lang": "hi", "topic": "Food"})
        assert (
            ElementTree.fromstring(a.content).get("{http://www.w3.org/XML/1998/namespace}lang")
            == "hi"
        )
        none = json.loads((await c.get("/public/cms/stories.json", params={"lang": "fr"})).content)
        assert none["items"] == []
        few = json.loads((await c.get("/public/cms/stories.json", params={"limit": 1})).content)
        assert len(few["items"]) == 1
        assert (await c.get("/public/cms/stories.json", params={"limit": 0})).status_code == 422


@pytest.mark.parametrize("ext", ["rss", "atom", "json"])
async def test_a_reader_with_the_current_copy_gets_a_304(db, svc, clock, session, ext):
    await seed(svc, clock, session)
    async with client(db) as c:
        first = await c.get(f"/public/cms/stories.{ext}")
        etag, modified = first.headers["etag"], first.headers["last-modified"]
        assert first.headers["cache-control"] == "public, max-age=300"
        same = await c.get(f"/public/cms/stories.{ext}", headers={"If-None-Match": etag})
        assert same.status_code == 304 and same.content == b"" and same.headers["etag"] == etag
        weak = await c.get(
            f"/public/cms/stories.{ext}", headers={"If-None-Match": f'W/{etag}, "x"'}
        )
        assert weak.status_code == 304
        by_date = await c.get(f"/public/cms/stories.{ext}", headers={"If-Modified-Since": modified})
        assert by_date.status_code == 304
        stale = await c.get(f"/public/cms/stories.{ext}", headers={"If-None-Match": '"old"'})
        assert stale.status_code == 200 and stale.headers["etag"] == etag
        # a validator for the body wins over the date
        both = await c.get(
            f"/public/cms/stories.{ext}",
            headers={"If-None-Match": '"old"', "If-Modified-Since": modified},
        )
        assert both.status_code == 200
        junk = await c.get(f"/public/cms/stories.{ext}", headers={"If-Modified-Since": "yesterday"})
        assert junk.status_code == 200


async def test_a_change_changes_the_etag(db, svc, clock, session):
    await seed(svc, clock, session)
    async with client(db) as c:
        before = await c.get("/public/cms/stories.json")
    await publish(svc, clock, "waffles")
    await session.commit()
    async with client(db) as c:
        after = await c.get("/public/cms/stories.json")
        stale = await c.get(
            "/public/cms/stories.json", headers={"If-None-Match": before.headers["etag"]}
        )
    assert after.headers["etag"] != before.headers["etag"]
    assert stale.status_code == 200 and "Waffles" in stale.text


def test_last_modified_is_the_newest_change_and_a_date_check_uses_it():
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from starlette.requests import Request
    from tsp.cms.feeds import conditional, newest

    t1, t2 = datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 2, 1, tzinfo=UTC)
    stories = [
        (SimpleNamespace(published_at=t1), SimpleNamespace(created_at=t2)),
        (SimpleNamespace(published_at=None), SimpleNamespace(created_at=t1)),
    ]
    assert newest(stories) == t2 and newest([]) is None

    def req(**h):
        return Request(
            {"type": "http", "headers": [(k.encode(), v.encode()) for k, v in h.items()]}
        )

    assert (
        conditional(
            req(**{"if-modified-since": format_datetime(t2, usegmt=True)}), "x", "t/x", t2
        ).status_code
        == 304
    )
    assert (
        conditional(
            req(**{"if-modified-since": format_datetime(t1, usegmt=True)}), "x", "t/x", t2
        ).status_code
        == 200
    )


async def test_an_empty_feed_is_still_a_valid_feed(db):
    async with client(db) as c:
        for ext in ("rss", "atom", "json"):
            r = await c.get(f"/public/cms/stories.{ext}")
            assert r.status_code == 200 and "etag" in r.headers
        assert json.loads((await c.get("/public/cms/stories.json")).content)["items"] == []
        ElementTree.fromstring((await c.get("/public/cms/stories.atom")).content)
