"""Published stories for readers: the public list and story routes, with and without an access
check (a paywall). Runs as an ordinary role, so row-level security applies."""

from datetime import timedelta

import httpx
import pytest
from cms_support import ORG, OTHER
from tsp.audit import Actor
from tsp.cms import (
    CmsService,
    ServedStory,
    StoryAccess,
    build_public_router,
    reading_seconds,
)
from tsp.server import Settings, create_app, db_session

ANN, BO = Actor("ann", "editor"), Actor("bo", "reviewer")
BODY = [
    {"type": "heading", "level": 2, "text": "Batter"},
    {"type": "paragraph", "text": "Whisk the eggs with the milk."},
    {"type": "list", "items": ["two eggs", "a cup of milk"]},
    {"type": "paragraph", "text": "Rest the batter for ten minutes."},
]


@pytest.fixture
def svc(session, clock):
    return CmsService(session, clock=clock)


async def publish(svc, clock, slug, *, org=ORG, type="recipe", hindi=False):
    clock.at += timedelta(hours=1)
    item = await svc.create(org, type, slug, "ann")
    await svc.save_version(
        org,
        item.id,
        "en",
        title=slug.title(),
        body=BODY,
        summary=f"About {slug}",
        created_by="ann-staff-id",
    )
    if hindi:
        await svc.save_version(org, item.id, "hi", title="पैनकेक", body=BODY, created_by="ann")
        await svc.mark_variant_ready(org, item.id, "en")
        await svc.mark_variant_ready(org, item.id, "hi")
    await svc.submit(org, item.id, ANN)
    await svc.approve(org, item.id, BO)
    return await svc.publish(org, item.id, BO)


async def stories(svc, clock, session):
    """Two published recipes and a guide, a draft, a scheduled one, an unpublished one and one of
    another organization."""
    await publish(svc, clock, "pancakes", hindi=True)
    await publish(svc, clock, "waffles")
    await publish(svc, clock, "knives", type="guide")
    await publish(svc, clock, "theirs", org=OTHER)
    await svc.create(ORG, "recipe", "draft-only", "ann")
    gone = await publish(svc, clock, "gone")
    await svc.unpublish(ORG, gone.id, "wrong recipe", BO)
    later = await svc.create(ORG, "recipe", "later", "ann")
    await svc.save_version(ORG, later.id, "en", title="Later", body=BODY, created_by="ann")
    await svc.submit(ORG, later.id, ANN)
    await svc.approve(ORG, later.id, BO)
    await svc.schedule(ORG, later.id, clock.at + timedelta(days=1), BO)
    await session.commit()


def client(db, **kw):
    app = create_app(Settings())
    app.state.db = db
    app.include_router(build_public_router(db_session, ORG, base_url="https://f.example", **kw))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def test_reading_time_counts_the_words_of_every_block():
    assert reading_seconds([]) == 30  # never under half a minute
    long = [{"type": "paragraph", "text": "word " * 400}, {"type": "list", "items": ["a b"] * 50}]
    assert reading_seconds(long) == 150  # 500 words at 200 a minute
    assert reading_seconds([{"type": "image", "src": "/x.png", "caption": "one two"}]) == 30


async def test_the_list_has_published_stories_only_newest_first(db, svc, clock, session):
    await stories(svc, clock, session)
    async with client(db) as c:
        r = await c.get("/public/cms/stories")
        assert r.status_code == 200 and r.headers["cache-control"] == "public, max-age=60"
        page = r.json()
        assert [s["slug"] for s in page["stories"]] == ["knives", "waffles", "pancakes"]
        assert page["total"] == 3
        first = page["stories"][0]
        assert first["title"] == "Knives" and first["summary"] == "About knives"
        assert first["lang"] == "en" and first["reading_seconds"] == 30 and first["published_at"]
        recipes = (await c.get("/public/cms/stories", params={"type": "recipe"})).json()
        assert [s["slug"] for s in recipes["stories"]] == ["waffles", "pancakes"]
        both = await c.get("/public/cms/stories", params=[("type", "recipe"), ("type", "guide")])
        assert both.json()["total"] == 3
        paged = (await c.get("/public/cms/stories", params={"limit": 1, "offset": 1})).json()
        assert [s["slug"] for s in paged["stories"]] == ["waffles"] and paged["total"] == 3
        assert (await c.get("/public/cms/stories", params={"limit": 51})).status_code == 422


