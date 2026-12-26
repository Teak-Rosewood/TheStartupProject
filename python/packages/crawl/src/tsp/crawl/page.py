from __future__ import annotations

import hashlib
from dataclasses import dataclass, field


import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol


@dataclass
class Page:
    url: str
    final_url: str
    status: int
    title: str | None
    markdown: str
    links: list[str]
    content_hash: str
    etag: str | None
    last_modified: str | None
    fetched_at: datetime
    content_type: str
    fetcher: str
    canonical_url: str | None = None
    tables: list[Any] = field(default_factory=list)  # ``Table`` objects found in the document


@dataclass
class NotModified:
    url: str
    etag: str | None = None
    last_modified: str | None = None


class Fetcher(Protocol):
    async def fetch(
        self, url: str, *, etag: str | None = None, last_modified: str | None = None
    ) -> Page | NotModified: ...


_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
_DATE = (
    rf"(?:\d{{1,2}}[ /.-]{_MONTH}[ /.,-]*\d{{2,4}}|{_MONTH}[ .]+\d{{1,2}}(?:st|nd|rd|th)?,?[ ]*\d{{2,4}}"
    r"|\d{4}-\d{2}-\d{2}|\d{1,2}[/.]\d{1,2}[/.]\d{2,4})(?:[ ,T]+\d{1,2}:\d{2}(?::\d{2})?\s*(?:[ap]m)?)?"
)
# A line that only says when the page was touched, who is reading it, or who owns it. Matching
# whole lines keeps a sentence that mentions a date ("The act came into force on 1 April 2020")
# in the text.
_VOLATILE = [
    re.compile(
        rf"^\W*(?:last\s+)?(?:updated|modified|published|posted|reviewed|revised)(?:\s+on)?\W*(?:{_DATE})?\W*$",
        re.I,
    ),
    re.compile(rf"^\W*(?:{_DATE})\W*$", re.I),
    re.compile(r"^\W*(?:©|\(c\)|copyright\b).*$", re.I),
    re.compile(r"^\W*[\d,]+\s+(?:views?|visits?|visitors?|reads?|shares?|comments?)\W*$", re.I),
    re.compile(r"^\W*(?:views?|visitors?|hits)\s*:?\s*[\d,]+\W*$", re.I),
    re.compile(r"^\W*(?:printed|retrieved|accessed|generated)\b.*\d.*$", re.I),
    re.compile(r"^\W*all rights reserved\W*$", re.I),
]
_INLINE_DATE = re.compile(
    rf"\b(?:last\s+)?(?:updated|modified|published|posted)\s*(?:on|:)?\s*{_DATE}", re.I
)


def stable_text(markdown: str) -> str:
    """The text that counts as the page's content: volatile lines (dates, counters, copyright,
    print stamps) removed, "updated on <date>" tails dropped, whitespace collapsed."""
    keep: list[str] = []
    for line in markdown.splitlines():
        line = _INLINE_DATE.sub("", line).strip()
        if line and not any(rx.match(line) for rx in _VOLATILE):
            keep.append(re.sub(r"\s+", " ", line))
    return "\n".join(keep)


def content_hash(markdown: str) -> str:
    """Hash of ``stable_text``: a changed date, view counter or footer is not a changed page."""
    return hashlib.sha256(stable_text(markdown).encode()).hexdigest()
