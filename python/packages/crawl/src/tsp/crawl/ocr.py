"""Reading scanned PDFs: tell when a converted PDF has almost no text, and hand it to an OCR engine.

A scanned PDF is a stack of page images; the converter finds no text layer and returns a few stray
characters (page numbers, a stamp). ``text_density`` measures characters per page, ``looks_scanned``
applies a threshold, and ``PdfFetcher(ocr=engine)`` then runs the engine and uses its text when it
has clearly more. An engine is anything with ``async read(pdf_bytes, languages) -> str``; this module
ships ``FakeOcr`` for tests, and a real engine (``ocrmypdf``, Tesseract, a cloud OCR) is a small
class in your own code.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Protocol

MIN_CHARS_PER_PAGE = 200  # a text page has well over a thousand; a scanned one has a stamp or two
_PAGE = re.compile(rb"/Type\s*/Page(?![s\w])")
_COUNT = re.compile(rb"/Type\s*/Pages\b[^>]*?/Count\s+(\d+)", re.S)


class OcrEngine(Protocol):
    async def read(self, pdf: bytes, languages: list[str]) -> str:
        """The text of the PDF's pages (Markdown or plain), pages in order."""
        ...


def count_pdf_pages(data: bytes) -> int:
    """Pages in a PDF, counted from its page objects (or its page tree's ``/Count`` when the pages
    sit in compressed object streams). At least 1; a rough number for a damaged file."""
    direct = len(_PAGE.findall(data))
    counts = [int(m) for m in _COUNT.findall(data)]
    return max(1, direct, max(counts, default=0))


def text_density(text: str, pages: int) -> float:
    """Characters of real text (letters and digits) per page."""
    return len(re.findall(r"\w", text)) / max(1, pages)


def looks_scanned(text: str, pages: int, min_chars_per_page: int = MIN_CHARS_PER_PAGE) -> bool:
    return text_density(text, pages) < min_chars_per_page


class FakeOcr:
    """A stand-in engine for tests: returns the text registered for the PDF's bytes (or a default)."""

    def __init__(self, texts: Mapping[bytes, str] | None = None, default: str = "") -> None:
        self.texts, self.default = dict(texts or {}), default
        self.calls: list[tuple[bytes, list[str]]] = []

    async def read(self, pdf: bytes, languages: list[str]) -> str:
        self.calls.append((pdf, list(languages)))
        return self.texts.get(pdf, self.default)
