"""A link checker for published stories.

``LinkChecker.check_item`` reads the links in a published story's body (``href``, ``src``, ``url``
and ``link`` fields, ``[text](url)`` and bare ``http(s)://`` addresses in any text) and records
what became of each one in ``cms_link_checks``:

- **Internal links** (a path such as ``/en/pancakes``, or an address on your own site) are checked
  against the CMS: the story must exist and be published, in that language when the path names one.
  Pages that are not stories (``/about``) are accepted when ``known_paths(path)`` says so; without
  it they are reported broken.
- **External links** are fetched by the ``fetcher`` you give: ``async (url) -> status code``, or
  ``None`` when it could not connect. Tests use a fake; ``http_fetcher(guard)`` is a real one.
  Each address is fetched once per run however many stories use it.

States: ``ok`` (2xx or 3xx), ``broken`` (the page is gone: 404, 410, other 4xx), ``restricted``
(401, 403, 429: a site that keeps robots out, which says nothing about readers),
``unreachable`` (no answer, or a 5xx, which may pass). ``broken`` and ``unreachable`` are what an
editor has to look at. ``mailto:``, ``tel:`` and ``#anchor`` links are ignored.

``run`` is the job: it takes the published stories not checked for ``recheck_hours``, stalest
first, and stops at ``max_fetches`` network fetches so a run is bounded; what it did not reach it
picks up next time.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.db import rescope_all_orgs, rescope_org

from .models import Item, LinkCheck, Variant, Version
from .service import CmsError

Fetcher = Callable[[str], Awaitable[int | None]]
KnownPath = Callable[[str], bool]
MAX_LINKS = 200
_MD = re.compile(r"\]\(\s*([^)\s]+)")
_BARE = re.compile(r"https?://[^\s<>\"')\]]+")
_URL_KEYS = {"href", "src", "url", "link"}
_LANG = re.compile(r"^[a-z]{2,3}(-[a-z0-9]{2,8})?$", re.IGNORECASE)
_RESTRICTED = {401, 403, 429}
_SKIP = ("mailto:", "tel:", "#", "javascript:", "data:", "sms:")


@dataclass(frozen=True)
class LinkResult:
    url: str
    kind: str  # internal | external
    state: str  # ok | broken | unreachable | restricted
    status: int | None = None
    detail: str = ""

    @property
    def problem(self) -> bool:
        return self.state in ("broken", "unreachable")


@dataclass
class ItemReport:
    item_id: uuid.UUID
    slug: str
    results: list[LinkResult] = field(default_factory=list)

    @property
    def problems(self) -> list[LinkResult]:
        return [r for r in self.results if r.problem]


@dataclass
class RunReport:
    items: list[ItemReport] = field(default_factory=list)
    fetches: int = 0
    stopped_early: bool = False

    @property
    def problems(self) -> int:
        return sum(len(i.problems) for i in self.items)


def _walk(value: Any, key: str | None = None) -> list[str]:
    out: list[str] = []
    if isinstance(value, str):
        if key in _URL_KEYS:
            out.append(value.strip())
        out += _MD.findall(value)
        out += _BARE.findall(value)
    elif isinstance(value, dict):
        for k, v in value.items():
            out += _walk(v, k)
    elif isinstance(value, list):
        for v in value:
            out += _walk(v, key)
    return out


def extract_links(body: list[Any]) -> list[str]:
    """The distinct links in a story body, in order of first appearance, at most ``MAX_LINKS``."""
    seen: dict[str, None] = {}
    for raw in _walk(body):
        u = raw.strip().rstrip(".,;:!?")
        if not u or u.lower().startswith(_SKIP):
            continue
        seen.setdefault(u, None)
    return list(seen)[:MAX_LINKS]


def classify(status: int | None) -> tuple[str, str]:
    """``(state, detail)`` for an HTTP status, or ``None`` for no answer."""
    if status is None:
        return "unreachable", "no answer"
    if 200 <= status < 400:
        return "ok", ""
    if status in _RESTRICTED:
        return "restricted", f"HTTP {status}: the site keeps automated visitors out"
    if status >= 500:
        return "unreachable", f"HTTP {status}: the site had a problem"
    return "broken", f"HTTP {status}"


def http_fetcher(
    guard: Callable[[str], Awaitable[Any]],
    *,
    timeout: float = 8.0,
    max_redirects: int = 3,
    user_agent: str = "tsp-link-checker",
    transport: httpx.AsyncBaseTransport | None = None,
) -> Fetcher:
    """A fetcher that asks ``HEAD`` (then ``GET`` when the site refuses it) and follows up to
    ``max_redirects`` redirects. ``guard(url)`` is called for the address and for every redirect, and must
    raise for one that is not allowed (``tsp.crawl.safe_url`` refuses private and loopback
    addresses); a refused address counts as no answer. No body is read."""

    async def fetch(url: str) -> int | None:
        try:
            async with httpx.AsyncClient(
                timeout=timeout, follow_redirects=False, transport=transport,
                headers={"User-Agent": user_agent},
            ) as c:  # fmt: skip
                for method in ("HEAD", "GET"):
                    cur, status = url, None
                    for _ in range(max_redirects + 1):
                        await guard(cur)
                        async with c.stream(method, cur) as r:
                            status = r.status_code
                            loc = r.headers.get("location")
                        if status in (301, 302, 303, 307, 308) and loc:
                            cur = urljoin(cur, loc)
                            continue
                        break
                    if method == "HEAD" and status in (400, 403, 405, 501):
                        continue  # some servers refuse HEAD: ask again with GET
                    return status
        except Exception:
            return None
        return None

    return fetch


def _now() -> datetime:
    return datetime.now(UTC)


class LinkChecker:
    def __init__(
        self,
        session: AsyncSession,
        fetcher: Fetcher,
        *,
        site_url: str = "",
        known_paths: KnownPath | None = None,
        recheck_hours: int = 24,
        clock: Callable[[], datetime] = _now,
    ):
        self.s, self.fetch, self.known_paths = session, fetcher, known_paths
        self.site_host = (urlsplit(site_url).hostname or "").lower()
        self.recheck_hours, self.now = recheck_hours, clock
        self.fetches = 0

    # -- one link ------------------------------------------------------------------------------

    def _internal_path(self, url: str) -> str | None:
        """The site path when the link points at this site, else ``None``."""
        parts = urlsplit(url)
        if parts.scheme in ("http", "https") and (parts.hostname or "").lower() == self.site_host:
            return parts.path or "/"
        if not parts.scheme and not parts.netloc and url.startswith("/"):
            return parts.path
        return None

    async def _internal(self, org_id: str, path: str) -> LinkResult:
        segs = [x for x in path.split("/") if x]
        lang = None
        if len(segs) == 2 and _LANG.match(segs[0]):
            lang, segs = segs[0].lower(), segs[1:]
        if len(segs) == 1:
            row = (
                await self.s.execute(
                    select(Item).where(Item.org_id == org_id, Item.slug == segs[0])
                )
            ).scalar_one_or_none()
            if row is not None:
                if row.state != "published":
                    return LinkResult(
                        path, "internal", "broken", None, "the story is not published"
                    )
                if lang and lang != row.primary_lang:
                    has = (
                        await self.s.execute(
                            select(Variant.lang).where(
                                Variant.item_id == row.id,
                                Variant.lang == lang,
                                Variant.state == "published",
                            )
                        )
                    ).first()
                    if has is None:
                        return LinkResult(
                            path, "internal", "broken", None, f"no published {lang} version"
                        )
                return LinkResult(path, "internal", "ok")
        if self.known_paths is not None and self.known_paths(path):
            return LinkResult(path, "internal", "ok")
        return LinkResult(path, "internal", "broken", None, "no such story or page")

    async def _external(self, url: str, cache: dict[str, LinkResult]) -> LinkResult:
        if url not in cache:
            if not url.lower().startswith(("http://", "https://")):
                cache[url] = LinkResult(url, "external", "broken", None, "not a web address")
            else:
                self.fetches += 1
                try:
                    status = await self.fetch(url)
                except Exception:
                    status = None
                state, detail = classify(status)
                cache[url] = LinkResult(url, "external", state, status, detail)
        return cache[url]

    # -- one story -----------------------------------------------------------------------------

    async def check_item(
        self, org_id: str, item_id: uuid.UUID, cache: dict[str, LinkResult] | None = None
    ) -> ItemReport:
        """Check a published story's links and store the results (replacing the last ones)."""
        await rescope_org(self.s, org_id)
        item = (
            await self.s.execute(select(Item).where(Item.id == item_id, Item.org_id == org_id))
        ).scalar_one_or_none()
        if item is None:
            raise LookupError("no such item")
        if item.state != "published" or item.published_version_id is None:
            raise CmsError("only a published story has its links checked")
        version = (
            await self.s.execute(select(Version).where(Version.id == item.published_version_id))
        ).scalar_one()
        cache = {} if cache is None else cache
        report = ItemReport(item.id, item.slug)
        for link in extract_links(list(version.body)):
            path = self._internal_path(link)
            res = (
                await self._internal(org_id, path)
                if path is not None
                else await self._external(link, cache)
            )
            report.results.append(LinkResult(link, res.kind, res.state, res.status, res.detail))
        await rescope_org(self.s, org_id)  # the fetches may have taken a while, the scope stays
        now = self.now()
        keep = [r.url for r in report.results]
        stale = delete(LinkCheck).where(LinkCheck.item_id == item.id)
        if keep:
            stale = stale.where(LinkCheck.url.not_in(keep))
        await self.s.execute(stale)
        for r in report.results:
            row = (
                await self.s.execute(
                    select(LinkCheck).where(LinkCheck.item_id == item.id, LinkCheck.url == r.url)
                )
            ).scalar_one_or_none()
            if row is None:
                row = LinkCheck(org_id=org_id, item_id=item.id, url=r.url)
                self.s.add(row)
            row.kind, row.state, row.status, row.detail, row.checked_at = (
                r.kind, r.state, r.status, r.detail, now,
            )  # fmt: skip
        item.links_checked_at = now
        await self.s.flush()
        return report

    # -- the job -------------------------------------------------------------------------------

    async def run(self, *, limit: int = 50, max_fetches: int = 200) -> RunReport:
        """Check the stalest published stories, across every organization. Stops starting new
        stories once ``max_fetches`` external addresses have been fetched."""
        await rescope_all_orgs(self.s)
        cutoff = self.now() - timedelta(hours=self.recheck_hours)
        due = (
            await self.s.execute(
                select(Item.id, Item.org_id)
                .where(
                    Item.state == "published",
                    or_(Item.links_checked_at.is_(None), Item.links_checked_at < cutoff),
                )
                .order_by(Item.links_checked_at.asc().nulls_first(), Item.id)
                .limit(limit)
            )
        ).all()
        out = RunReport()
        cache: dict[str, LinkResult] = {}
        start = self.fetches
        for item_id, org_id in due:
            if self.fetches - start >= max_fetches:
                out.stopped_early = True
                break
            out.items.append(await self.check_item(org_id, item_id, cache))
        out.fetches = self.fetches - start
        return out

    async def problems(
        self, org_id: str, *, states: tuple[str, ...] = ("broken", "unreachable"), limit: int = 500
    ) -> list[tuple[LinkCheck, str]]:
        """The organization's links in the given states with their story's slug, stalest first."""
        await rescope_org(self.s, org_id)
        rows = await self.s.execute(
            select(LinkCheck, Item.slug)
            .join(Item, Item.id == LinkCheck.item_id)
            .where(
                LinkCheck.org_id == org_id,
                LinkCheck.state.in_(states),
                Item.state == "published",
            )
            .order_by(LinkCheck.checked_at, LinkCheck.id)
            .limit(limit)
        )
        return [(lc, slug) for lc, slug in rows.all()]
