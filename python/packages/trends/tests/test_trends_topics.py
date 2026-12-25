"""Merging and splitting topics keeps their history."""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from test_trends_service import DAY, END, ORG, OTHER, api, make, seed_signal  # noqa: F401
from tsp.audit import AuditLog
from tsp.db import scope_all_orgs, scope_org
from tsp.trends import (
    CandidateRow,
    Conflict,
    NotFound,
    SignalRow,
    TopicChange,
    TopicRow,
    TrendsError,
)


async def topics(svc, db, org=ORG):
    async with db.session() as s:
        a = await svc.upsert_topic(s, org, "air-fryer", "Air fryer", ["air fryer"], langs=["en"])
        b = await svc.upsert_topic(
            s, org, "airfryer", "Airfryer", ["airfryer", "air-fryer"], regions=["IN"]
        )
    return a.id, b.id


async def test_a_merge_moves_signals_and_candidates_and_switches_the_sources_off(db, owner, web):
    svc = make(db, web)
    a, b = await topics(svc, db)
    await seed_signal(owner, ORG, a, "feed_volume", today=40)
    await seed_signal(owner, ORG, b, "feed_volume", today=40)
    before = {r.id for r in await svc.scan(ORG, DAY)}
    assert len(before) == 2  # two spiking topics that are really one story
    async with db.session() as s:
        change = await svc.merge_topics(
            s, ORG, ["air-fryer", "airfryer"], "fryers", "ed", label="Air fryers"
        )
        cid = change.id
    async with db.session() as s:
        await scope_org(s, ORG)
        got = {t.key: t for t in (await s.execute(select(TopicRow))).scalars()}
        assert got["fryers"].active and got["fryers"].label == "Air fryers"
        assert got["fryers"].keywords == ["air fryer", "airfryer", "air-fryer"]  # no duplicates
        assert got["fryers"].langs == ["en"] and got["fryers"].regions == ["IN"]
        assert not got["air-fryer"].active and not got["airfryer"].active  # kept, off
        sig = (await s.execute(select(SignalRow))).scalars().all()
        assert {r.topic_id for r in sig} == {got["fryers"].id}
        assert {r.attrs["from_topic"] for r in sig} == {"air-fryer", "airfryer"}
        assert {c.topic_id for c in (await s.execute(select(CandidateRow))).scalars()} == {
            got["fryers"].id
        }  # old picks still point somewhere that exists
        log = (await s.execute(select(TopicChange))).scalar_one()
        assert (log.id, log.kind, log.actor) == (cid, "merge", "ed")
        assert log.source_keys == ["air-fryer", "airfryer"] and log.target_keys == ["fryers"]
        assert log.moved_signals == 58 and log.moved_candidates == 2
        assert (await s.execute(select(AuditLog.action))).scalars().all() == [
            "trends.topics_merged"
        ]
    # the merged topic scores as one, from both histories added together
    now = {r.label: r for r in await svc.scan(ORG, DAY)}
    assert "Air fryers" in now


async def test_merging_into_an_existing_topic_and_the_refusals(db, owner, web):
    svc = make(db, web)
    await topics(svc, db)
    async with db.session() as s:
        await svc.upsert_topic(s, ORG, "ramen", "Ramen", ["ramen"])
        await svc.merge_topics(s, ORG, ["airfryer"], "air-fryer", "ed")
    async with db.session() as s:
        await scope_org(s, ORG)
        keep = (await s.execute(select(TopicRow).where(TopicRow.key == "air-fryer"))).scalar_one()
        assert keep.label == "Air fryer" and "airfryer" in keep.keywords
        with pytest.raises(Conflict, match="itself"):
            await svc.merge_topics(s, ORG, ["ramen"], "ramen", "ed")
        with pytest.raises(NotFound):
            await svc.merge_topics(s, ORG, ["nope"], "ramen", "ed")
        with pytest.raises(TrendsError):
            await svc.merge_topics(s, ORG, [], "ramen", "ed")
        with pytest.raises(NotFound):  # another organization's topic is not there to merge
            await svc.merge_topics(s, OTHER, ["ramen"], "x", "ed")


