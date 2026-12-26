from sqlalchemy import select
from test_vector_service import ORG, as_app_role, as_org, make  # noqa: F401
from tsp.metering import UsageRecord
from tsp.vector import VectorConfig
from vector_support import DIMS

SHARED = "The cat sat on the mat and purred."
OTHER = "Tomatoes need sun and water every day."


async def add(svc, db, org, collection, text_, title):
    async with db.session() as s:
        if not any(c.name == collection for c in await svc.collections(s, org)):
            await svc.create_collection(s, org, collection)
        doc = await svc.add_document(s, org, collection, text_=text_, title=title)
    await svc.ingest(doc.id)
    return doc.id


async def usage(db, org=ORG):
    async with as_org(db, org) as s:
        rows = (
            await s.execute(select(UsageRecord).where(UsageRecord.kind == "ai.embed"))
        ).scalars()
        return [
            (r.units_in, r.meta.get("reused_chunks")) for r in rows if r.meta.get("document_id")
        ]


async def test_a_passage_already_stored_is_not_embedded_again(db, embedder):
    svc = make(db, embedder)
    await add(svc, db, ORG, "a", SHARED, "one")
    await add(svc, db, ORG, "b", SHARED + " ", "two")  # other document, same passage
    assert len(embedder.calls) == 1  # the second document had nothing new to embed
    first, second = await usage(db)
    assert first[1] == 0 and second == (0, 1)  # billed nothing, one passage reused


async def test_only_new_passages_are_sent_and_billed(db, embedder):
    svc = make(
        db,
        embedder,
    )
    await add(svc, db, ORG, "a", SHARED, "one")
    await add(svc, db, ORG, "a", SHARED + "\n\n" + OTHER, "two")
    assert [c[0] for c in embedder.calls] == [1, 1]  # one passage each time, never the repeat
    assert embedder.calls[1][2] == "document"


async def test_cache_never_crosses_organizations_and_can_be_switched_off(db, embedder):
    svc = make(db, embedder)
    await add(svc, db, ORG, "a", SHARED, "one")
    await add(svc, db, "org2", "a", SHARED, "theirs")
    assert len(embedder.calls) == 2  # org2 pays for its own copy
    off = make(db, embedder)
    off.config = VectorConfig(dims=DIMS, embed_model="m1", embedding_cache=False)
    await add(off, db, ORG, "c", SHARED, "three")
    assert len(embedder.calls) == 3


async def test_a_reindexed_document_reuses_its_unchanged_passages(db, embedder):
    svc = make(db, embedder)
    doc_id = await add(svc, db, ORG, "a", SHARED, "one")
    async with as_org(db) as s:
        from tsp.vector import Document

        (await s.get(Document, doc_id)).status = "pending"
    await svc.ingest(doc_id)
    assert len(embedder.calls) == 1
