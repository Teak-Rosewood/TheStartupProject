import pytest
from test_vector_service import ORG, as_app_role, make  # noqa: F401
from tsp.vector import VectorConfig, Weights
from tsp.vector.search import rrf
from vector_support import DIMS


def hit(i):
    return {"id": i, "document_id": "d", "score": 0.0, "content": i, "metadata": {}}


def test_weighted_fusion_and_ranks():
    a, b = [hit("x"), hit("y")], [hit("y"), hit("z")]
    ranks: dict = {}
    plain = rrf([a, b], ranks=ranks)
    assert [h["id"] for h in plain][0] == "y"  # in both lists
    assert ranks["y"] == [2, 1] and ranks["z"] == [None, 2]
    heavy_a = rrf([a, b], weights=[1, 0])
    assert [h["id"] for h in heavy_a][:2] == ["x", "y"]
    assert rrf([a, b], weights=[0, 1])[0]["id"] == "y"


def test_weights_are_validated():
    with pytest.raises(ValueError):
        Weights(vector=-1)
    with pytest.raises(ValueError):
        Weights(vector=0, text=0)


DOCS = {
    "Words": "tomato tomato tomato harvest calendar",
    "Meaning": "gardening notes about growing vegetables",
}


async def setup(db, embedder, **cfg):
    svc = make(db, embedder)
    svc.config = VectorConfig(dims=DIMS, embed_model="m1", **cfg)
    async with db.session() as s:
        await svc.create_collection(s, ORG, "kb")
        ids = [(await svc.add_document(s, ORG, "kb", text_=t, title=n)).id for n, t in DOCS.items()]
    for i in ids:
        await svc.ingest(i)
    return svc


async def test_explain_shows_both_ranks_and_the_weights(db, embedder):
    svc = await setup(db, embedder)
    async with db.session() as s:
        hits = await svc.search(s, ORG, "kb", "tomato harvest", explain=True)
        plain = await svc.search(s, ORG, "kb", "tomato harvest")
    top = hits[0]["explain"]
    assert hits[0]["title"] == "Words" and top["vector_rank"] == 1 and top["text_rank"] == 1
    assert top["weights"] == {"vector": 1.0, "text": 1.0}
    assert all("explain" not in h for h in plain)


async def test_collection_weights_change_the_order_they_are_given_for(db, embedder):
    svc = await setup(db, embedder, search_weights={"kb": Weights(vector=0.0, text=1.0)})
    async with db.session() as s:
        hits = await svc.search(s, ORG, "kb", "growing vegetables", explain=True)
    assert hits[0]["explain"]["weights"] == {"vector": 0.0, "text": 1.0}
    assert hits[0]["title"] == "Meaning"  # only the words count, and only this document has them
