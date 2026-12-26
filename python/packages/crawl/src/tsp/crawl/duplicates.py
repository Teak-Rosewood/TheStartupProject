"""Decide which URLs are the same page. ``identity_key`` folds the variants that never change
content (tracking parameters, trailing slash, ``index.html``, ``www.``, http vs https), and
``resolve_duplicates`` groups fetched pages by ``rel=canonical``, declared mirrors and identical
content, naming the one to keep."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

from .page import Page
from .urls import normalise, try_normalise

_INDEX = re.compile(r"/(?:index|default|home)\.(?:html?|php|aspx?)$", re.I)
MIN_TEXT = 200  # shorter pages are not grouped by content: short notices repeat by accident


def identity_key(url: str, mirrors: Mapping[str, str] | None = None) -> str:
    """A key that is equal for URLs that serve the same page. Not a fetchable URL.

    ``mirrors`` maps a mirror host to its main host (``{"old.example.org": "example.org"}``)."""
    p = urlsplit(normalise(url))
    host = p.hostname or ""
    host = host.removeprefix("www.")
    host = (mirrors or {}).get(host, host)
    path = _INDEX.sub("/", p.path)
    if len(path) > 1:
        path = path.rstrip("/")
    return urlunsplit(("", host, path, p.query, "")).removeprefix("//")


@dataclass(frozen=True)
class DuplicateGroup:
    keep: Page
    others: list[Page]
    reason: str  # "canonical", "same address" or "same content"


def _rank(page: Page) -> tuple[int, int, int, str]:
    """Lower is better: https, no query, shorter, then alphabetical so the choice is stable."""
    p = urlsplit(page.final_url)
    return (p.scheme != "https", bool(p.query), len(page.final_url), page.final_url)


def _declared(page: Page, mirrors: Mapping[str, str] | None) -> str:
    """The identity a page claims: its ``rel=canonical`` when that is on its own host or on a
    declared mirror pair, else its own address."""
    own = identity_key(page.final_url, mirrors)
    if page.canonical_url:
        cand = try_normalise(page.canonical_url, page.final_url)
        if cand:
            key = identity_key(cand, mirrors)
            same_host = key.split("/", 1)[0] == own.split("/", 1)[0]
            if same_host:
                return key
    return own


def resolve_duplicates(
    pages: Sequence[Page], mirrors: Mapping[str, str] | None = None
) -> list[DuplicateGroup]:
    """Groups of two or more pages that are one page. Pages in no group are unique."""
    by_id: dict[str, list[Page]] = {}
    for page in pages:
        by_id.setdefault(_declared(page, mirrors), []).append(page)
    groups: list[DuplicateGroup] = []
    singles: list[Page] = []
    for key, members in by_id.items():
        if len(members) == 1:
            singles.append(members[0])
            continue
        own = [p for p in members if identity_key(p.final_url, mirrors) == key]
        best = min(own or members, key=_rank)
        moved = any(identity_key(p.final_url, mirrors) != key for p in members)
        reason = "canonical" if moved else "same address"
        groups.append(DuplicateGroup(best, [p for p in members if p is not best], reason))
    by_hash: dict[str, list[Page]] = {}
    for page in singles:
        if len(page.markdown) >= MIN_TEXT:
            by_hash.setdefault(page.content_hash, []).append(page)
    for members in by_hash.values():
        if len(members) > 1:
            best = min(members, key=_rank)
            groups.append(
                DuplicateGroup(best, [p for p in members if p is not best], "same content")
            )
    return sorted(groups, key=lambda g: g.keep.final_url)
