import uuid
from datetime import timedelta

import pytest
from cms_support import ORG, OTHER, URL
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from tsp.audit import Actor, AuditLog
from tsp.cms import (
    AllVariantsReady,
    CheckResult,
    CmsError,
    CmsService,
    Item,
    Principal,
    PublishBlocked,
    build_router,
    default_registry,
    register_jobs,
)
from tsp.db import Database, scope_all_orgs
from tsp.jobs import JobRegistry, Worker

ANN, BO = Actor("ann", "editor"), Actor("bo", "reviewer")
BODY = [
    {"type": "paragraph", "text": "Whisk the eggs."},
    {"type": "paragraph", "text": "Fold in flour."},
]


@pytest.fixture
def svc(session, clock):
    return CmsService(session, clock=clock)


async def draft(svc, slug="pancakes", **kw):
    item = await svc.create(ORG, "recipe", slug, "ann")
    args = dict(title="Pancakes", body=BODY, created_by="ann") | kw
    await svc.save_version(ORG, item.id, "en", **args)
    return item


async def to_approved(svc, item):
    await svc.submit(ORG, item.id, ANN)
    await svc.approve(ORG, item.id, BO)


async def test_draft_to_published_with_checks_audit_and_results(svc, session):
    item = await draft(svc)
    await to_approved(svc, item)
    done = await svc.publish(ORG, item.id, BO)
    assert done.state == "published" and done.published_version_id == done.current_version_id
    assert (await svc.get_published(ORG, "pancakes")).title == "Pancakes"
    actions = [
        a.action for a in (await session.execute(select(AuditLog).order_by(AuditLog.id))).scalars()
    ]
    assert actions == ["cms.item.submit", "cms.item.approve", "cms.item.publish"]


async def test_missing_fields_block_publishing_and_leave_the_item_approved(svc):
    item = await svc.create(ORG, "recipe", "empty", "ann")
    await svc.save_version(ORG, item.id, "en", title="", body=[], created_by="ann")
    await to_approved(svc, item)
    with pytest.raises(PublishBlocked) as e:
        await svc.publish(ORG, item.id, BO)
    assert e.value.failed[0][0] == "required_fields" and e.value.failed[0][1].details[
        "missing"
    ] == ["title", "body"]
    assert (await svc.get(ORG, item.id)).state == "approved"
    assert await svc.get_published(ORG, "empty") is None


async def test_ai_written_versions_need_a_disclosure_block(svc):
    item = await draft(svc, "ai-pancakes", author_kind="ai")
    await to_approved(svc, item)
    with pytest.raises(PublishBlocked, match="disclosure_present"):
        await svc.publish(ORG, item.id, BO)
    await svc.save_version(
        ORG, item.id, "en", title="Pancakes", body=BODY, author_kind="ai", created_by="ann",
        disclosures=[await svc.disclosure(ORG, "ai_assistance", "en")],
    )  # fmt: skip
    assert (await svc.get(ORG, item.id)).state == "draft"  # new content needs a new review
    await to_approved(svc, item)
    assert (await svc.publish(ORG, item.id, BO)).state == "published"


async def test_ai_images_need_a_label_to_publish(svc):
    pic = {"type": "image", "src": "/a.png", "alt": "A chamber"}
    body = [
        *BODY,
        {**pic, "ai_image": "img1"},
        {**pic, "ai_image": True, "ai_label": "  "},
        pic,  # an ordinary photo needs nothing
    ]
    item = await draft(svc, "ai-pictures", body=body)
    await to_approved(svc, item)
    with pytest.raises(PublishBlocked) as e:
        await svc.publish(ORG, item.id, BO)
    name, result = e.value.failed[0]
    assert name == "ai_images_labelled" and result.details == {"unlabelled": ["img1", "block 3"]}
    label = "AI-generated illustration"
    body[2]["ai_label"] = body[3]["ai_label"] = label
    await svc.save_version(ORG, item.id, "en", title="Pancakes", body=body, created_by="ann")
    await to_approved(svc, item)
    assert (await svc.publish(ORG, item.id, BO)).state == "published"


