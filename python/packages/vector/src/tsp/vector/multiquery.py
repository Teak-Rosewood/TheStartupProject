"""Multi-query retrieval: a model (or a fake) rewrites the question a few ways, every version is
searched, and the rankings are fused with reciprocal-rank fusion. Helps when the asker and the
document use different words. The extra queries cost one chat call, which the service meters."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

MAX_VARIANTS = 5
MAX_LEN_FACTOR = 4

PROMPT = (
    "Rewrite the user's search query in {n} different ways that mean the same thing, using other "
    "words a document might use. Keep names, numbers and legal terms. Reply with one rewrite per "
    "line and nothing else."
)


@dataclass(frozen=True)
class Expansion:
    """More queries for one search, and what producing them cost (for metering)."""

    queries: list[str] = field(default_factory=list)
    model: str | None = None
    units_in: int = 0
    units_out: int = 0


ExpandQuery = Callable[[str], Awaitable[Expansion | None]]


def clean_variants(query: str, lines: list[str], limit: int = 3) -> list[str]:
    """Keep non-empty, distinct, reasonably short lines that are not the query itself."""
    seen = {query.strip().lower()}
    out: list[str] = []
    for line in lines:
        text = line.strip().lstrip("-*0123456789.) ").strip()
        key = text.lower()
        if not text or key in seen or len(text) > MAX_LEN_FACTOR * len(query) + 60:
            continue
        seen.add(key)
        out.append(text)
        if len(out) >= min(limit, MAX_VARIANTS):
            break
    return out


def fake_expander(table: Mapping[str, list[str]], *, limit: int = 3) -> ExpandQuery:
    """Offline stand-in: rewrites come from a table, keyed by the query in lower case."""

    async def expand(query: str) -> Expansion | None:
        found = table.get(query.strip().lower())
        return Expansion(clean_variants(query, list(found), limit)) if found else None

    return expand


def llm_expander(
    client: Any, model: str = "auto", *, n: int = 3, max_tokens: int = 200
) -> ExpandQuery:
    """A ``VectorService(expand_query=...)`` hook. ``client``: a ``tsp.ai`` ``LLMClient``. An error
    or an empty answer leaves the search as typed."""
    n = max(1, min(n, MAX_VARIANTS))

    async def expand(query: str) -> Expansion | None:
        try:
            resp = await client.chat.create(
                model=model,
                messages=[
                    {"role": "system", "content": PROMPT.format(n=n)},
                    {"role": "user", "content": query},
                ],
                max_tokens=max_tokens,
                temperature=0.3,
            )
        except Exception:
            log.warning("query expansion failed; searching the query as typed", exc_info=True)
            return None
        out = "".join(c.message.content or "" for c in resp.choices)
        usage = getattr(resp, "usage", None)
        return Expansion(
            clean_variants(query, out.splitlines(), n),
            getattr(resp, "model", None) or model,
            getattr(usage, "prompt_tokens", 0) or 0,
            getattr(usage, "completion_tokens", 0) or 0,
        )

    return expand
