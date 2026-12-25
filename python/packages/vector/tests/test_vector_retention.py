from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from test_vector_service import ORG, as_app_role, as_org, make  # noqa: F401
from tsp.audit import Actor, AuditLog
from tsp.vector import BadRequest, Document, VectorConfig, apply_retention, delete_matching
from vector_support import DIMS

WHO = Actor("ops", "operator")


async def corpus(db, embedder, **kw):
    svc = make(db, embedder, **kw)
    async with db.session() as s:
        await svc.create_collection(s, ORG, "kb")
        await svc.create_collection(s, "org2", "kb")
        made = {}
        for org, title, body, meta in [
            (ORG, "old", "Old policy text about tomatoes.", {"year": "2020", "team": "a"}),
            (ORG, "new", "Fresh policy text about herons.", {"year": "2026", "team": "a"}),
            (ORG, "other", "Another note about gardens.", {"year": "2020", "team": "b"}),
            ("org2", "theirs", "Their policy text about tomatoes.", {"year": "2020", "team": "a"}),
        ]:
            d = await svc.add_document(s, org, "kb", text_=body, title=title, metadata=meta)
            made[title] = d.id
    for i in made.values():
        await svc.ingest(i)
    return svc, made


async def age(db, doc_id, days):
    async with as_org(db) as s:
        await s.execute(
            text("UPDATE vector_documents SET created_at = :t WHERE id = :i"),
            {"t": datetime.now(UTC) - timedelta(days=days), "i": doc_id},
        )


async def titles(db, org=ORG):
    async with as_org(db, org) as s:
        return sorted(d.title for d in (await s.execute(select(Document))).scalars())


async def chunks(db, org=ORG):
    async with as_org(db, org) as s:
        return (await s.execute(text("select count(*) from vector_chunks"))).scalar_one()


async def test_dry_run_lists_matches_and_changes_nothing(db, embedder):
    svc, made = await corpus(db, embedder)
    async with db.session() as s:
        out = await delete_matching(
            svc, s, ORG, "kb", meta={"year": "2020"}, actor=WHO, reason="cleanup"
        )
    assert (out.matched, out.deleted, out.dry_run) == (2, 0, True)
    assert set(out.document_ids) == {made["old"], made["other"]}
    assert await titles(db) == ["new", "old", "other"]


async def test_apply_deletes_documents_and_vectors_and_audits(db, embedder):
    svc, made = await corpus(db, embedder)
    before = await chunks(db)
    async with db.session() as s:
        out = await delete_matching(
            svc,
            s,
            ORG,
            "kb",
            meta={"year": "2020", "team": "a"},
            actor=WHO,
            reason="superseded",
            dry_run=False,
        )
    assert out.deleted == 1 and await titles(db) == ["new", "other"]
    assert await chunks(db) < before
    async with as_org(db) as s:
        row = (await s.execute(select(AuditLog))).scalars().all()[-1]
    assert row.action == "vector.documents_deleted" and row.actor_sub == "ops"
    assert row.meta["count"] == 1 and row.meta["document_ids"] == [made["old"]]
    assert row.meta["reason"] == "superseded"


async def test_another_organizations_documents_are_never_touched(db, embedder):
    svc, _ = await corpus(db, embedder)
    async with db.session() as s:
        await delete_matching(
            svc, s, ORG, "kb", meta={"team": "a"}, actor=WHO, reason="x", dry_run=False
        )
    assert await titles(db, "org2") == ["theirs"]
    async with db.session() as s:
        out = await delete_matching(
            svc, s, "org2", "kb", status="ready", actor=WHO, reason="x", dry_run=False
        )
    assert out.deleted == 1 and await titles(db) == ["other"]


async def test_guards_empty_filter_missing_reason_and_cap(db, embedder):
    svc, _ = await corpus(db, embedder)
    async with db.session() as s:
        with pytest.raises(BadRequest, match="condition"):
            await delete_matching(svc, s, ORG, "kb", actor=WHO, reason="x", dry_run=False)
        with pytest.raises(BadRequest, match="reason"):
            await delete_matching(svc, s, ORG, "kb", status="ready", actor=WHO, reason=" ")
        with pytest.raises(BadRequest, match="max_documents"):
            await delete_matching(
                svc,
                s,
                ORG,
                "kb",
                status="ready",
                actor=WHO,
                reason="x",
                max_documents=2,
                dry_run=False,
            )
    assert await titles(db) == ["new", "old", "other"]


async def test_retention_deletes_only_what_is_past_it(db, embedder):
    svc, made = await corpus(db, embedder)
    await age(db, made["old"], 40)
    await age(db, made["other"], 10)
    async with db.session() as s:
        assert await apply_retention(svc, s, ORG, "kb", actor=WHO) is None  # nothing configured
        dry = await apply_retention(svc, s, ORG, "kb", days=30, actor=WHO)
        assert dry is not None and dry.matched == 1 and await titles(db) == ["new", "old", "other"]
        done = await apply_retention(svc, s, ORG, "kb", days=30, actor=WHO, dry_run=False)
    assert done is not None and done.deleted == 1 and await titles(db) == ["new", "other"]


async def test_configured_retention_is_per_collection(db, embedder):
    svc, made = await corpus(db, embedder)
    svc.config = VectorConfig(dims=DIMS, embed_model="m1", retention_days={"kb": 5})
    await age(db, made["other"], 10)
    async with db.session() as s:
        done = await apply_retention(svc, s, ORG, "kb", actor=WHO, dry_run=False)
    assert done is not None and done.deleted == 1
    assert await titles(db) == ["new", "old"]