async def test_disclosure_templates_are_per_org_and_language_with_fallbacks(svc):
    assert "AI" in (await svc.disclosure(ORG, "ai_assistance", "en"))["text"]  # built-in wording
    await svc.set_disclosure_template(ORG, "ai_assistance", "hi", "इस सामग्री में AI की मदद ली गई।")
    await svc.set_disclosure_template(ORG, "ai_assistance", "en", "Written with AI help.")
    assert (await svc.disclosure(ORG, "ai_assistance", "hi"))["text"].startswith("इस")
    assert (await svc.disclosure(ORG, "ai_assistance", "hi-IN"))["text"].startswith(
        "इस"
    )  # base language
    assert (await svc.disclosure(ORG, "ai_assistance", "ta"))[
        "text"
    ] == "Written with AI help."  # falls back to en
    assert (await svc.disclosure(OTHER, "ai_assistance", "en"))["text"].startswith(
        "Parts of this"
    )  # other org
    with pytest.raises(CmsError):
        await svc.disclosure(ORG, "gossip", "en")


async def test_all_variants_ready_blocks_until_each_language_is_marked_ready(session, clock):
    reg = default_registry()
    reg.register("recipe", AllVariantsReady(["en", "hi"]))
    svc = CmsService(session, checks=reg, clock=clock)
    item = await draft(svc)
    await to_approved(svc, item)
    await svc.mark_variant_ready(ORG, item.id, "en")
    with pytest.raises(PublishBlocked) as e:
        await svc.publish(ORG, item.id, BO)
    assert e.value.failed[0][1].details == {"not_ready": ["hi"]}
    # editing the approved English text sends it back to draft; add Hindi, ready both, go again
    await svc.save_version(ORG, item.id, "hi", title="पैनकेक", body=BODY, created_by="ann")
    await svc.mark_variant_ready(ORG, item.id, "en")
    await svc.mark_variant_ready(ORG, item.id, "hi")
    await to_approved(svc, item)
    await svc.publish(ORG, item.id, BO)
    assert (await svc.get_published(ORG, "pancakes", "hi")).title == "पैनकेक"
    assert (await svc.get_published(ORG, "pancakes", "fr")) is None
    assert {v.state for v in (await svc.variants(item.id)).values()} == {"published"}


async def test_non_blocking_failures_are_warnings(session, clock):
    class Picky:
        name, blocking = "has_summary", False

        async def run(self, ctx, item, version):
            return CheckResult(bool(version.summary), {})

    reg = default_registry()
    reg.register("*", Picky())
    svc = CmsService(session, checks=reg, clock=clock)
    item = await draft(svc)
    await to_approved(svc, item)
    await svc.publish(ORG, item.id, BO)
    meta = (
        (await session.execute(select(AuditLog).where(AuditLog.action == "cms.item.publish")))
        .scalar_one()
        .meta
    )
    assert meta["warnings"] == ["has_summary"]
    with pytest.raises(ValueError, match="already registered"):
        reg.register("*", Picky())


async def test_review_rules(svc):
    item = await draft(svc)
    with pytest.raises(CmsError, match="needs in_review"):
        await svc.approve(ORG, item.id, BO)
    await svc.submit(ORG, item.id, ANN)
    with pytest.raises(CmsError, match="wrote it"):
        await svc.approve(ORG, item.id, Actor("ann", "reviewer"))  # four eyes
    assert (await svc.request_changes(ORG, item.id, BO, "needs a photo")).state == "draft"
    await svc.submit(ORG, item.id, ANN)
    await svc.approve(ORG, item.id, BO)
    with pytest.raises(CmsError, match="needs draft"):
        await svc.submit(ORG, item.id, ANN)
    empty = await svc.create(ORG, "recipe", "nothing", "ann")
    with pytest.raises(CmsError, match="save a version"):
        await svc.submit(ORG, empty.id, ANN)