async def test_a_split_sends_history_to_the_part_whose_keyword_matched(db, owner, web):
    svc = make(db, web)
    async with db.session() as s:
        food = await svc.upsert_topic(s, ORG, "food", "Food", ["ramen", "pizza"], regions=["IN"])
    fid = food.id
    async with owner.session() as s:
        await scope_all_orgs(s)
        for n, q in enumerate(["Best RAMEN in Delhi", "pizza ovens", "ramen or pizza?", None]):
            s.add(
                SignalRow(
                    org_id=ORG, topic_id=fid, signal="feed_volume", region="",
                    at=END - timedelta(days=n), value=Decimal(5), attrs={"query": q} if q else {},
                )
            )  # fmt: skip
    async with db.session() as s:
        change = await svc.split_topic(
            s, ORG, "food", {"ramen": ("Ramen", ["ramen"]), "pizza": ("Pizza", ["pizza"])}, "ed"
        )
    assert change.moved_signals == 2 and change.details["moved"] == {"ramen": 1, "pizza": 1}
    async with db.session() as s:
        await scope_org(s, ORG)
        by_key = {t.key: t for t in (await s.execute(select(TopicRow))).scalars()}
        assert not by_key["food"].active and by_key["ramen"].regions == ["IN"]
        owners = {
            r.attrs.get("query"): r.topic_id for r in (await s.execute(select(SignalRow))).scalars()
        }
        assert owners["Best RAMEN in Delhi"] == by_key["ramen"].id
        assert owners["pizza ovens"] == by_key["pizza"].id
        assert owners["ramen or pizza?"] == by_key["food"].id  # ambiguous: stays with the original
        assert owners[None] == by_key["food"].id  # no text to match: stays
        sig = [r for r in (await s.execute(select(SignalRow))).scalars() if r.topic_id != fid]
        assert all(r.attrs["from_topic"] == "food" for r in sig)


async def test_split_keeps_the_original_when_asked_and_refuses_bad_input(db, owner, web):
    svc = make(db, web)
    async with db.session() as s:
        await svc.upsert_topic(s, ORG, "food", "Food", ["ramen", "pizza", "dal"])
        await svc.upsert_topic(s, ORG, "taken", "Taken", ["x"])
    async with db.session() as s:
        with pytest.raises(TrendsError, match="at least two"):
            await svc.split_topic(s, ORG, "food", {"ramen": ("Ramen", ["ramen"])}, "ed")
        with pytest.raises(Conflict, match="already exists"):
            await svc.split_topic(
                s, ORG, "food", {"taken": ("T", ["t"]), "pizza": ("Pizza", ["pizza"])}, "ed"
            )
        with pytest.raises(NotFound):
            await svc.split_topic(s, ORG, "nope", {"a": ("A", ["a"]), "b": ("B", ["b"])}, "ed")
    async with db.session() as s:
        await svc.split_topic(
            s, ORG, "food", {"ramen": ("Ramen", ["ramen"]), "pizza": ("Pizza", ["pizza"])},
            "ed", keep_original=True,
        )  # fmt: skip
    async with db.session() as s:
        await scope_org(s, ORG)
        food = (await s.execute(select(TopicRow).where(TopicRow.key == "food"))).scalar_one()
        assert food.active and food.keywords == ["dal"]  # only what the parts did not take


async def test_http_merge_split_and_history(api):  # noqa: F811
    base = f"/orgs/{ORG}/trends"
    merged = await api.post(
        f"{base}/topics/merge", json={"sources": ["air-fryer"], "into": "fryers", "label": "Fryers"}
    )
    assert merged.status_code == 200 and merged.json()["kind"] == "merge"
    assert merged.json()["moved_signals"] == 29 and merged.json()["actor"] == "ed"
    clash = await api.post(f"{base}/topics/merge", json={"sources": ["fryers"], "into": "fryers"})
    assert clash.status_code == 409 and clash.json()["detail"]["type"] == "conflict"
    missing = await api.post(f"{base}/topics/merge", json={"sources": ["zzz"], "into": "q"})
    assert missing.status_code == 404
    split = await api.post(
        f"{base}/topics/fryers/split",
        json={
            "parts": {
                "a": {"label": "A", "keywords": ["a"]},
                "b": {"label": "B", "keywords": ["b"]},
            }
        },
    )
    assert split.status_code == 200 and split.json()["target_keys"] == ["a", "b"]
    log = (await api.get(f"{base}/topic-changes")).json()
    assert [c["kind"] for c in log] == ["split", "merge"]
    assert (
        await api.post(f"{base}/topics/merge", json={"sources": [], "into": "x"})
    ).status_code == 422
    assert (await api.get("/orgs/other/trends/topic-changes")).status_code == 403
