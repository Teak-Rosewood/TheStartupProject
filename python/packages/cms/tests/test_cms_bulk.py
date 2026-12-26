"""Bulk import and export: Markdown with front matter, JSON, dry runs, and what an import never does."""

import json

import pytest
from cms_support import ORG, OTHER, URL
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tsp.audit import Actor
from tsp.cms import CmsService, Principal
from tsp.cms.bulk import (
    Bulk,
    Doc,
    markdown_blocks,
    parse_json,
    parse_markdown,
    to_json_item,
    to_markdown,
)
from tsp.cms.bulk_api import build_bulk_router
from tsp.db import Database

ANN = Actor("ann", "editor")

MD = """---
slug: school-meals
type: article
lang: en
title: "Free school meals: what changes"
summary: What changes in April.
topics: [Education, budget]
---
## What changes

Meals are free for **all** pupils,
from April.

> A good start.
> - The minister

- one
- two
  wrapped

1. first
2. second

![A canteen](https://cdn.example/a.jpg "Lunch time")
"""


def test_markdown_becomes_the_blocks_the_reader_draws():
    d = parse_markdown(MD)
    assert (d.slug, d.type, d.lang) == ("school-meals", "article", "en")
    assert d.title == "Free school meals: what changes" and d.topics == ["Education", "budget"]
    assert d.body == [
        {"type": "heading", "level": 2, "text": "What changes"},
        {"type": "paragraph", "text": "Meals are free for **all** pupils, from April."},
        {"type": "quote", "text": "A good start.", "cite": "The minister"},
        {"type": "list", "ordered": False, "items": ["one", "two wrapped"]},
        {"type": "list", "ordered": True, "items": ["first", "second"]},
        {"type": "image", "src": "https://cdn.example/a.jpg", "alt": "A canteen", "caption": "Lunch time"},
    ]  # fmt: skip


def test_front_matter_lists_in_dash_form_and_clear_errors():
    d = parse_markdown("---\nslug: a\ntitle: T\ntopics:\n  - x\n  - 'y z'\n---\nbody\n")
    assert d.topics == ["x", "y z"] and d.body == [{"type": "paragraph", "text": "body"}]
    for text, word in [
        ("no front matter", "must start"),
        ("---\nslug: a\n", "not closed"),
        ("---\nslug: a\nbogus line\n---\nx", "cannot read"),
        ("---\nslug: a\ncolour: red\n---\nx", "unknown front matter key"),
        ("---\nslug: a\n---\n<!-- block: {nope} -->", "cannot read a block comment"),
    ]:
        with pytest.raises(ValueError, match=word):
            parse_markdown(text)


def test_levels_clamp_and_html_is_just_text():
    assert markdown_blocks("# One\n#### Four\n###### Six") == [
        {"type": "heading", "level": 2, "text": "One"},
        {"type": "heading", "level": 4, "text": "Four"},
        {"type": "paragraph", "text": "###### Six"},
    ]
    assert markdown_blocks("<script>alert(1)</script>") == [
        {"type": "paragraph", "text": "<script>alert(1)</script>"}
    ]


def test_markdown_round_trips_including_blocks_it_cannot_say():
    body = [
        {"type": "heading", "level": 3, "text": "Why"},
        {"type": "paragraph", "text": "Plain."},
        {"type": "quote", "text": "Q", "cite": "Who"},
        {"type": "list", "ordered": True, "items": ["a", "b"]},
        {"type": "image", "src": "https://x/y.png", "alt": "alt", "caption": "cap"},
        {
            "type": "image",
            "src": "https://x/z.png",
            "alt": "ai",
            "ai_image": "p1",
            "ai_label": "AI",
        },
        {"type": "poll_slot", "poll": "--weird-->"},
    ]
    d = Doc(
        "s",
        "Title: with colon",
        body,
        summary="Sum",
        topics=["a", "b"],
        lang="hi",
        author_kind="mixed",
    )
    back = parse_markdown(to_markdown(d))
    assert back == d