async def test_slugs_are_unique_per_org_and_items_are_invisible_across_orgs(svc):
    item = await draft(svc)
    with pytest.raises(CmsError, match="already used"):
        await svc.create(ORG, "recipe", "pancakes")
    await svc.create(OTHER, "recipe", "pancakes")  # same slug, other org
    with pytest.raises(LookupError):
        await svc.get(OTHER, item.id)
    with pytest.raises(LookupError):
        await svc.publish(OTHER, item.id, BO)


async def test_scheduled_publish_waits_for_its_time_and_blocked_items_fall_back(session, db, clock):
    svc = CmsService(session, clock=clock)
    ok, bad = await draft(svc, "ok"), await draft(svc, "bad")
    await svc.save_version(ORG, bad.id, "en", title="Bad", body=[], created_by="ann")
    for i in (ok, bad):
        await to_approved(svc, i)
    at = clock.at + timedelta(hours=2)
    with pytest.raises(CmsError, match="timezone"):
        await svc.schedule(ORG, ok.id, at.replace(tzinfo=None), BO)
    await svc.schedule(ORG, ok.id, at, BO)
    await svc.schedule(ORG, bad.id, at, BO)
    await session.commit()

    reg = JobRegistry()
    register_jobs(reg, clock=clock)
    assert "cms-publish-due" in reg.schedules
    worker = Worker(reg, db, poll_interval=0.01)

    async def tick():
        async with db.session() as s:
            from tsp.jobs import enqueue

            await enqueue(s, "cms.publish_due")
        await worker.run_once()

    await tick()  # 09:00, nothing due yet
    async with db.session() as s:
        await scope_all_orgs(s)  # the suite runs as an ordinary role: look everywhere
        assert (await s.get(Item, ok.id)).state == "scheduled"
    clock.at = at
    await tick()
    async with db.session() as s:
        await scope_all_orgs(s)  # the suite runs as an ordinary role: look everywhere
        got_ok, got_bad = await s.get(Item, ok.id), await s.get(Item, bad.id)
        assert got_ok.state == "published" and got_ok.published_at == at
        assert (
            got_bad.state == "approved" and got_bad.publish_at is None
        )  # not retried every minute
        actions = {a.action for a in (await s.execute(select(AuditLog))).scalars()}
    assert {"cms.item.publish", "cms.item.publish_blocked"} <= actions


async def test_editing_after_approval_returns_to_draft_and_a_published_item_keeps_serving(svc):
    item = await draft(svc)
    await to_approved(svc, item)
    await svc.save_version(ORG, item.id, "en", title="Pancakes v2", body=BODY, created_by="ann")
    assert (await svc.get(ORG, item.id)).state == "draft"
    await to_approved(svc, item)
    await svc.publish(ORG, item.id, BO)
    with pytest.raises(CmsError, match="already published"):
        await svc.submit(ORG, item.id, ANN)
    await svc.save_version(ORG, item.id, "en", title="Pancakes v3", body=BODY, created_by="ann")
    live = await svc.get(ORG, item.id)
    assert (
        live.state == "published"
        and (await svc.get_published(ORG, "pancakes")).title == "Pancakes v2"
    )
    await svc.submit(
        ORG, item.id, ANN
    )  # a published item with pending changes goes back through review
    await svc.approve(ORG, item.id, BO)
    await svc.publish(ORG, item.id, BO, kind="update", public_note="Reworded step 2.")
    assert (await svc.get_published(ORG, "pancakes")).title == "Pancakes v3"


async def test_unpublish_needs_a_reason_and_hides_the_item(svc):
    item = await draft(svc)
    await to_approved(svc, item)
    await svc.publish(ORG, item.id, BO)
    with pytest.raises(CmsError, match="reason"):
        await svc.unpublish(ORG, item.id, " ", BO)
    out = await svc.unpublish(ORG, item.id, "factual error", BO)
    assert out.state == "unpublished" and await svc.get_published(ORG, "pancakes") is None
    with pytest.raises(CmsError, match="not published"):
        await svc.unpublish(ORG, item.id, "again", BO)


