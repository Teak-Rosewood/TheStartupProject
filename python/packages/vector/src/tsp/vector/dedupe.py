"""Near-duplicate detection with MinHash, so the same text re-posted with small changes (a reprinted
press release, a page with a new date in the footer) is not indexed and paid for twice.

A document becomes a set of overlapping word shingles; ``signature`` keeps the smallest hash of that
set under 128 hash functions. The share of positions two signatures agree on estimates the Jaccard
similarity of the two documents. ``LshIndex`` finds candidates without comparing every pair.
Pure Python and deterministic; no dependencies.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from collections.abc import Iterable

PERMUTATIONS = 128
BANDS = 32  # 32 bands of 4 rows: pairs at 0.8 similarity share a band with ~99.9% probability
_ROWS = PERMUTATIONS // BANDS
_PRIME = (1 << 61) - 1
_MASK = (1 << 64) - 1
_WORD = re.compile(r"\w+", re.UNICODE)


def _coefficients() -> list[tuple[int, int]]:
    out = []
    for i in range(PERMUTATIONS):
        d = hashlib.blake2b(f"minhash-{i}".encode(), digest_size=16).digest()
        out.append((int.from_bytes(d[:8], "big") % (_PRIME - 1) + 1, int.from_bytes(d[8:], "big")))
    return out


_COEFFS = _coefficients()


def shingles(text: str, size: int = 5) -> set[int]:
    """Hashes of every run of ``size`` consecutive words (case-insensitive; a short text gives one)."""
    words = [w.lower() for w in _WORD.findall(text)]
    if not words:
        return set()
    runs = [" ".join(words[i : i + size]) for i in range(max(1, len(words) - size + 1))]
    return {
        int.from_bytes(hashlib.blake2b(r.encode(), digest_size=8).digest(), "big") for r in runs
    }


def signature(text: str) -> str:
    """The MinHash signature of ``text`` as a hex string (empty for text with no words)."""
    sh = shingles(text)
    if not sh:
        return ""
    mins = [min((a * h + b) % _PRIME for h in sh) for a, b in _COEFFS]
    return "".join(f"{m & _MASK:016x}" for m in mins)


def _parts(sig: str) -> list[str]:
    return [sig[i : i + 16] for i in range(0, len(sig), 16)]


def similarity(a: str, b: str) -> float:
    """Estimated Jaccard similarity of the two texts the signatures came from (0 when either is empty)."""
    if not a or not b or len(a) != len(b):
        return 0.0
    pa, pb = _parts(a), _parts(b)
    return sum(x == y for x, y in zip(pa, pb, strict=True)) / len(pa)


class LshIndex:
    """Banded index over signatures: ``query`` returns the ids whose similarity is at least the
    threshold, most similar first."""

    def __init__(self, items: Iterable[tuple[str, str]] = ()) -> None:
        self._sigs: dict[str, str] = {}
        self._bands: dict[tuple[int, str], set[str]] = defaultdict(set)
        for key, sig in items:
            self.add(key, sig)

    def add(self, key: str, sig: str) -> None:
        if not sig:
            return
        self._sigs[key] = sig
        for i, band in enumerate(self._band_keys(sig)):
            self._bands[(i, band)].add(key)

    @staticmethod
    def _band_keys(sig: str) -> list[str]:
        parts = _parts(sig)
        return ["".join(parts[i : i + _ROWS]) for i in range(0, len(parts), _ROWS)]

    def query(
        self, sig: str, threshold: float, exclude: str | None = None
    ) -> list[tuple[str, float]]:
        if not sig:
            return []
        found: set[str] = set()
        for i, band in enumerate(self._band_keys(sig)):
            found |= self._bands.get((i, band), set())
        scored = [(k, similarity(sig, self._sigs[k])) for k in found if k != exclude]
        return sorted(((k, s) for k, s in scored if s >= threshold), key=lambda t: (-t[1], t[0]))
