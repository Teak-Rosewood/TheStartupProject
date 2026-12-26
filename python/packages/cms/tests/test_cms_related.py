"""Related stories: topics, embeddings, pins, and how they combine."""

from datetime import timedelta

import pytest
from cms_support import ORG, OTHER, URL
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from tsp.audit import Actor, AuditLog
from tsp.cms import CmsService, Principal, Related, RelatedError, build_related_router
from tsp.db import Database, rescope_all_orgs

ANN, BO = Actor("ann", "editor"), Actor("bo", "reviewer")
BODY = [{"type": "paragraph", "text": "text"}]


async def publish(svc, clock, slug, title, topics=(), summary="", org=ORG, live=True):
    clock.at += timedelta(hours=1)
    item = await svc.create(org, "article", slug, "ann")
    await svc.save_version(
        org, item.id, "en", title=title, summary=summary, body=BODY, created_by="ann"
    )
    if topics:
        await svc.set_topics(org, item.id, list(topics), ANN)
    if live:
        await svc.submit(org, item.id, ANN)
        await svc.approve(org, item.id, BO)
        await svc.publish(org, item.id, BO)
    return await svc.get(org, item.id)


class Embedder:
    """Words are dimensions: two texts are close when they share words."""

    VOCAB = ["budget", "tax", "school", "meals", "cricket", "match"]

    def __init__(self):
        self.calls = []

    async def __call__(self, texts):
        self.calls.append(list(texts))
        return [[float(t.lower().count(w)) for w in self.VOCAB] for t in texts]


@pytest.fixture
def svc(session, clock):
    return CmsService(session, clock=clock)


async def test_topics_alone_rank_by_overlap_and_drop_weak_matches(svc, session, clock):
    me = await publish(svc, clock, "me", "Me", ["a", "b", "c"])
    await publish(svc, clock, "two", "Two", ["a", "b"])
    await publish(svc, clock, "one", "One", ["a", "x", "y", "z"])
    await publish(svc, clock, "none", "None", ["q"])
    await publish(svc, clock, "draft", "Draft", ["a", "b", "c"], live=False)
    await publish(svc, clock, "theirs", "Theirs", ["a", "b", "c"], org=OTHER)
    got = await Related(min_score=0.1).suggest(session, me, limit=10)
    assert [s.item.slug for s in got] == [
        "two",
        "one",
    ]  # 2/3 then 1/6; no overlap, drafts and other orgs out
    assert got[0].shared_topics == ("a", "b") and got[0].similarity is None and not got[0].pinned
    assert [s.item.slug for s in await Related(min_score=0.5).suggest(session, me)] == ["two"]
    assert await Related().suggest(session, await publish(svc, clock, "lonely", "L")) == []


async def test_embeddings_find_stories_with_no_shared_topic(svc, session, clock):
    emb = Embedder()
    me = await publish(svc, clock, "me", "School meals budget", summary="meals in school")
    await publish(svc, clock, "near", "Free meals at school", summary="budget for meals")
    await publish(svc, clock, "far", "Cricket match report", summary="the match")
    got = await Related(embed=emb, min_score=0.2).suggest(session, me, limit=5)
    assert [s.item.slug for s in got] == ["near"]
    assert got[0].similarity is not None and got[0].similarity > 0.5 and got[0].shared_topics == ()
    again = await Related(embed=emb).suggest(session, me)
    assert len(emb.calls) == 1 + 1  # each Related keeps its own vectors; a second one embeds again
    assert again  # silence


async def test_vectors_are_kept_between_calls_and_topics_add_to_meaning(svc, session, clock):
    emb = Embedder()
    rel = Related(embed=emb, min_score=0.2)
    me = await publish(svc, clock, "me", "Budget tax", ["economy"])
    await publish(svc, clock, "same-words", "Budget tax tax", ["other"])
    await publish(svc, clock, "same-topic", "Cricket match", ["economy"])
    await publish(svc, clock, "both", "Budget tax", ["economy"])
    got = await rel.suggest(session, me, limit=5)
    assert got[0].item.slug == "both" and got[0].score > got[1].score  # topic and meaning together
    assert {s.item.slug for s in got} == {"both", "same-words", "same-topic"}
    n = len(emb.calls[0])
    await rel.suggest(session, me)
    assert len(emb.calls) == 1 and n == 4  # the second call embedded nothing new


async def test_a_bad_embedder_is_an_error(svc, session, clock):
    async def short(texts):
        return [[1.0]]

    me = await publish(svc, clock, "me", "Me")
    await publish(svc, clock, "other", "Other")
    with pytest.raises(RelatedError, match="wrong number"):
        await Related(embed=short).suggest(session, me)