async def test_diff_between_versions(svc):
    item = await draft(svc)
    v1 = (await svc.versions(ORG, item.id))[0]
    v2 = await svc.save_version(
        ORG, item.id, "en", title="Fluffy Pancakes",
        body=[BODY[0], {"type": "paragraph", "text": "Fold in sifted flour."}, {"type": "paragraph", "text": "Rest 5 min."}],
        created_by="ann",
    )  # fmt: skip
    d = await svc.diff(ORG, v1.id, v2.id)
    assert d.title == ("Pancakes", "Fluffy Pancakes")
    assert [op for op, _, _ in d.ops] == ["replace"]
    assert d.ops[0][1] == [BODY[1]] and len(d.ops[0][2]) == 2
    same = await svc.diff(ORG, v2.id, v2.id)
    assert same.title is None and same.ops == []
    with pytest.raises(LookupError):
        await svc.diff(OTHER, v1.id, v2.id)


async def test_editor_api_enforces_roles_and_reports_blocked_publishes(db):
    app = FastAPI()
    who = {"p": Principal(ORG, "ann", frozenset({"editor"}))}

    async def sess():
        d = Database(URL)
        try:
            async with d.session() as s:
                yield s
        finally:
            await d.dispose()

    app.include_router(build_router(lambda: who["p"], sess), prefix="/api")
    c = TestClient(app)
    made = c.post("/api/cms/items", json={"type": "recipe", "slug": "waffles"})
    assert made.status_code == 201
    iid = made.json()["id"]
    assert c.post("/api/cms/items", json={"type": "recipe", "slug": "waffles"}).status_code == 409
    assert c.post("/api/cms/items", json={"type": "recipe", "slug": "Bad Slug"}).status_code == 422
    c.post(f"/api/cms/items/{iid}/versions", json={"lang": "en", "title": "", "body": []})
    assert c.post(f"/api/cms/items/{iid}/submit").json()["state"] == "in_review"
    assert c.post(f"/api/cms/items/{iid}/approve").status_code == 403  # editors cannot approve
    who["p"] = Principal(ORG, "bo", frozenset({"reviewer"}))
    assert c.post(f"/api/cms/items/{iid}/approve").json()["state"] == "approved"
    blocked = c.post(f"/api/cms/items/{iid}/publish")
    assert (
        blocked.status_code == 409
        and blocked.json()["detail"]["failed"][0]["check"] == "required_fields"
    )
    who["p"] = Principal(OTHER, "zed", frozenset({"editor", "reviewer"}))
    assert c.get(f"/api/cms/items/{iid}").status_code == 404
    who["p"] = Principal(ORG, "x", frozenset())
    assert c.get(f"/api/cms/items/{iid}").status_code == 403
    assert uuid.UUID(iid)


async def test_list_filters_by_state_and_pages(svc, clock):
    first = await draft(svc, "pancakes")
    await to_approved(svc, first)
    clock.at += timedelta(minutes=1)
    second = await draft(svc, "waffles", title="Waffles")
    await svc.submit(ORG, second.id, ANN)
    clock.at += timedelta(minutes=1)
    empty = await svc.create(ORG, "recipe", "crepes", "ann")

    rows, total = await svc.list_items(ORG)
    assert total == 3
    assert {i.slug for i, _ in rows} == {"pancakes", "waffles", "crepes"}
    assert dict((i.slug, v.title if v else None) for i, v in rows)["crepes"] is None
    queue, n = await svc.list_items(ORG, states=["in_review"])
    assert n == 1 and [i.id for i, _ in queue] == [second.id]
    page, n = await svc.list_items(ORG, limit=2, offset=2)
    assert n == 3 and len(page) == 1
    assert empty.id in {i.id for i, _ in rows}


