"""The link checker: extraction, internal and external links with a fake fetcher, the job, routes."""

from datetime import timedelta

import httpx
import pytest
from cms_support import ORG, OTHER, URL
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from tsp.audit import Actor
from tsp.cms import CmsError, CmsService, LinkCheck, Principal, build_links_router, register_jobs
from tsp.cms.links import LinkChecker, classify, extract_links, http_fetcher
from tsp.db import Database
from tsp.jobs import JobRegistry

ANN, BO = Actor("ann", "editor"), Actor("bo", "reviewer")
SITE = "https://site.example"


def test_links_are_found_in_fields_markdown_and_bare_text():
    body = [
        {"type": "paragraph", "text": "See [the budget](https://gov.example/budget.pdf) and https://news.example/a."},
        {"type": "image", "src": "https://cdn.example/a.jpg", "alt": "x"},
        {"type": "list", "items": ["[mail](mailto:a@b.c)", "[anchor](#top)", "[inner](/en/pancakes)"]},
        {"type": "embed", "href": "https://gov.example/budget.pdf", "meta": {"url": "https://deep.example/x"}},
        {"type": "paragraph", "text": "no links here, only the number 3.5"},
    ]  # fmt: skip
    assert extract_links(body) == [
        "https://gov.example/budget.pdf",
        "https://news.example/a",
        "https://cdn.example/a.jpg",
        "/en/pancakes",
        "https://deep.example/x",
    ]
    assert (
        len(
            extract_links(
                [{"type": "p", "text": " ".join(f"https://x.example/{i}" for i in range(500))}]
            )
        )
        == 200
    )


def test_statuses_become_states():
    assert classify(200)[0] == classify(301)[0] == "ok"
    assert [classify(c)[0] for c in (404, 410, 400)] == ["broken"] * 3
    assert [classify(c)[0] for c in (401, 403, 429)] == ["restricted"] * 3
    assert [classify(c)[0] for c in (500, 503, None)] == ["unreachable"] * 3
    assert classify(404)[1] == "HTTP 404"


class Fetcher:
    def __init__(self, table):
        self.table, self.calls = table, []

    async def __call__(self, url):
        self.calls.append(url)
        got = self.table.get(url, 200)
        if isinstance(got, Exception):
            raise got
        return got


async def story(svc, slug, body, *, org=ORG, hindi=False, publish=True):
    item = await svc.create(org, "article", slug, "ann")
    await svc.save_version(org, item.id, "en", title=slug.title(), body=body, created_by="ann")
    if hindi:
        await svc.save_version(org, item.id, "hi", title="हिन्दी", body=body, created_by="ann")
        await svc.mark_variant_ready(org, item.id, "en")
        await svc.mark_variant_ready(org, item.id, "hi")
    if publish:
        await svc.submit(org, item.id, ANN)
        await svc.approve(org, item.id, BO)
        await svc.publish(org, item.id, BO)
    return item


def para(*links):
    return [{"type": "paragraph", "text": " ".join(f"[l]({u})" for u in links)}]


@pytest.fixture
def svc(session, clock):
    return CmsService(session, clock=clock)


async def test_internal_links_are_checked_against_the_cms(svc, session, clock):
    await story(svc, "target", para("https://x.example"), hindi=True)
    await story(svc, "other-org-story", para(), org=OTHER)
    await story(svc, "draft-story", para(), publish=False)
    src = await story(
        svc,
        "source",
        para(
            "/en/target", "/target", "/hi/target", "/fr/target", f"{SITE}/en/target",
            "/en/draft-story", "/en/missing", "/about", "/en/other-org-story",
        ),
    )  # fmt: skip
    chk = LinkChecker(
        session, Fetcher({}), site_url=SITE, known_paths=lambda p: p == "/about", clock=clock
    )
    rep = await chk.check_item(ORG, src.id)
    by = {r.url: (r.state, r.detail) for r in rep.results}
    assert by["/en/target"][0] == by["/target"][0] == by["/hi/target"][0] == "ok"
    assert by[f"{SITE}/en/target"][0] == "ok" and by["/about"][0] == "ok"
    assert by["/fr/target"] == ("broken", "no published fr version")
    assert by["/en/draft-story"] == ("broken", "the story is not published")
    assert by["/en/missing"] == ("broken", "no such story or page")
    assert by["/en/other-org-story"][0] == "broken"  # another organization's story is not yours
    assert chk.fetches == 0  # internal links never touch the network
    assert len(rep.problems) == 4


