"""Translation memory: a segment that was already translated is not sent to the model again.

``TranslationMemory.wrap`` turns a ``Translator`` into one that first looks each text up, by its
exact text (whitespace and Unicode normalized) and then sentence by sentence, and only sends what is
new. Only translations that obeyed the glossary are kept, and an entry that no longer obeys the
current glossary is ignored and replaced. Memory is per organization."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Mapping
from typing import TYPE_CHECKING

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.db import rescope_org

from .models import TmEntry

if TYPE_CHECKING:
    from .service import Translator

# A sentence ends at . ! ? or the Devanagari danda and Arabic question mark, plus the space after.
_SENTENCE = re.compile(r"(?<=[.!?\u0964\u061f])\s+")


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


def segment_hash(text: str) -> str:
    return hashlib.sha256(normalize(text).encode()).hexdigest()


def missing_terms(source: str, translation: str, glossary: Mapping[str, str]) -> list[str]:
    """The glossary source terms found in ``source`` whose required target term is absent from
    ``translation``, compared case-insensitively on NFC text so a Devanagari or accented term
    matches however it was typed. An empty list means the translation obeys the glossary."""
    s, t = (
        unicodedata.normalize("NFC", source).casefold(),
        unicodedata.normalize("NFC", translation).casefold(),
    )
    return [
        term
        for term, target in glossary.items()
        if unicodedata.normalize("NFC", term).casefold() in s
        and unicodedata.normalize("NFC", target).casefold() not in t
    ]


def sentences(text: str) -> list[str]:
    return [p for p in _SENTENCE.split(text.strip()) if p]


class TranslationMemory:
    def __init__(
        self, session: AsyncSession, org_id: str, glossary: Mapping[str, str] | None = None
    ):
        self.s, self.org_id, self.glossary = session, org_id, dict(glossary or {})
        self.hits = self.misses = 0  # counted per segment, for logging and tests

    async def lookup(self, text: str, src: str, tgt: str) -> str | None:
        await rescope_org(self.s, self.org_id)
        row = await self.s.get(TmEntry, (self.org_id, src, tgt, segment_hash(text)))
        if row is None:
            return None
        if missing_terms(text, row.target, self.glossary):
            return None  # the glossary changed since: translate it again
        row.uses += 1
        return row.target

    async def store(self, text: str, target: str, src: str, tgt: str) -> None:
        if missing_terms(text, target, self.glossary):
            return
        await rescope_org(self.s, self.org_id)
        stmt = insert(TmEntry).values(
            org_id=self.org_id,
            src_lang=src,
            tgt_lang=tgt,
            src_hash=segment_hash(text),
            source=normalize(text),
            target=target,
            uses=0,
        )
        await self.s.execute(
            stmt.on_conflict_do_update(
                index_elements=["org_id", "src_lang", "tgt_lang", "src_hash"],
                set_={"target": target, "updated_at": stmt.excluded.updated_at},
            )
        )

    async def forget(self, src: str, tgt: str | None = None) -> int:
        """Drop remembered translations from ``src`` (to ``tgt`` only, if given); returns how many."""
        await rescope_org(self.s, self.org_id)
        q = delete(TmEntry).where(TmEntry.org_id == self.org_id, TmEntry.src_lang == src)
        if tgt is not None:
            q = q.where(TmEntry.tgt_lang == tgt)
        return int((await self.s.execute(q)).rowcount or 0)  # type: ignore[attr-defined]

    def wrap(self, translate: Translator) -> Translator:
        """A ``Translator`` that reuses what is remembered. A text with several sentences where
        some are known sends only the unknown sentences; one with none known goes whole, so the
        model keeps its context."""

        async def run(text: str, target: str, source: str) -> tuple[str, list[str]]:
            if not text.strip():
                return await translate(text, target, source)
            whole = await self.lookup(text, source, target)
            if whole is not None:
                self.hits += 1
                return whole, []
            parts = sentences(text)
            known = [await self.lookup(p, source, target) for p in parts] if len(parts) > 1 else []
            if not any(k is not None for k in known):
                self.misses += 1
                out, missed = await translate(text, target, source)
                if not missed:
                    await self.store(text, out, source, target)
                return out, missed
            pieces: list[str] = []
            missed_all: list[str] = []
            for part, k in zip(parts, known, strict=True):
                if k is not None:
                    self.hits += 1
                    pieces.append(k)
                    continue
                self.misses += 1
                out, missed = await translate(part, target, source)
                if not missed:
                    await self.store(part, out, source, target)
                missed_all.extend(m for m in missed if m not in missed_all)
                pieces.append(out)
            joined = " ".join(pieces)
            if not missed_all:
                await self.store(text, joined, source, target)
            return joined, missed_all

        return run


__all__ = ["TranslationMemory", "missing_terms", "normalize", "segment_hash", "sentences"]