async def test_editor_api_lists_items_and_reads_versions(db):
    app = FastAPI()
    who = {"p": Principal(ORG, "ann", frozenset({"editor"}))}

    async def sess():
        d = Database(URL)
        try:
            async with d.session() as s:
                yield s
        finally:
            await d.dispose()

    app.include_router(build_router(lambda: who["p"], sess), prefix="/api")
    c = TestClient(app)
    iid = c.post("/api/cms/items", json={"type": "recipe", "slug": "waffles"}).json()["id"]
    c.post("/api/cms/items", json={"type": "recipe", "slug": "crepes"})
    vid = c.post(
        f"/api/cms/items/{iid}/versions",
        json={"lang": "en", "title": "Waffles", "body": BODY, "summary": "Crisp."},
    ).json()["id"]
    c.post(f"/api/cms/items/{iid}/submit")

    everything = c.get("/api/cms/items").json()
    assert everything["total"] == 2
    queue = c.get("/api/cms/items", params={"state": "in_review"}).json()
    assert queue["total"] == 1
    row = queue["items"][0]
    assert (row["id"], row["title"], row["state"]) == (iid, "Waffles", "in_review")
    assert row["updated_at"] is not None
    both = c.get("/api/cms/items", params=[("state", "draft"), ("state", "in_review")]).json()
    assert both["total"] == 2
    assert c.get("/api/cms/items", params={"state": "nonsense"}).status_code == 422
    assert c.get("/api/cms/items", params={"limit": 0}).status_code == 422

    v = c.get(f"/api/cms/items/{iid}/versions/{vid}").json()
    assert (v["title"], v["body"], v["summary"], v["created_by"]) == (
        "Waffles",
        BODY,
        "Crisp.",
        "ann",
    )
    assert c.get(f"/api/cms/items/{iid}/versions/{uuid.uuid4()}").status_code == 404

    who["p"] = Principal(OTHER, "zed", frozenset({"editor", "reviewer"}))
    assert c.get("/api/cms/items").json() == {"items": [], "total": 0}
    assert c.get(f"/api/cms/items/{iid}/versions/{vid}").status_code == 404
    who["p"] = Principal(ORG, "x", frozenset())
    assert c.get("/api/cms/items").status_code == 403
    assert c.get(f"/api/cms/items/{iid}/versions/{vid}").status_code == 403


async def test_editor_api_schedules_and_unschedules(db, clock):
    app = FastAPI()
    who = {"p": Principal(ORG, "ann", frozenset({"editor"}))}

    async def sess():
        d = Database(URL)
        try:
            async with d.session() as s:
                yield s
        finally:
            await d.dispose()

    app.include_router(build_router(lambda: who["p"], sess), prefix="/api")
    c = TestClient(app)
    iid = c.post("/api/cms/items", json={"type": "recipe", "slug": "scones"}).json()["id"]
    c.post(f"/api/cms/items/{iid}/versions", json={"lang": "en", "title": "Scones", "body": BODY})
    c.post(f"/api/cms/items/{iid}/submit")
    who["p"] = Principal(ORG, "bo", frozenset({"reviewer"}))
    c.post(f"/api/cms/items/{iid}/approve")
    at = (clock.at + timedelta(days=1)).isoformat()
    scheduled = c.post(f"/api/cms/items/{iid}/schedule", json={"at": at}).json()
    assert scheduled["state"] == "scheduled" and scheduled["publish_at"] is not None
    who["p"] = Principal(ORG, "ann", frozenset({"editor"}))
    assert c.post(f"/api/cms/items/{iid}/unschedule").status_code == 403
    who["p"] = Principal(ORG, "bo", frozenset({"reviewer"}))
    back = c.post(f"/api/cms/items/{iid}/unschedule").json()
    assert back["state"] == "approved" and back["publish_at"] is None
    assert c.post(f"/api/cms/items/{iid}/unschedule").status_code == 409