async def test_external_links_use_the_fetcher_once_per_address(svc, session, clock):
    f = Fetcher({"https://gone.example/": 404, "https://slow.example/": None, "https://boom.example/": RuntimeError("x"),
                 "https://wall.example/": 403, "https://down.example/": 503})  # fmt: skip
    a = await story(
        svc,
        "a",
        para(
            "https://ok.example/",
            "https://gone.example/",
            "https://slow.example/",
            "https://boom.example/",
        ),
    )
    b = await story(
        svc,
        "b",
        para(
            "https://ok.example/",
            "https://wall.example/",
            "https://down.example/",
            "ftp://files.example/x",
        ),
    )
    chk = LinkChecker(session, f, site_url=SITE, clock=clock)
    cache = {}
    ra = await chk.check_item(ORG, a.id, cache)
    rb = await chk.check_item(ORG, b.id, cache)
    assert {r.url: r.state for r in ra.results} == {
        "https://ok.example/": "ok", "https://gone.example/": "broken",
        "https://slow.example/": "unreachable", "https://boom.example/": "unreachable",
    }  # fmt: skip
    assert {r.url: r.state for r in rb.results} == {
        "https://ok.example/": "ok", "https://wall.example/": "restricted",
        "https://down.example/": "unreachable", "ftp://files.example/x": "broken",
    }  # fmt: skip
    assert f.calls.count("https://ok.example/") == 1  # shared between the two stories
    assert [r.url for r in ra.problems] == [
        "https://gone.example/",
        "https://slow.example/",
        "https://boom.example/",
    ]
    rows = (
        (await session.execute(select(LinkCheck).where(LinkCheck.item_id == a.id))).scalars().all()
    )
    assert {r.url: (r.state, r.status) for r in rows}["https://gone.example/"] == ("broken", 404)


async def test_a_recheck_replaces_the_last_result_and_drops_removed_links(svc, session, clock):
    f = Fetcher({"https://gone.example/": 404})
    item = await story(svc, "a", para("https://gone.example/", "https://other.example/"))
    chk = LinkChecker(session, f, site_url=SITE, clock=clock)
    await chk.check_item(ORG, item.id)
    f.table["https://gone.example/"] = 200  # the page came back
    await chk.check_item(ORG, item.id)
    rows = {r.url: r.state for r in (await session.execute(select(LinkCheck))).scalars()}
    assert rows == {"https://gone.example/": "ok", "https://other.example/": "ok"}
    await svc.save_version(
        ORG, item.id, "en", title="A", body=para("https://only.example/"), created_by="ann"
    )
    await svc.submit(ORG, item.id, ANN)
    await svc.approve(ORG, item.id, BO)
    await svc.publish(ORG, item.id, BO, kind="update", public_note="Changed the links.")
    await chk.check_item(ORG, item.id)
    assert {r.url for r in (await session.execute(select(LinkCheck))).scalars()} == {
        "https://only.example/"
    }


async def test_only_published_stories_are_checked(svc, session, clock):
    draft = await story(svc, "d", para("https://x.example/"), publish=False)
    chk = LinkChecker(session, Fetcher({}), site_url=SITE, clock=clock)
    with pytest.raises(CmsError, match="only a published"):
        await chk.check_item(ORG, draft.id)
    with pytest.raises(LookupError):
        await chk.check_item(OTHER, draft.id)


async def test_the_run_takes_the_stalest_first_and_is_bounded(svc, session, clock):
    f = Fetcher({"https://gone.example/": 404})
    items = [
        await story(svc, f"s{i}", para(f"https://ok{i}.example/", "https://gone.example/"))
        for i in range(3)
    ]
    await story(svc, "nolinks", para(), org=OTHER)
    chk = LinkChecker(session, f, site_url=SITE, clock=clock, recheck_hours=24)
    first = await chk.run(limit=2, max_fetches=100)
    assert len(first.items) == 2 and not first.stopped_early
    second = await chk.run(limit=10, max_fetches=100)
    assert len(second.items) == 2  # the two never checked come first and only they are due
    names = {i.slug for i in first.items} | {i.slug for i in second.items}
    assert names == {"s0", "s1", "s2", "nolinks"}
    assert f.calls.count("https://gone.example/") == 2  # once per run, shared between its stories
    assert (await chk.run()).items == []  # everything is fresh
    clock.at += timedelta(hours=25)
    third = await chk.run(limit=10, max_fetches=3)  # a cap on network fetches
    assert third.stopped_early and third.fetches >= 3 and 0 < len(third.items) < 4
    assert items  # silence unused


