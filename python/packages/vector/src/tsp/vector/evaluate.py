"""Retrieval quality: of the questions you can answer from your documents, how often and how high
does the right passage come back? Labels are document titles (chunk ids change whenever the chunk
size does) and, when a document is long, a piece of text the right passage must contain.

A question is ``{"question": ..., "expected": title or [titles], "expected_text": optional text or
[texts], "tags": optional [tags]}``. Without ``expected_text`` the ranking is of distinct documents;
with it, of chunks, and a chunk counts only when it is from an expected document (if given) and
contains one of the texts, ignoring case."""

from __future__ import annotations

import math
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

Search = Callable[[str, int], Awaitable[list[dict[str, Any]]]]  # (question, k) -> hits with "title"


@dataclass(frozen=True)
class Miss:
    """A question whose right answer was not in the top k: what it got instead."""

    question: str
    expected: tuple[str, ...]
    got: tuple[str, ...]  # titles of the top k, in order


@dataclass(frozen=True)
class Scores:
    questions: int
    recall_at_k: float  # share of questions whose expected passage is in the top k
    mrr: float  # mean of 1/rank of the expected passage (0 when absent)
    ndcg_at_k: float = 0.0  # rewards every expected passage found, higher up counting more
    misses: tuple[Miss, ...] = ()
    by_tag: Mapping[str, Scores] = field(default_factory=dict)

    def drop_from(self, baseline: Scores) -> float:
        """Largest fall in recall or MRR, in percentage points (negative when better)."""
        return max(baseline.recall_at_k - self.recall_at_k, baseline.mrr - self.mrr) * 100


def _as_list(v: Any) -> list[str]:
    return [] if v is None else [v] if isinstance(v, str) else list(v)


def _grade(hits: list[dict[str, Any]], q: Mapping[str, Any]) -> list[tuple[str, bool]]:
    """The ranking to score: ``(label, relevant)`` per document or per chunk."""
    titles, texts = (
        _as_list(q.get("expected")),
        [t.lower() for t in _as_list(q.get("expected_text"))],
    )
    if not texts:
        seen: list[str] = []
        for h in hits:
            if h["title"] not in seen:
                seen.append(h["title"])
        return [(t, t in titles) for t in seen]
    return [
        (
            h["title"],
            (not titles or h["title"] in titles)
            and any(t in str(h.get("content", "")).lower() for t in texts),
        )
        for h in hits
    ]


def _ndcg(relevant: list[bool], ideal: int) -> float:
    dcg = sum(1.0 / math.log2(i + 2) for i, r in enumerate(relevant) if r)
    best = sum(1.0 / math.log2(i + 2) for i in range(min(ideal, len(relevant) or ideal)))
    return dcg / best if best else 0.0


async def evaluate(search: Search, questions: list[dict[str, Any]], k: int = 5) -> Scores:
    rows: list[tuple[bool, float, float, tuple[str, ...], Miss | None]] = []
    for q in questions:
        graded = _grade(await search(q["question"], k), q)[:k]
        flags = [r for _, r in graded]
        found = any(flags)
        rr = 1.0 / (flags.index(True) + 1) if found else 0.0
        wanted = _as_list(q.get("expected_text")) or _as_list(q.get("expected"))
        miss = (
            None
            if found
            else Miss(
                q["question"], tuple(_as_list(q.get("expected"))), tuple(t for t, _ in graded)
            )
        )
        rows.append(
            (found, rr, _ndcg(flags, len(wanted) or 1), tuple(_as_list(q.get("tags"))), miss)
        )

    def summarise(sel: list[int]) -> Scores:
        n = len(sel) or 1
        return Scores(
            len(sel),
            sum(rows[i][0] for i in sel) / n,
            sum(rows[i][1] for i in sel) / n,
            sum(rows[i][2] for i in sel) / n,
            tuple(m for i in sel if (m := rows[i][4]) is not None),
        )

    tags = sorted({t for r in rows for t in r[3]})
    return Scores(
        **{
            **summarise(list(range(len(rows)))).__dict__,
            "by_tag": {t: summarise([i for i, r in enumerate(rows) if t in r[3]]) for t in tags},
        }
    )