async def test_editor_api_compares_two_versions(db):
    app = FastAPI()
    who = {"p": Principal(ORG, "ann", frozenset({"editor"}))}

    async def sess():
        d = Database(URL)
        try:
            async with d.session() as s:
                yield s
        finally:
            await d.dispose()

    app.include_router(build_router(lambda: who["p"], sess), prefix="/api")
    c = TestClient(app)
    iid = c.post("/api/cms/items", json={"type": "recipe", "slug": "crumble"}).json()["id"]
    other = c.post("/api/cms/items", json={"type": "recipe", "slug": "tart"}).json()["id"]
    first = {"lang": "en", "title": "Crumble", "summary": "Easy.", "body": BODY}
    v1 = c.post(f"/api/cms/items/{iid}/versions", json=first).json()["id"]
    body2 = [BODY[0], {"type": "paragraph", "text": "Bake for 40 minutes."}]
    v2 = c.post(
        f"/api/cms/items/{iid}/versions",
        json={**first, "title": "Apple crumble", "body": body2},
    ).json()["id"]
    vo = c.post(f"/api/cms/items/{other}/versions", json=first).json()["id"]

    d = c.get(f"/api/cms/items/{iid}/diff", params={"from_version": v1, "to_version": v2})
    assert d.status_code == 200, d.text
    got = d.json()
    assert (got["from_version"]["number"], got["to_version"]["number"]) == (1, 2)
    assert got["title"] == {"old": "Crumble", "new": "Apple crumble"}
    assert got["summary"] is None
    assert [ch["op"] for ch in got["changes"]] == ["replace"]
    assert got["changes"][0]["new"] == [body2[1]]
    same = c.get(f"/api/cms/items/{iid}/diff", params={"from_version": v2, "to_version": v2})
    assert same.json()["changes"] == [] and same.json()["title"] is None
    # a version of another item, or another organization, is not found
    cross = c.get(f"/api/cms/items/{iid}/diff", params={"from_version": v1, "to_version": vo})
    assert cross.status_code == 404
    who["p"] = Principal(OTHER, "zed", frozenset({"editor"}))
    params = {"from_version": v1, "to_version": v2}
    assert c.get(f"/api/cms/items/{iid}/diff", params=params).status_code == 404


async def test_editor_api_lists_variants_and_marks_them_ready(db):
    app = FastAPI()
    who = {"p": Principal(ORG, "ann", frozenset({"editor"}))}

    async def sess():
        d = Database(URL)
        try:
            async with d.session() as s:
                yield s
        finally:
            await d.dispose()

    app.include_router(build_router(lambda: who["p"], sess), prefix="/api")
    c = TestClient(app)
    iid = c.post("/api/cms/items", json={"type": "recipe", "slug": "dosa"}).json()["id"]
    hi = {"lang": "hi", "title": "डोसा", "body": BODY}
    hv = c.post(f"/api/cms/items/{iid}/versions", json=hi).json()["id"]
    ev = c.post(
        f"/api/cms/items/{iid}/versions", json={"lang": "en", "title": "Dosa", "body": BODY}
    ).json()["id"]

    item = c.get(f"/api/cms/items/{iid}").json()
    assert item["current_version_id"] == ev  # the primary language sets the current version
    assert item["variants"] == [  # primary language first
        {"lang": "en", "state": "draft", "version_id": ev},
        {"lang": "hi", "state": "draft", "version_id": hv},
    ]
    ready = c.post(f"/api/cms/items/{iid}/variants/hi/ready")
    assert ready.status_code == 200, ready.text
    assert ready.json() == {"lang": "hi", "state": "ready", "version_id": hv}
    assert c.post(f"/api/cms/items/{iid}/variants/hi/ready").json()["state"] == "ready"
    assert c.post(f"/api/cms/items/{iid}/variants/fr/ready").status_code == 409
    assert c.post(f"/api/cms/items/{iid}/variants/x/ready").status_code == 422
    # a new Hindi version is a draft again
    hv2 = c.post(f"/api/cms/items/{iid}/versions", json={**hi, "title": "मसाला डोसा"}).json()
    variants = c.get(f"/api/cms/items/{iid}").json()["variants"]
    assert variants[1] == {"lang": "hi", "state": "draft", "version_id": hv2["id"]}

    who["p"] = Principal(ORG, "x", frozenset())
    assert c.post(f"/api/cms/items/{iid}/variants/hi/ready").status_code == 403
    who["p"] = Principal(OTHER, "zed", frozenset({"editor"}))
    assert c.post(f"/api/cms/items/{iid}/variants/hi/ready").status_code == 404

    d = Database(URL)
    try:
        async with d.session() as s:
            await scope_all_orgs(s)
            rows = (
                (
                    await s.execute(
                        select(AuditLog).where(AuditLog.action == "cms.item.variant_ready")
                    )
                )
                .scalars()
                .all()
            )
            assert [(r.actor_sub, r.meta["lang"]) for r in rows] == [("ann", "hi")]
    finally:
        await d.dispose()