async def test_the_job_is_registered_only_with_a_fetcher(db, clock):
    off, on = JobRegistry(), JobRegistry()
    register_jobs(off)
    register_jobs(on, link_fetcher=Fetcher({}), site_url=SITE)
    assert "cms.check_links" not in off.handlers and "cms.check_links" in on.handlers
    assert "cms-check-links" in on.schedules


async def test_the_http_fetcher_asks_head_then_get_and_follows_guarded_redirects():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, str(req.url)))
        u = req.url.path
        if u == "/head-refused":
            return httpx.Response(405 if req.method == "HEAD" else 200)
        if u == "/moved":
            return httpx.Response(301, headers={"location": "/final"})
        if u == "/loop":
            return httpx.Response(302, headers={"location": "/loop"})
        if u == "/to-private":
            return httpx.Response(302, headers={"location": "http://10.0.0.1/secret"})
        return httpx.Response(404 if u == "/gone" else 200)

    guarded = []

    async def guard(url):
        guarded.append(url)
        if "10.0.0.1" in url:
            raise ValueError("private address")

    f = http_fetcher(guard, transport=httpx.MockTransport(handler))
    base = "https://x.example"
    assert await f(base + "/ok") == 200
    assert await f(base + "/gone") == 404
    assert await f(base + "/head-refused") == 200 and ("GET", base + "/head-refused") in seen
    assert await f(base + "/moved") == 200 and base + "/final" in guarded
    assert await f(base + "/to-private") is None  # a redirect into a private address is refused
    assert await f(base + "/loop") == 302  # gives up after the redirect limit with what it saw


def client(db, who):
    app = FastAPI()

    async def sess():
        d = Database(URL)
        try:
            async with d.session() as s:
                yield s
        finally:
            await d.dispose()

    f = Fetcher({"https://gone.example/": 404})
    app.include_router(
        build_links_router(lambda: who["p"], sess, lambda s: LinkChecker(s, f, site_url=SITE))
    )
    return TestClient(app)


async def test_the_routes(db, session, clock):
    svc = CmsService(session, clock=clock)
    item = await story(
        svc, "a", para("https://gone.example/", "https://ok.example/", "/en/nowhere")
    )
    draft = await story(svc, "d", para(), publish=False)
    await session.commit()
    who = {"p": Principal(ORG, "ann", frozenset({"editor"}))}
    c = client(db, who)
    assert c.get("/cms/links").json() == {"count": 0, "links": []}  # nothing checked yet
    r = c.post(f"/cms/items/{item.id}/links/check")
    assert r.status_code == 200 and r.json()["problems"] == 2 and r.json()["slug"] == "a"
    got = c.get("/cms/links").json()
    assert got["count"] == 2 and {x["state"] for x in got["links"]} == {"broken"}
    assert {x["url"] for x in got["links"]} == {"https://gone.example/", "/en/nowhere"}
    assert c.get("/cms/links", params={"state": "ok"}).json()["count"] == 1
    assert c.post(f"/cms/items/{draft.id}/links/check").status_code == 409
    assert c.post("/cms/items/00000000-0000-0000-0000-000000000000/links/check").status_code == 404
    who["p"] = Principal(ORG, "bo", frozenset({"reviewer"}))
    assert c.get("/cms/links").status_code == 200
    assert c.post(f"/cms/items/{item.id}/links/check").status_code == 403
    who["p"] = Principal(ORG, "x", frozenset())
    assert c.get("/cms/links").status_code == 403
    who["p"] = Principal(OTHER, "ann", frozenset({"editor"}))
    assert c.get("/cms/links").json()["count"] == 0  # another organization sees none of it
