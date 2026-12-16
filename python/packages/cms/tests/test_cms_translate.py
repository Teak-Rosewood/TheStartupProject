import pytest
from cms_support import ORG, OTHER, URL
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from tsp.audit import Actor, AuditLog
from tsp.cms import CmsError, CmsService, Principal, Version, build_router
from tsp.db import Database

ANN = Actor("ann", "editor")
BODY = [
    {"type": "paragraph", "text": "Whisk the Foo eggs."},
    {"type": "image", "src": "/pan.jpg", "caption": "A hot pan", "ai_image": "i1"},
    {"type": "list", "items": ["Flour", "Milk", 3]},
    {"type": "divider"},
]


async def fake(text, target, source):
    """Tags each string with the languages and reports the glossary term "Foo" as missed."""
    return f"[{source}>{target}] {text}", ["Foo"] if "Foo" in text else []


@pytest.fixture
def svc(session, clock):
    return CmsService(session, clock=clock)


async def draft(svc, **kw):
    item = await svc.create(ORG, "recipe", "pancakes", "ann")
    args = dict(title="Pancakes", body=BODY, summary="Fluffy", created_by="ann") | kw
    await svc.save_version(ORG, item.id, "en", **args)
    return item


async def test_draft_translation_translates_text_and_keeps_the_rest(svc, session):
    item = await draft(svc, disclosures=[{"type": "methodology", "text": "We tested it."}])
    v, missed = await svc.draft_translation(ORG, item.id, "hi", fake, actor=ANN)
    assert v.lang == "hi" and v.author_kind == "ai" and v.created_by == "ann"
    assert v.title == "[en>hi] Pancakes" and v.summary == "[en>hi] Fluffy"
    assert v.body == [
        {"type": "paragraph", "text": "[en>hi] Whisk the Foo eggs."},
        {"type": "image", "src": "/pan.jpg", "caption": "[en>hi] A hot pan", "ai_image": "i1"},
        {"type": "list", "items": ["[en>hi] Flour", "[en>hi] Milk", 3]},
        {"type": "divider"},
    ]
    assert [d["type"] for d in v.disclosures] == ["methodology", "ai_assistance"]
    assert missed == ["Foo"]
    assert v.change_note == "Machine translation of version 1 (en); glossary terms not used: Foo"
    variants = await svc.variants(item.id)
    assert variants["hi"].state == "draft" and variants["hi"].version_id == v.id
    assert (await session.get(Version, variants["en"].version_id)).title == "Pancakes"
    log = (
        await session.execute(
            select(AuditLog).where(AuditLog.action == "cms.item.variant_translated")
        )
    ).scalar_one()
    assert log.meta["lang"] == "hi" and log.meta["version"] == str(v.id)


async def test_disclosures_use_the_target_language_wording(svc):
    await svc.set_disclosure_template(ORG, "ai_assistance", "hi", "एआई की मदद से लिखा गया।")
    item = await draft(
        svc,
        disclosures=[
            {"type": "ai_assistance", "text": "old"},
            {"type": "sponsor", "text": "Paid for by Foo"},
        ],
    )
    v, missed = await svc.draft_translation(ORG, item.id, "hi", fake)
    assert v.disclosures == [
        {"type": "sponsor", "text": "[en>hi] Paid for by Foo"},  # no template: translated
        {"type": "ai_assistance", "text": "एआई की मदद से लिखा गया।"},
    ]
    assert missed == ["Foo"] and v.created_by is None


async def test_draft_translation_retranslates_the_latest_primary_version(svc):
    item = await draft(svc)
    await svc.save_version(ORG, item.id, "en", title="Crepes", body=[], created_by="ann")
    v, missed = await svc.draft_translation(ORG, item.id, "fr", fake)
    assert v.title == "[en>fr] Crepes" and v.body == [] and missed == []
    assert v.change_note == "Machine translation of version 2 (en)"


async def test_draft_translation_refuses_the_primary_and_an_empty_item(svc):
    item = await draft(svc)
    with pytest.raises(CmsError, match="primary language"):
        await svc.draft_translation(ORG, item.id, "en", fake)
    empty = await svc.create(ORG, "recipe", "empty", "ann")
    with pytest.raises(CmsError, match="no version"):
        await svc.draft_translation(ORG, empty.id, "hi", fake)


def client(translate):
    app = FastAPI()
    who = {"p": Principal(ORG, "ann", frozenset({"editor"}))}

    async def sess():
        d = Database(URL)
        try:
            async with d.session() as s:
                yield s
        finally:
            await d.dispose()

    app.include_router(build_router(lambda: who["p"], sess, translate=translate), prefix="/api")
    return TestClient(app), who


async def test_translate_route_drafts_a_language_for_editors(db):
    c, who = client(fake)
    iid = c.post("/api/cms/items", json={"type": "recipe", "slug": "dosa"}).json()["id"]
    c.post(f"/api/cms/items/{iid}/versions", json={"lang": "en", "title": "Dosa", "body": BODY})
    r = c.post(f"/api/cms/items/{iid}/variants/hi/translate")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["missing_terms"] == ["Foo"]
    assert out["variant"] == {"lang": "hi", "state": "draft", "version_id": out["version_id"]}
    got = c.get(f"/api/cms/items/{iid}/versions/{out['version_id']}").json()
    assert got["title"] == "[en>hi] Dosa"
    assert c.post(f"/api/cms/items/{iid}/variants/en/translate").status_code == 409

    who["p"] = Principal(ORG, "x", frozenset({"reviewer"}))
    assert c.post(f"/api/cms/items/{iid}/variants/hi/translate").status_code == 403
    who["p"] = Principal(OTHER, "zed", frozenset({"editor"}))
    assert c.post(f"/api/cms/items/{iid}/variants/hi/translate").status_code == 404


async def test_translate_route_is_absent_without_a_translator(db):
    c, _ = client(None)
    iid = c.post("/api/cms/items", json={"type": "recipe", "slug": "dosa"}).json()["id"]
    r = c.post(f"/api/cms/items/{iid}/variants/hi/translate")
    assert r.status_code == 404 and "not set up" in r.text


async def test_image_alt_text_and_ai_labels_are_translated(svc):
    pic = {"type": "image", "src": "/a.png", "alt": "A pan", "ai_image": "i1", "ai_label": "AI art"}
    item = await draft(svc, body=[pic])
    v, _ = await svc.draft_translation(ORG, item.id, "hi", fake)
    assert v.body == [{**pic, "alt": "[en>hi] A pan", "ai_label": "[en>hi] AI art"}]