async def test_editor_api_lists_creates_and_deletes_windows(db):
    from tsp.cms import Windows

    app = FastAPI()
    who = {"p": Principal(ORG, "bo", frozenset({"editor", "reviewer"}))}

    async def sess():
        d = Database(URL)
        try:
            async with d.session() as s:
                yield s
                await s.commit()
        finally:
            await d.dispose()

    app.include_router(build_router(lambda: who["p"], sess), prefix="/api")
    c = TestClient(app)
    assert c.get("/api/cms/windows").json() == []
    body = {
        "name": "General election",
        "starts_at": "2026-01-01T00:00:00+05:30",
        "ends_at": "2099-01-01T00:00:00+05:30",
        "block_types": ["poll_results", "poll_results"],
        "require_check": ["window_review"],
    }
    r = c.post("/api/cms/windows", json=body)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["name"] == "General election" and out["running"] is True
    assert out["block_types"] == ["poll_results"] and out["require_check"] == ["window_review"]
    assert out["region"] is None
    assert c.post("/api/cms/windows", json=body).status_code == 409  # names are unique
    bad = {**body, "name": "Backwards", "ends_at": "2025-01-01T00:00:00+05:30"}
    assert c.post("/api/cms/windows", json=bad).status_code == 422
    naive = {**body, "name": "No zone", "starts_at": "2026-01-01T00:00:00"}
    assert c.post("/api/cms/windows", json=naive).status_code == 422
    later = {**body, "name": "Court case", "region": "IN-KA", "starts_at": "2098-01-01T00:00:00Z"}
    assert c.post("/api/cms/windows", json=later).json()["running"] is False
    assert [w["name"] for w in c.get("/api/cms/windows").json()] == [
        "Court case",
        "General election",
    ]

    d = Database(URL)
    try:
        async with d.session() as s:
            assert [w.name for w in await Windows(s).active(ORG)] == ["General election"]
    finally:
        await d.dispose()

    who["p"] = Principal(ORG, "ann", frozenset({"editor"}))  # editors see windows, not change them
    assert len(c.get("/api/cms/windows").json()) == 2
    assert c.post("/api/cms/windows", json={**body, "name": "x"}).status_code == 403
    assert c.delete("/api/cms/windows/Court case").status_code == 403
    who["p"] = Principal(OTHER, "zed", frozenset({"editor", "reviewer"}))
    assert c.get("/api/cms/windows").json() == []
    assert c.delete("/api/cms/windows/Court case").status_code == 404
    who["p"] = Principal(ORG, "x", frozenset())
    assert c.get("/api/cms/windows").status_code == 403

    who["p"] = Principal(ORG, "bo", frozenset({"reviewer"}))
    assert c.delete("/api/cms/windows/Court case").status_code == 204
    assert c.delete("/api/cms/windows/Court case").status_code == 404
    assert [w["name"] for w in c.get("/api/cms/windows").json()] == ["General election"]

    d = Database(URL)
    try:
        async with d.session() as s:
            await scope_all_orgs(s)
            q = select(AuditLog).where(AuditLog.action.like("cms.window.%")).order_by(AuditLog.id)
            rows = (await s.execute(q)).scalars().all()
            assert [(r.action, r.actor_sub, r.meta["name"]) for r in rows] == [
                ("cms.window.create", "bo", "General election"),
                ("cms.window.create", "bo", "Court case"),
                ("cms.window.delete", "bo", "Court case"),
            ]
    finally:
        await d.dispose()


