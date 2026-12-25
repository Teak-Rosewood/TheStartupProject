from __future__ import annotations

import json

import httpx
import pytest
from tsp.vector import (
    CrossEncoderReranker,
    HttpCrossEncoder,
    OverlapCrossEncoder,
    RerankError,
    hybrid_search,
)
from tsp.vector.store import Hit


def hit(i: str, text: str) -> Hit:
    return {"id": i, "document_id": "d", "score": 0.5, "content": text, "metadata": {}}


HITS = [hit("a", "weather today"), hit("b", "refund policy"), hit("c", "annual refund policy")]


class Fixed:
    def __init__(self, scores=None, error=None):
        self.scores, self.error, self.seen = scores, error, None

    async def score(self, query, passages):
        self.seen = (query, list(passages))
        if self.error:
            raise self.error
        return self.scores


async def test_reranker_sorts_by_score_and_keeps_ties_in_fused_order() -> None:
    enc = Fixed([0.1, 0.9, 0.9])
    out = await CrossEncoderReranker(enc)("refund", HITS)
    assert [h["id"] for h in out] == ["b", "c", "a"]
    assert [h["score"] for h in out] == [0.9, 0.9, 0.1]
    assert enc.seen == ("refund", ["weather today", "refund policy", "annual refund policy"])


async def test_top_n_min_score_and_empty_input() -> None:
    enc = Fixed([0.1, 0.9, 0.5])
    assert [h["id"] for h in await CrossEncoderReranker(enc, top_n=1)("q", HITS)] == ["b"]
    assert [h["id"] for h in await CrossEncoderReranker(enc, min_score=0.5)("q", HITS)] == [
        "b",
        "c",
    ]
    assert await CrossEncoderReranker(enc)("q", []) == []


async def test_failures_fall_back_to_the_fused_order_unless_asked_to_raise() -> None:
    boom = Fixed(error=RerankError("down"))
    assert await CrossEncoderReranker(boom)("q", HITS) == HITS
    with pytest.raises(RerankError):
        await CrossEncoderReranker(boom, fail_open=False)("q", HITS)
    short = Fixed([1.0])  # wrong number of scores
    assert await CrossEncoderReranker(short)("q", HITS) == HITS
    with pytest.raises(RerankError, match="1 scores for 3"):
        await CrossEncoderReranker(short, fail_open=False)("q", HITS)


async def test_overlap_encoder_is_deterministic() -> None:
    enc = OverlapCrossEncoder()
    assert await enc.score("annual refund", ["refund", "annual refund policy", "x"]) == [
        0.5,
        1.0,
        0.0,
    ]
    assert await enc.score("  ", ["a"]) == [0.0]


def http_encoder(handler) -> HttpCrossEncoder:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return HttpCrossEncoder("http://rerank.test/rerank", api_key="k", client=client)


async def test_http_encoder_reads_both_common_answer_shapes() -> None:
    seen = {}

    def tei(request: httpx.Request) -> httpx.Response:  # text-embeddings-inference: a bare list
        seen["body"], seen["auth"] = json.loads(request.content), request.headers["authorization"]
        return httpx.Response(
            200,
            json=[
                {"index": 2, "score": 0.9},
                {"index": 0, "score": 0.1},
                {"index": 1, "score": 0.4},
            ],
        )

    assert await http_encoder(tei).score("q", ["x", "y", "z"]) == [0.1, 0.4, 0.9]
    assert seen["body"] == {"query": "q", "texts": ["x", "y", "z"]} and seen["auth"] == "Bearer k"

    def hosted(request: httpx.Request) -> httpx.Response:  # a wrapper with relevance_score
        assert json.loads(request.content)["documents"] == ["x", "y"]
        return httpx.Response(
            200,
            json={
                "results": [
                    {"index": 1, "relevance_score": 0.7},
                    {"index": 0, "relevance_score": 0.2},
                ]
            },
        )

    enc = HttpCrossEncoder(
        "http://r.test",
        documents_key="documents",
        client=httpx.AsyncClient(transport=httpx.MockTransport(hosted)),
    )
    assert await enc.score("q", ["x", "y"]) == [0.2, 0.7]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, text="no"),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={"oops": 1}),
        httpx.Response(200, json=[{"index": 0, "score": 1}]),  # missing a score
        httpx.Response(200, json=[{"index": 5, "score": 1}, {"index": 1, "score": 1}]),
        httpx.Response(200, json=[{"score": 1}, {"index": 1, "score": 1}]),
    ],
)
async def test_http_encoder_raises_rerank_error_on_bad_answers(response) -> None:
    with pytest.raises(RerankError):
        await http_encoder(lambda r: response).score("q", ["x", "y"])


class FakeStore:
    async def query(self, *args):
        return HITS


async def test_plugs_into_hybrid_search() -> None:
    out = await hybrid_search(
        FakeStore(),
        "o",
        "c",
        "annual refund policy",
        [0.0],
        k=2,
        rerank=CrossEncoderReranker(OverlapCrossEncoder()),
    )
    assert [h["id"] for h in out] == ["c", "b"]
