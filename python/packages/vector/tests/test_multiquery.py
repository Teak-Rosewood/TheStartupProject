from types import SimpleNamespace

from sqlalchemy import select
from test_vector_service import ORG, as_app_role, as_org, make  # noqa: F401
from tsp.metering import UsageRecord
from tsp.vector import Expansion, fake_expander, llm_expander
from tsp.vector.evaluate import evaluate
from tsp.vector.multiquery import clean_variants

DOCS = {
    "Cats": "The feline sat on the rug and purred loudly.",
    "Garden": "Tomatoes need sun and water every day.",
    "Law": "The statute repeals the earlier act.",
}


async def setup(db, embedder, **kw):
    svc = make(db, embedder, **kw)
    async with db.session() as s:
        await svc.create_collection(s, ORG, "kb")
        ids = [
            (await svc.add_document(s, ORG, "kb", text_=body, title=title)).id
            for title, body in DOCS.items()
        ]
    for i in ids:
        await svc.ingest(i)
    return svc


def search_fn(svc, db):
    async def search(q, k):
        async with db.session() as s:
            return await svc.search(s, ORG, "kb", q, k=k)

    return search


QUESTIONS = [{"question": "kitten water", "expected": "Cats"}]


async def test_expansion_finds_what_the_plain_query_misses(db, embedder):
    plain = await setup(db, embedder)
    before = await evaluate(search_fn(plain, db), QUESTIONS, k=1)
    expand = fake_expander({"kitten water": ["feline rug purred", "feline purred loudly"]})
    svc = make(db, embedder, expand_query=expand)
    after = await evaluate(search_fn(svc, db), QUESTIONS, k=1)
    assert before.recall_at_k == 0.0
    assert after.recall_at_k == 1.0 and after.mrr == 1.0


async def test_expansion_cost_is_metered(db, embedder):
    async def expand(q):
        return Expansion(["feline sat on the rug"], "chat-1", 30, 12)

    svc = await setup(db, embedder, expand_query=expand)
    await search_fn(svc, db)("kitten water", 3)
    async with as_org(db) as s:
        rows = (await s.execute(select(UsageRecord))).scalars().all()
    chat = [r for r in rows if r.kind == "ai.chat"]
    assert len(chat) == 1 and chat[0].meta.get("purpose") == "query_expand"
    assert (chat[0].units_in, chat[0].units_out, chat[0].model) == (30, 12, "chat-1")


async def test_a_failing_expander_leaves_the_search_unchanged(db, embedder):
    async def broken(q):
        raise RuntimeError("model down")

    svc = await setup(db, embedder, expand_query=broken)
    hits = await search_fn(svc, db)("tomatoes water", 3)
    assert hits and hits[0]["title"] == "Garden"


def test_clean_variants_drops_repeats_the_query_and_list_marks():
    out = clean_variants(
        "cat mat", ["1. cat mat", "- feline rug", "feline rug", "", "x" * 500, "kitten on a mat"], 5
    )
    assert out == ["feline rug", "kitten on a mat"]


async def test_llm_expander_reads_lines_and_usage_and_survives_errors():
    seen = {}

    class Chat:
        async def create(self, **kw):
            seen.update(kw)
            msg = SimpleNamespace(
                message=SimpleNamespace(content="a one\n- b two\nc three\nd four")
            )
            return SimpleNamespace(
                choices=[msg],
                model="m",
                usage=SimpleNamespace(prompt_tokens=9, completion_tokens=4),
            )

    ex = await llm_expander(SimpleNamespace(chat=Chat()), n=2)("query")
    assert ex.queries == ["a one", "b two"] and (ex.units_in, ex.units_out) == (9, 4)
    assert "2 different" in seen["messages"][0]["content"]

    class Broken:
        async def create(self, **kw):
            raise OSError("down")

    assert await llm_expander(SimpleNamespace(chat=Broken()))("query") is None