async def test_on_change_hears_publishes_corrections_and_unpublishes(session, db, clock):
    seen = []

    async def on_change(s, item, event, info):
        seen.append((item.slug, event, info))

    svc = CmsService(session, clock=clock, on_change=on_change)
    item = await draft(svc)
    await to_approved(svc, item)
    await svc.publish(ORG, item.id, BO)
    await svc.save_version(ORG, item.id, "en", title="Pancakes v2", body=BODY, created_by="ann")
    await to_approved(svc, item)
    await svc.publish(ORG, item.id, BO, kind="correction", public_note="Fixed the flour amount.")
    await svc.unpublish(ORG, item.id, "legal asked", BO)
    assert seen == [
        ("pancakes", "published", {"version": 1, "correction": None}),
        ("pancakes", "published", {"version": 2, "correction": "correction"}),
        ("pancakes", "unpublished", {}),
    ]

    # scheduled publishing calls it too, from the job
    later = await draft(svc, "waffles")
    await to_approved(svc, later)
    await svc.schedule(ORG, later.id, clock.at, BO)
    await session.commit()
    reg = JobRegistry()
    register_jobs(reg, clock=clock, on_change=on_change)
    from tsp.jobs import enqueue

    async with db.session() as s:
        await enqueue(s, "cms.publish_due")
    await Worker(reg, db, poll_interval=0.01).run_once()
    assert seen[-1] == ("waffles", "published", {"version": 1, "correction": None})


async def test_a_failing_on_change_never_blocks_publishing(svc, session, clock):
    async def broken(s, item, event, info):
        raise RuntimeError("webhook store down")

    svc = CmsService(session, clock=clock, on_change=broken)
    item = await draft(svc)
    await to_approved(svc, item)
    done = await svc.publish(ORG, item.id, BO)
    assert done.state == "published"
    assert (await svc.get_published(ORG, "pancakes")).title == "Pancakes"


async def test_restoring_a_version_makes_a_new_draft_and_keeps_history(svc):
    item = await draft(svc, summary="Fluffy.")
    v1 = (await svc.versions(ORG, item.id))[0]
    await svc.save_version(ORG, item.id, "en", title="Pancakes, again", body=[], created_by="ann")
    await to_approved(svc, item)
    restored = await svc.restore_version(ORG, item.id, v1.id, ANN)
    assert (restored.number, restored.title, restored.body, restored.summary) == (
        3,
        "Pancakes",
        BODY,
        "Fluffy.",
    )
    assert restored.change_note == "Restored version 1" and restored.created_by == "ann"
    again = await svc.get(ORG, item.id)
    assert (
        again.state == "draft" and again.current_version_id == restored.id
    )  # approval covered other content
    assert [v.number for v in await svc.versions(ORG, item.id)] == [1, 2, 3]  # nothing is rewritten
    restored.body[0]["text"] = "changed"
    assert v1.body[0]["text"] == "Whisk the eggs."  # a copy, not shared
    log = (
        (await svc.s.execute(select(AuditLog).where(AuditLog.action == "cms.item.restore")))
        .scalars()
        .all()
    )
    assert len(log) == 1
    with pytest.raises(LookupError):
        await svc.restore_version(ORG, item.id, uuid.uuid4(), ANN)


async def test_restore_route_needs_an_editor(db):
    app = FastAPI()
    who = {"p": Principal(ORG, "ann", frozenset({"editor"}))}

    async def sess():
        d = Database(URL)
        try:
            async with d.session() as s:
                yield s
        finally:
            await d.dispose()

    app.include_router(build_router(lambda: who["p"], sess), prefix="/api")
    c = TestClient(app)
    iid = c.post("/api/cms/items", json={"type": "recipe", "slug": "scones"}).json()["id"]
    vid = c.post(
        f"/api/cms/items/{iid}/versions", json={"lang": "en", "title": "Scones", "body": BODY}
    ).json()["id"]
    got = c.post(f"/api/cms/items/{iid}/versions/{vid}/restore")
    assert got.status_code == 201 and got.json()["number"] == 2
    who["p"] = Principal(ORG, "zed", frozenset())
    assert c.post(f"/api/cms/items/{iid}/versions/{vid}/restore").status_code == 403
