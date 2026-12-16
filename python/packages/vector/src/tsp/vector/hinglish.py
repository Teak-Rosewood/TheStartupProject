"""Hindi typed in Latin letters (Hinglish). Full-text search reads "chunav ke nateeje" as English
words and misses passages written in Devanagari, so a model writes the query in Devanagari and
that text is searched as well. Only queries that look like Hinglish reach the model."""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from .lang import detect_lang

log = logging.getLogger("tsp.vector.hinglish")

# Common Hindi function words in their usual Latin spellings. One of them in a Latin-script query
# is enough to try a rewrite; the list leaves out spellings that are also everyday English words.
HINGLISH_WORDS = frozenset(
    """
    hai hain hoga hogi honge tha thi the kya kyun kyon kyu kaise kaisa kaisi kab kahan kahaan kaun
    kitna kitne kitni nahi nahin nhi mein mai aur ya ka ki ke ko se bhi raha rahi rahe wala wali
    wale kar karna karne karo kiya kiye liye chahiye sakta sakte sakti hota hoti hote abhi aaj kal
    yeh ye woh wo kuch bahut sab apna apni apne hum tum aap unka unki unke iska iski iske uska uski
    uske jab tab agar lekin magar sirf sabse wahan yahan
    """.split()
)
_WORD = re.compile(r"[a-z]+")
_DEVANAGARI = re.compile("[ऀ-ॿ]")

PROMPT = (
    "The user's text is a search query. If it is Hindi written in Latin letters (Hinglish), "
    "write the same query in Hindi in Devanagari script, keeping names, numbers and English "
    "technical terms as they are. If it is not Hindi, reply with exactly NONE. Reply with only "
    "the query or NONE, on one line, with nothing else."
)


def looks_hinglish(text: str) -> bool:
    """True for a Latin-script query with at least one common Hindi word. A cheap check, so that
    ordinary English searches never cost a model call; it will miss some Hinglish and pass a few
    English queries, which the model then answers with NONE."""
    if _DEVANAGARI.search(text):
        return False
    return any(w in HINGLISH_WORDS for w in _WORD.findall(text.lower()))


@dataclass(frozen=True)
class QueryRewrite:
    """Extra full-text queries for one search, and what producing them cost (for metering)."""

    texts: list[str] = field(default_factory=list)
    model: str | None = None
    units_in: int = 0
    units_out: int = 0


RewriteQuery = Callable[[str], Awaitable[QueryRewrite | None]]


def hinglish_rewriter(client: Any, model: str = "auto", *, max_tokens: int = 120) -> RewriteQuery:
    """A ``VectorService(rewrite_query=...)`` hook. ``client``: a ``tsp.ai`` ``LLMClient``. The
    model's answer is used only as search text, and only when it is mostly Devanagari and of a
    sensible length; anything else (NONE, an error, a refusal) leaves the search as typed."""

    async def rewrite(query: str) -> QueryRewrite | None:
        if not looks_hinglish(query):
            return None
        try:
            resp = await client.chat.create(
                model=model,
                messages=[
                    {"role": "system", "content": PROMPT},
                    {"role": "user", "content": query},
                ],
                max_tokens=max_tokens,
                temperature=0,
            )
        except Exception:
            log.warning("Hinglish rewrite failed; searching the query as typed", exc_info=True)
            return None
        out = "".join(c.message.content or "" for c in resp.choices).strip()
        usage = getattr(resp, "usage", None)
        cost = QueryRewrite(
            model=getattr(resp, "model", None) or model,
            units_in=getattr(usage, "prompt_tokens", 0) or 0,
            units_out=getattr(usage, "completion_tokens", 0) or 0,
        )
        lines = [x.strip() for x in out.splitlines() if x.strip()]
        line = lines[0] if len(lines) == 1 else ""
        if not line or len(line) > 4 * len(query) + 40 or detect_lang(line) != "hi":
            return cost  # charged, but nothing to add
        return QueryRewrite([line], cost.model, cost.units_in, cost.units_out)

    return rewrite