def test_json_in_both_shapes():
    one = {"slug": "a", "title": "A", "body": [{"type": "paragraph", "text": "x"}], "topics": ["t"]}
    assert parse_json(json.dumps({"items": [one]}))[0].title == "A"
    assert parse_json(json.dumps([one]))[0].topics == ["t"]
    assert to_json_item(parse_json(json.dumps([one]))[0])["slug"] == "a"
    for text, word in [("{", "not valid JSON"), ('{"items": 3}', "expected"), ("[1]", "not an object"),
                       ('[{"body": [1]}]', "list of blocks")]:  # fmt: skip
        with pytest.raises(ValueError, match=word):
            parse_json(text)


@pytest.fixture
def bulk(session, clock):
    return Bulk(CmsService(session, clock=clock))


def doc(slug="a", **kw):
    return Doc(
        **({"slug": slug, "title": "Title", "body": [{"type": "paragraph", "text": "x"}]} | kw)
    )


async def test_a_dry_run_reports_and_writes_nothing(bulk):
    rep = await bulk.import_docs(ORG, [doc("a"), doc("b")], ANN)  # dry run is the default
    assert rep.dry_run and rep.ok and [r.action for r in rep.rows] == ["create", "create"]
    rows, total = await bulk.cms.list_items(ORG)
    assert total == 0


async def test_import_creates_drafts_and_never_publishes(bulk):
    rep = await bulk.import_docs(ORG, [parse_markdown(MD)], ANN, dry_run=False)
    assert rep.ok and rep.count("create") == 1
    item = await bulk.cms.by_slug(ORG, "school-meals")
    assert item.state == "draft" and item.topics == ["education", "budget"]
    v = (await bulk.cms.versions(ORG, item.id))[0]
    assert (
        v.title.startswith("Free school")
        and v.change_note == "Bulk import"
        and v.created_by == "ann"
    )


async def test_importing_again_is_a_no_op_and_a_change_makes_a_new_version(bulk):
    await bulk.import_docs(ORG, [doc("a")], ANN, dry_run=False)
    again = await bulk.import_docs(ORG, [doc("a")], ANN, dry_run=False)
    assert [r.action for r in again.rows] == ["unchanged"]
    changed = await bulk.import_docs(ORG, [doc("a", title="New title")], ANN, dry_run=False)
    assert [r.action for r in changed.rows] == ["update"]
    item = await bulk.cms.by_slug(ORG, "a")
    assert [v.number for v in await bulk.cms.versions(ORG, item.id)] == [1, 2]


async def test_one_bad_item_stops_the_whole_import(bulk):
    docs = [doc("good"), doc("Bad Slug"), doc("empty", body=[]), doc("good"), doc("t", title=" "),
            doc("ai", author_kind="robot"), doc("n", body=[{"text": "no type"}])]  # fmt: skip
    rep = await bulk.import_docs(ORG, docs, ANN, dry_run=False)
    assert not rep.ok
    msgs = {r.slug: r.message for r in rep.rows if r.action == "error"}
    assert "lowercase" in msgs["Bad Slug"] and "empty" in msgs["empty"].lower()
    assert "twice" in msgs["good"] and "title" in msgs["t"] and "author_kind" in msgs["ai"]
    assert "no type" in msgs["n"]
    _, total = await bulk.cms.list_items(ORG)
    assert total == 0  # even "good" was not written


async def test_a_story_of_another_type_is_not_overwritten_and_orgs_are_apart(bulk):
    await bulk.import_docs(ORG, [doc("a", type="recipe")], ANN, dry_run=False)
    rep = await bulk.import_docs(ORG, [doc("a", type="article")], ANN, dry_run=False)
    assert rep.rows[0].action == "error" and "recipe" in rep.rows[0].message
    other = await bulk.import_docs(OTHER, [doc("a")], ANN, dry_run=False)
    assert other.ok  # the same slug in another organization is a different story
    with pytest.raises(Exception, match="at most"):
        await bulk.import_docs(ORG, [doc(f"s{i}") for i in range(501)], ANN)


