"""Alias normalisation shared by writes and lookups."""

from __future__ import annotations

import re
import unicodedata

_SPACES = re.compile(r"\s+")


def normalise(text: str) -> str:
    """Lowercase, strip accents, collapse whitespace: ``"  Café  Müller "`` -> ``"cafe muller"``.

    Accents are removed only from Latin, Greek and Cyrillic letters. In scripts such as Devanagari the
    combining marks are vowel signs, so they stay.
    """
    out: list[str] = []
    base_is_alphabetic = False
    for c in unicodedata.normalize("NFKD", text.casefold()):
        if unicodedata.category(c) == "Mn":
            if not base_is_alphabetic:
                out.append(c)
            continue
        base_is_alphabetic = unicodedata.name(c, "").startswith(("LATIN", "GREEK", "CYRILLIC"))
        out.append(c)
    return _SPACES.sub(" ", unicodedata.normalize("NFC", "".join(out))).strip()


_CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j",
    "झ": "jh", "ञ": "n", "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t",
    "थ": "th", "द": "d", "ध": "dh", "न": "n", "प": "p", "फ": "f", "ब": "b", "भ": "bh",
    "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh", "ष": "sh", "स": "s",
    "ह": "h", "ळ": "l", "क़": "q", "ख़": "kh", "ग़": "g", "ज़": "z", "ड़": "r", "ढ़": "rh",
    "फ़": "f",
}  # fmt: skip
_VOWELS = {
    "अ": "a", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ऋ": "ri", "ए": "e",
    "ऐ": "ai", "ओ": "o", "औ": "au", "ऑ": "o",
}  # fmt: skip
_MATRAS = {
    "ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "ri", "े": "e", "ै": "ai",
    "ो": "o", "ौ": "au", "ॉ": "o", "ॅ": "e",
}  # fmt: skip
_VIRAMA, _NUKTA = "\u094d", "\u093c"


def romanise(text: str) -> str:
    """Rough Latin spelling of Devanagari, for matching names across scripts.

    Long and short vowels are not told apart (मोदी -> ``modi``), the inherent vowel is dropped at the
    end of a word (नरेंद्र -> ``narendr``) and anusvara becomes ``n``. It is not a transliteration
    standard: both sides of a comparison go through it, and trigram matching absorbs the rest.
    Text without Devanagari comes back unchanged.
    """
    s = unicodedata.normalize("NFC", text)
    if not any("\u0900" <= c <= "\u097f" for c in s):
        return text
    # Decomposed nukta forms (क + ़) are folded to the plain consonant.
    s = s.replace(_NUKTA, "")
    out: list[str] = []
    for i, c in enumerate(s):
        nxt = s[i + 1] if i + 1 < len(s) else ""
        if c in _CONSONANTS:
            out.append(_CONSONANTS[c])
            if nxt != _VIRAMA and nxt not in _MATRAS and nxt:
                if "\u0900" <= nxt <= "\u097f" and nxt not in "।॥":
                    out.append("a")
        elif c in _VOWELS:
            out.append(_VOWELS[c])
        elif c in _MATRAS:
            out.append(_MATRAS[c])
        elif c in "ंँ":
            out.append("n")
        elif c == "ः":
            out.append("h")
        elif c == _VIRAMA or c in "।॥":
            continue
        else:
            out.append(c)
    return "".join(out)
