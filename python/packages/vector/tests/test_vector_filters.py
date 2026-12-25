"""The filter language: validation, the Python reference, and both stores against it."""

from __future__ import annotations

import pytest
from test_store_contract import ORG_A, backend, item, load  # noqa: F401
from tsp.vector import FilterError, matches, validate_filter
from tsp.vector.filters import to_pg, to_s3
from vector_support import embed_text

DOCS: dict[str, dict[str, object]] = {
    "a": {"lang": "en", "year": 2019, "tier": "act", "binding": True},
    "b": {"lang": "en", "year": 2021, "tier": "rule"},
    "c": {"lang": "hi", "year": 2023, "tier": "act", "binding": False, "note": "x"},
    "d": {"lang": "fr", "year": "2024", "tier": "opinion"},  # a string year
    "e": {},
}
CASES = [
    ({"lang": "en"}, "ab"),
    ({"lang": "en", "tier": "act"}, "a"),
    ({"lang": {"$ne": "en"}}, "cd"),
    ({"year": {"$gte": 2020, "$lt": 2024}}, "bc"),
    ({"year": {"$gt": 2019}}, "bc"),  # the string "2024" is not a number
    ({"year": {"$lte": 2019}}, "a"),
    ({"year": {"$gt": "2020"}}, "d"),  # strings compare with strings
    ({"tier": {"$in": ["act", "opinion"]}}, "acd"),
    ({"tier": {"$nin": ["act"]}}, "bd"),
    ({"binding": True}, "a"),
    ({"binding": {"$ne": True}}, "c"),
    ({"note": {"$exists": True}}, "c"),
    ({"binding": {"$exists": False}}, "bde"),
    ({"$or": [{"lang": "hi"}, {"year": {"$lt": 2020}}]}, "ac"),
    ({"$and": [{"tier": "act"}, {"$or": [{"lang": "hi"}, {"lang": "fr"}]}]}, "c"),
    ({"lang": "en", "$or": [{"tier": "rule"}, {"binding": True}]}, "ab"),
    ({"year": 2021.0}, "b"),
    ({}, "abcde"),
]


@pytest.mark.parametrize(("flt", "want"), CASES)
def test_reference_semantics(flt, want) -> None:
    assert "".join(k for k, m in DOCS.items() if matches(flt, m)) == want


@pytest.mark.parametrize(
    "bad",
    [
        "x",
        [],
        {"$nor": []},
        {"a": {"$regex": "x"}},
        {"a": {}},
        {"a b": 1},
        {"a.b": 1},
        {"$and": []},
        {"$or": {}},
        {"a": {"$in": []}},
        {"a": {"$in": "x"}},
        {"a": {"$in": [[1]]}},
        {"a": {"$exists": 1}},
        {"a": {"$gt": True}},
        {"a": None},
        {"a": [1]},
        {"a": float("nan")},
        {"a": {"$in": list(range(101))}},
        {f"k{i}": 1 for i in range(51)},
        {"$and": [{"$and": [{"$and": [{"$and": [{"$and": [{"a": 1}]}]}]}]}]},
    ],
)
def test_bad_filters_are_refused(bad) -> None:
    with pytest.raises(FilterError):
        validate_filter(bad)


def test_translations_have_the_expected_shape() -> None:
    assert to_s3(None) is None and to_s3({}) is None
    assert to_s3({"a": 1}) == {"a": {"$eq": 1}}
    assert to_s3({"a": {"$ne": 1}}) == {"$and": [{"a": {"$exists": True}}, {"a": {"$ne": 1}}]}
    assert to_s3({"$or": [{"a": 1}, {"b": {"$gt": 2}}]}) == {
        "$or": [{"a": {"$eq": 1}}, {"b": {"$gt": 2}}]
    }
    sql, params = to_pg({"a": {"$in": [1, 2]}, "b": "x"})
    assert sql.startswith(" AND ") and set(params) == {"f0", "f1"}
    assert to_pg(None) == ("", {})
    for evil in ("a'; DROP TABLE x; --", "a b", "$a"):
        with pytest.raises(FilterError):
            to_pg({evil: 1})


async def test_both_stores_agree_with_the_reference(backend) -> None:  # noqa: F811
    store, ensure = backend
    await ensure(ORG_A, "col1", "doc1")
    items = [
        item("doc1", i, f"the cat number {key}", meta=meta)
        for i, (key, meta) in enumerate(DOCS.items())
    ]
    await store.upsert(ORG_A, "col1", items)
    names = {f"doc1-{i}-m1": key for i, key in enumerate(DOCS)}
    for flt, want in CASES:
        hits = await store.query(ORG_A, "col1", embed_text("cat"), 10, flt)
        assert "".join(sorted(names[h["id"]] for h in hits)) == want, flt