async def test_export_round_trips_what_was_imported(bulk):
    await bulk.import_docs(ORG, [parse_markdown(MD), doc("b", topics=["x"])], ANN, dry_run=False)
    out = await bulk.export_docs(ORG, states=("draft",))
    assert [d.slug for d in out] == ["b", "school-meals"]  # same moment, so by slug
    assert parse_markdown(to_markdown(out[1])).body == parse_markdown(MD).body
    assert (await bulk.export_docs(ORG, states=("published",))) == []
    assert (await bulk.export_docs(OTHER, states=("draft",))) == []


async def test_export_gives_the_published_version_not_a_later_draft(bulk):
    await bulk.import_docs(ORG, [doc("a", title="Live")], ANN, dry_run=False)
    cms = bulk.cms
    item = await cms.by_slug(ORG, "a")
    await cms.submit(ORG, item.id, ANN)
    await cms.approve(ORG, item.id, Actor("bo", "reviewer"))
    await cms.publish(ORG, item.id, Actor("bo", "reviewer"))
    await bulk.import_docs(ORG, [doc("a", title="Next draft")], ANN, dry_run=False)
    out = await bulk.export_docs(ORG)
    assert [d.title for d in out] == ["Live"]


def client():
    app = FastAPI()
    who = {"p": Principal(ORG, "ann", frozenset({"editor"}))}

    async def sess():
        d = Database(URL)
        try:
            async with d.session() as s:
                yield s
        finally:
            await d.dispose()

    app.include_router(build_bulk_router(lambda: who["p"], sess), prefix="/api")
    return TestClient(app), who


async def test_the_routes(db):
    c, who = client()
    body = {
        "format": "markdown",
        "files": [{"path": "a.md", "content": MD}, {"path": "bad.md", "content": "oops"}],
    }
    r = c.post("/api/cms/bulk/import", json=body)
    out = r.json()
    assert r.status_code == 200 and out["dry_run"] and not out["ok"] and out["errors"] == 1
    assert out["rows"][0] == {
        "slug": "bad.md",
        "action": "error",
        "message": "the file must start with a --- front matter block",
    }
    body["files"].pop()
    out = c.post("/api/cms/bulk/import?dry_run=false", json=body).json()
    assert (out["ok"], out["dry_run"], out["created"]) == (True, False, 1)
    again = c.post("/api/cms/bulk/import?dry_run=false", json=body).json()
    assert again["unchanged"] == 1 and again["created"] == 0
    j = {
        "format": "json",
        "files": [
            {
                "content": json.dumps(
                    [{"slug": "j", "title": "J", "body": [{"type": "paragraph", "text": "x"}]}]
                )
            }
        ],
    }
    assert c.post("/api/cms/bulk/import?dry_run=false", json=j).json()["created"] == 1
    md = c.get("/api/cms/bulk/export?state=draft").json()
    assert md["count"] == 2 and md["files"][0]["path"] == "school-meals.en.md"
    js = c.get("/api/cms/bulk/export?format=json&state=draft").json()
    assert json.loads(js["files"][0]["content"])["items"][1]["slug"] == "j"
    assert (
        c.post("/api/cms/bulk/import", json={"format": "json", "files": [{"content": "{"}]}).json()[
            "errors"
        ]
        == 1
    )
    who["p"] = Principal(ORG, "x", frozenset())
    assert c.get("/api/cms/bulk/export").status_code == 403
    assert c.post("/api/cms/bulk/import", json=body).status_code == 403
    who["p"] = Principal(ORG, "bo", frozenset({"reviewer"}))
    assert c.get("/api/cms/bulk/export").status_code == 200
    assert c.post("/api/cms/bulk/import", json=body).status_code == 403
