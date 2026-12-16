"""Language handling for full-text search. Postgres has no Hindi stemmer, so Hindi uses the
``simple`` configuration after normalising the spelling variants people actually type."""

from __future__ import annotations

import re

# U+0958..U+095F are precomposed consonant+nukta letters; map them to the plain consonant.
_PRECOMPOSED = str.maketrans(
    "\u0958\u0959\u095a\u095b\u095c\u095d\u095e\u095f",
    "\u0915\u0916\u0917\u091c\u0921\u0922\u092b\u092f",
)
_NUKTA = "़"
_JOINERS = re.compile("[‌‍]")  # zero-width non-joiner / joiner
_CHANDRABINDU = "ँ"
_ANUSVARA = "ं"
_DEVANAGARI = re.compile("[ऀ-ॿ]")
_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)


def normalize_devanagari(text: str) -> str:
    """Make spelling variants of the same word compare equal: nukta (with or without precomposed
    letters), zero-width joiners, and chandrabindu versus anusvara. Mirrors the SQL function
    ``tsp_norm_devanagari`` the search index uses."""
    text = _JOINERS.sub("", text)
    text = text.translate(_PRECOMPOSED).replace(_NUKTA, "")
    return text.replace(_CHANDRABINDU, _ANUSVARA)


def detect_lang(text: str) -> str:
    """``hi`` when Devanagari makes up a third or more of the letters, else ``en``. A script check,
    not a language identifier: Marathi and Nepali, also Devanagari, are indexed as Hindi (``simple``)."""
    letters = _LETTER.findall(text)
    if not letters:
        return "en"
    return "hi" if len(_DEVANAGARI.findall(text)) / len(letters) >= 0.34 else "en"


# Postgres has no Hindi stop-word list, and a full-text query matches only passages holding every
# word, so "पनीर की कीमत क्या है" would need "क्या" and "है" in the passage too. These common
# function words are left out of Hindi queries (not of the index).
HINDI_STOPWORDS = frozenset(
    normalize_devanagari(w)
    for w in """
    है हैं था थी थे हो होता होती होते होगा होगी होंगे क्या की का के को में से पर और या भी तो ही
    यह वह ये वो इस उस इन उन कि जो कैसे कैसा कैसी कब कहाँ कहां क्यों कौन कितना कितने कितनी नहीं न
    एक रहा रही रहे गया गई गए लिए साथ बहुत सब कुछ अपना अपनी अपने
    """.split()
)


def hindi_query_text(text: str) -> str:
    """``text`` without :data:`HINDI_STOPWORDS`, for a Hindi full-text query. Returns the text
    unchanged when nothing would be left."""
    words = [
        w for w in text.split() if normalize_devanagari(w.strip("?!.,।")) not in HINDI_STOPWORDS
    ]
    return " ".join(words) if words else text