async def test_a_story_is_its_published_version_and_nothing_internal(db, svc, clock, session):
    await stories(svc, clock, session)
    async with client(db) as c:
        r = await c.get("/public/cms/stories/pancakes")
        assert r.status_code == 200 and r.headers["cache-control"] == "public, max-age=60"
        story = r.json()
        assert story["title"] == "Pancakes" and story["body"] == BODY
        assert story["langs"] == ["en", "hi"] and story["lang"] == "en"
        assert story["preview"] is False and story["access"] is None
        assert story["author_kind"] == "human" and story["disclosures"] == []
        assert "ann-staff-id" not in r.text and "created_by" not in story
        hindi = (await c.get("/public/cms/stories/pancakes", params={"lang": "hi"})).json()
        assert hindi["title"] == "पैनकेक" and hindi["lang"] == "hi"
        assert hindi["version_id"] != story["version_id"]
        # a language it is not published in falls back to the primary one
        french = (await c.get("/public/cms/stories/pancakes", params={"lang": "fr"})).json()
        assert french["lang"] == "en" and french["version_id"] == story["version_id"]
        for slug in ("draft-only", "later", "gone", "theirs", "nope"):
            assert (await c.get(f"/public/cms/stories/{slug}")).status_code == 404, slug


async def test_the_routes_write_nothing(db, svc, clock, session):
    await stories(svc, clock, session)
    async with client(db) as c:
        for path in ("/public/cms/stories", "/public/cms/stories/pancakes"):
            for method in ("POST", "PUT", "PATCH", "DELETE"):
                assert (await c.request(method, path)).status_code == 405


async def test_an_access_check_decides_between_the_story_and_a_preview(db, svc, clock, session):
    await stories(svc, clock, session)
    seen: list[ServedStory] = []
    decision = {"full": False}

    def access():
        async def check(story: ServedStory) -> StoryAccess:
            seen.append(story)
            if decision["full"]:
                return StoryAccess(full=True, reason="free_quota", remaining=2)
            return StoryAccess(full=False, reason="wall", remaining=0, wall="hard")

        return check

    async with client(db, access=access, preview_blocks=1) as c:
        walled = await c.get("/public/cms/stories/pancakes")
        assert walled.headers["cache-control"] == "private, no-store"
        body = walled.json()
        assert body["preview"] is True and body["body"] == BODY[:1]
        assert body["access"] == {
            "full": False,
            "reason": "wall",
            "remaining": 0,
            "wall": "hard",
            "require_account": False,
            "receipt": False,
        }
        assert "ten minutes" not in walled.text  # the rest of the story never leaves the server
        decision["full"] = True
        full = (await c.get("/public/cms/stories/pancakes", params={"lang": "hi"})).json()
        assert full["preview"] is False and full["body"] == BODY
        assert full["access"]["reason"] == "free_quota"
        # the list is titles and summaries only, so the check is not asked
        assert (await c.get("/public/cms/stories")).status_code == 200
        assert (await c.get("/public/cms/stories/nope")).status_code == 404
    assert [(s.org_id, s.type, s.lang) for s in seen] == [("org-1", "recipe", "en")] + [
        ("org-1", "recipe", "hi")
    ]
    assert seen[1].version_id == full["version_id"] and seen[0].reading_seconds == 30


async def test_a_check_that_has_no_opinion_serves_the_whole_story(db, svc, clock, session):
    await stories(svc, clock, session)

    def access():
        async def check(story: ServedStory) -> None:
            return None

        return check

    async with client(db, access=access) as c:
        r = await c.get("/public/cms/stories/waffles")
        assert r.json()["body"] == BODY and r.json()["access"] is None
        assert r.headers["cache-control"] == "private, no-store"
