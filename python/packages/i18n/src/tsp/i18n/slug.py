"""URL slugs that keep the story's own script: Devanagari, Arabic, Hebrew and the rest stay as
they are (percent-encoded by the browser when needed), Latin loses its accents, and the marks
that are only decoration for a reader (Arabic vowel signs, bidi controls) are dropped so the same
headline always gives the same slug."""

from __future__ import annotations

import unicodedata
from collections.abc import Awaitable, Callable, Container

_LATIN_EXTRA = str.maketrans(
    {"ø": "o", "đ": "d", "ł": "l", "ı": "i", "æ": "ae", "œ": "oe", "þ": "th", "ð": "d", "ħ": "h"}
)
_ARABIC_DECORATION = {*range(0x064B, 0x0660), 0x0670, 0x0640}  # harakat, dagger alif, tatweel
_HEBREW_POINTS = {*range(0x0591, 0x05C8)}  # cantillation and niqqud
_VIRAMA = {0x094D, 0x09CD, 0x0A4D, 0x0ACD, 0x0B4D, 0x0BCD, 0x0C4D, 0x0CCD, 0x0D4D}


def _is_latin(ch: str) -> bool:
    return ch.isalpha() and unicodedata.name(ch, "").startswith("LATIN")


def slugify(text: str, max_len: int = 80, *, fallback: str = "") -> str:
    """A lowercase, hyphen-separated slug of at most ``max_len`` characters, or ``fallback`` when
    nothing usable is left (a headline of only punctuation or emoji).

    Letters and numbers of any script are kept (digits of every script become 0-9); everything
    else separates words. Accents on Latin letters are removed (``Café`` is ``cafe``, ``ß`` is
    ``ss``) but a mark that is part of an Indic or other script's letters stays with its letter, so
    ``बजट`` is not broken up. Words are cut at a word boundary where possible and never in the
    middle of a letter and its marks."""
    s = unicodedata.normalize("NFKC", text).casefold().translate(_LATIN_EXTRA)
    out: list[str] = []
    word = ""
    prev = ""
    for ch in unicodedata.normalize("NFKD", s) if _any_latin(s) else s:
        cp = ord(ch)
        cat = unicodedata.category(ch)
        if cat == "Cf" or cp in _ARABIC_DECORATION or cp in _HEBREW_POINTS:
            continue  # bidi marks, joiners, soft hyphen, vowel signs of Arabic and Hebrew
        if cat.startswith("M"):
            if word and not _is_latin(prev):
                word += ch
            continue  # a stray mark, or an accent on a Latin letter
        if cat == "Nd":
            word += str(unicodedata.digit(ch))
        elif cat[0] in "LN":
            word += ch.casefold()
        else:
            if word:
                out.append(word)
            word = ""
        prev = ch
    if word:
        out.append(word)
    slug = _cut([unicodedata.normalize("NFC", w) for w in out], max_len)
    return slug or fallback


def _any_latin(s: str) -> bool:
    return any(_is_latin(c) for c in s)


def _cut(words: list[str], max_len: int) -> str:
    slug = ""
    for w in words:
        nxt = f"{slug}-{w}" if slug else w
        if len(nxt) > max_len:
            if not slug:  # one long word: cut it, but never inside a letter and its marks
                cut = max_len
                while cut > 0 and (
                    unicodedata.category(w[cut]).startswith("M") or ord(w[cut - 1]) in _VIRAMA
                ):
                    cut -= 1
                return w[:cut] if cut else w[:max_len].rstrip("".join(map(chr, _VIRAMA)))
            break
        slug = nxt
    return slug


def dedupe(base: str, taken: Container[str], max_len: int = 80) -> str:
    """``base`` if it is free, else ``base-2``, ``base-3``... (the base is shortened to fit)."""
    if base not in taken:
        return base
    n = 2
    while True:
        tail = f"-{n}"
        cand = f"{base[: max(1, max_len - len(tail))]}{tail}"
        if cand not in taken:
            return cand
        n += 1


async def unique_slug(
    text: str,
    is_taken: Callable[[str], Awaitable[bool]],
    max_len: int = 80,
    *,
    fallback: str = "story",
) -> str:
    """``slugify`` then add ``-2``, ``-3``... until ``is_taken(slug)`` says the slug is free."""
    base = slugify(text, max_len, fallback=fallback)
    if not await is_taken(base):
        return base
    n = 2
    while True:
        tail = f"-{n}"
        cand = f"{base[: max(1, max_len - len(tail))]}{tail}"
        if not await is_taken(cand):
            return cand
        n += 1