async def test_pins_come_first_in_order_and_unpublished_pins_stay_hidden(svc, session, clock):
    rel = Related(min_score=0.1)
    me = await publish(svc, clock, "me", "Me", ["a"])
    await publish(svc, clock, "close", "Close", ["a"])
    far = await publish(svc, clock, "far", "Far", ["z"])
    other = await publish(svc, clock, "other", "Other", ["y"])
    draft = await publish(svc, clock, "draft", "Draft", live=False)
    assert await rel.set_pins(session, ORG, me.id, [far.id, other.id, draft.id], ANN) == [
        far.id,
        other.id,
        draft.id,
    ]
    got = await rel.suggest(session, me, limit=5)
    assert [(s.item.slug, s.pinned) for s in got] == [
        ("far", True),
        ("other", True),
        ("close", False),
    ]
    assert (await rel.suggest(session, me, limit=2))[1].item.slug == "other"
    await rel.set_pins(session, ORG, me.id, [other.id, far.id], ANN)  # reorder and drop one
    assert [s.item.slug for s in await rel.suggest(session, me, limit=2)] == ["other", "far"]
    await rel.set_pins(session, ORG, me.id, [], ANN)
    assert [s.item.slug for s in await rel.suggest(session, me)] == ["close"]
    await rescope_all_orgs(session)
    acts = (
        (
            await session.execute(
                select(AuditLog.action).where(AuditLog.action == "cms.item.related_pins")
            )
        )
        .scalars()
        .all()
    )
    assert len(acts) == 3  # one per change
    await rel.set_pins(session, ORG, me.id, [], ANN)
    assert (
        len(
            (
                await session.execute(
                    select(AuditLog).where(AuditLog.action == "cms.item.related_pins")
                )
            )
            .scalars()
            .all()
        )
        == 3
    )


async def test_pin_rules(svc, session, clock):
    rel = Related()
    me = await publish(svc, clock, "me", "Me")
    a = await publish(svc, clock, "a", "A")
    foreign = await publish(svc, clock, "f", "F", org=OTHER)
    with pytest.raises(RelatedError, match="itself"):
        await rel.set_pins(session, ORG, me.id, [me.id], ANN)
    with pytest.raises(RelatedError, match="no such story"):
        await rel.set_pins(session, ORG, me.id, [foreign.id], ANN)  # another organization's story
    with pytest.raises(LookupError):
        await rel.set_pins(session, OTHER, me.id, [], ANN)
    many = [await publish(svc, clock, f"m{i}", f"M{i}") for i in range(7)]
    with pytest.raises(RelatedError, match="at most 6"):
        await rel.set_pins(session, ORG, me.id, [m.id for m in many], ANN)
    assert await rel.set_pins(session, ORG, me.id, [a.id, a.id], ANN) == [a.id]  # repeats collapse
    assert await rel.pinned_count(session, ORG) == 1 and await rel.pinned_count(session, OTHER) == 0


async def test_deleting_a_story_removes_its_pins(svc, session, clock):
    rel = Related()
    me, a = await publish(svc, clock, "me", "Me"), await publish(svc, clock, "a", "A")
    await rel.set_pins(session, ORG, me.id, [a.id], ANN)
    await session.execute(text("DELETE FROM cms_items WHERE id = :i"), {"i": a.id})
    assert await rel.pins(session, me) == []


async def test_the_service_and_public_route_use_the_suggester(db, session, clock):
    rel = Related(min_score=0.1)
    svc = CmsService(session, clock=clock, related=rel)
    me = await publish(svc, clock, "me", "Me", ["a"])
    pinned = await publish(svc, clock, "pinned", "Pinned", ["zzz"])
    await publish(svc, clock, "close", "Close", ["a"])
    await rel.set_pins(session, ORG, me.id, [pinned.id], ANN)
    assert [i.slug for i, _ in await svc.related(me, limit=3)] == ["pinned", "close"]
    assert [i.slug for i, _ in await CmsService(session, clock=clock).related(me)] == [
        "close"
    ]  # as before


def client(who, related):
    app = FastAPI()

    async def sess():
        d = Database(URL)
        try:
            async with d.session() as s:
                yield s
        finally:
            await d.dispose()

    app.include_router(build_related_router(lambda: who["p"], sess, related))
    return TestClient(app)


async def test_the_routes(db, session, clock):
    svc = CmsService(session, clock=clock)
    me = await publish(svc, clock, "me", "Me", ["a"])
    a = await publish(svc, clock, "a", "Alpha", ["a"])
    b = await publish(svc, clock, "b", "Beta", ["q"])
    await session.commit()
    who = {"p": Principal(ORG, "ann", frozenset({"editor"}))}
    c = client(who, Related(min_score=0.1))
    got = c.get(f"/cms/items/{me.id}/related").json()
    assert got["pins"] == [] and [(s["slug"], s["pinned"]) for s in got["suggestions"]] == [
        ("a", False)
    ]
    assert (
        got["suggestions"][0]["shared_topics"] == ["a"]
        and got["suggestions"][0]["title"] == "Alpha"
    )
    put = c.put(f"/cms/items/{me.id}/related/pins", json={"item_ids": [str(b.id)]})
    assert put.status_code == 200 and put.json()["pins"] == [str(b.id)]
    assert [(s["slug"], s["pinned"]) for s in put.json()["suggestions"]] == [
        ("b", True),
        ("a", False),
    ]
    assert (
        c.put(f"/cms/items/{me.id}/related/pins", json={"item_ids": [str(me.id)]}).status_code
        == 422
    )
    assert (
        c.put(
            "/cms/items/00000000-0000-0000-0000-000000000000/related/pins", json={"item_ids": []}
        ).status_code
        == 404
    )
    who["p"] = Principal(ORG, "bo", frozenset({"reviewer"}))
    assert c.get(f"/cms/items/{me.id}/related").status_code == 200
    assert c.put(f"/cms/items/{me.id}/related/pins", json={"item_ids": []}).status_code == 403
    who["p"] = Principal(ORG, "x", frozenset())
    assert c.get(f"/cms/items/{me.id}/related").status_code == 403
    who["p"] = Principal(OTHER, "ann", frozenset({"editor"}))
    assert c.get(f"/cms/items/{me.id}/related").status_code == 404
    assert a  # silence
