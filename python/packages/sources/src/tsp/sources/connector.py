from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, ClassVar, Protocol

from pydantic import BaseModel, Field
from tsp.crawl import (
    CrawlError,
    DomainLimiter,
    Fetcher,
    HttpFetcher,
    NetworkError,
    NotModified,
    Page,
    RateLimited,
    RobotsCache,
    TooLarge,
    TooManyRedirects,
    UnsafeURL,
    UnsupportedContentType,
)
from tsp.crawl.fetch_http import RawResponse

from .config import SourcesConfig


class StrategyFailed(Exception):
    """This strategy cannot finish; the runner tries the next one in the source's order."""


class PageUnavailable(StrategyFailed):
    """One URL that asking again will not change: gone, disallowed by robots.txt, unsafe or not
    readable. A strategy that walks many pages may pass over it with ``ctx.skip``."""


def as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def instant(value: str | None) -> datetime | None:
    """An ISO 8601 date or time as a comparable instant (UTC when it names no zone)."""
    if not value:
        return None
    try:
        return as_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None


class Item(BaseModel):
    external_id: str
    url: str | None = None
    content: bytes | None = None
    content_type: str = "application/octet-stream"
    metadata: dict[str, Any] = Field(default_factory=dict)
    updated_at: datetime | None = None

    def checksum(self) -> str:
        h = hashlib.sha256()
        h.update(self.content if self.content is not None else b"")
        h.update(self.content_type.encode())
        if self.content is None:  # metadata-only items change when their metadata does
            h.update(json.dumps(self.metadata, sort_keys=True, default=str).encode())
        return h.hexdigest()


@dataclass(frozen=True)
class SourceInfo:
    """Immutable snapshot of the ``src_sources`` row handed to strategies."""

    id: int
    key: str
    url: str
    org_id: str | None
    robots_ok: bool
    allowed_uses: tuple[str, ...]
    strategies: tuple[str, ...]
    rate_limit_rps: float
    paid_cap_monthly: Decimal | None


@dataclass
class PaidBudget:
    """Money for the current calendar month. No cap means no paid calls: paid access is opt-in."""

    cap: Decimal | None
    spent_before: Decimal = Decimal(0)
    spent_run: Decimal = Decimal(0)

    def can_spend(self, amount: Decimal) -> bool:
        return self.cap is not None and self.spent_before + self.spent_run + amount <= self.cap

    def charge(self, amount: Decimal) -> None:
        self.spent_run += amount


@dataclass
class ConnectorContext:
    """What a strategy may use. Every network call goes through ``get_raw`` or ``get_page``, which
    apply robots.txt, the per-domain limiter, ``safe_url`` and retry on 429 and 5xx."""

    source: SourceInfo
    http: HttpFetcher
    fetcher: Fetcher
    robots: RobotsCache | None
    limiter: DomainLimiter | None
    config: Mapping[str, str] = field(
        default_factory=dict
    )  # secrets and keys, for example API tokens
    budget: PaidBudget = field(default_factory=lambda: PaidBudget(None))
    options: SourcesConfig = field(default_factory=SourcesConfig)
    skipped: list[str] = field(default_factory=list)  # reported in the run's error summary

    def skip(self, reason: object) -> None:
        self.skipped.append(str(reason))

    async def _polite(self, url: str) -> None:
        from urllib.parse import urlsplit

        host = urlsplit(url).netloc
        delay = None
        if self.robots is not None:
            ua = self.http.user_agent
            verdict = await self.robots.verdict(url, ua)
            if verdict is None:  # an outage, not a rule: worth another run
                raise StrategyFailed(f"robots.txt could not be read for {url}")
            if not verdict:
                raise PageUnavailable(f"robots.txt disallows {url}")
            delay = await self.robots.crawl_delay(url, ua)
        if self.limiter is not None:
            try:
                await self.limiter.acquire(
                    host, delay=delay, max_wait=self.options.max_wait_seconds
                )
            except RateLimited as e:
                raise StrategyFailed(str(e)) from e

    async def _report(self, url: str, status: int, retry_after: float | None = None) -> None:
        from urllib.parse import urlsplit

        if self.limiter is not None:
            await self.limiter.report(urlsplit(url).netloc, status, retry_after)

    async def get_raw(self, url: str, headers: dict[str, str] | None = None) -> RawResponse:
        last = "no attempt"
        for _ in range(self.options.retries + 1):
            await self._polite(url)
            try:
                raw = await self.http.fetch_raw(url, headers=headers)
            except UnsafeURL as e:
                raise PageUnavailable(f"unsafe URL {url}: {e}") from e
            except (TooLarge, TooManyRedirects) as e:
                raise PageUnavailable(f"{url}: {e}") from e
            except NetworkError as e:
                last = str(e)
                continue
            except CrawlError as e:
                raise StrategyFailed(f"{url}: {e}") from e
            await self._report(url, raw.status, raw.retry_after)
            if raw.status < 400:
                return raw
            last = f"HTTP {raw.status} for {url}"
            if raw.status in (404, 410):
                raise PageUnavailable(last)
            if raw.status != 429 and raw.status < 500:
                break
        raise StrategyFailed(last)

    async def get_page(self, url: str) -> Page:
        last = "no attempt"
        for _ in range(self.options.retries + 1):
            await self._polite(url)
            try:
                page = await self.fetcher.fetch(url)
            except UnsafeURL as e:
                raise PageUnavailable(f"unsafe URL {url}: {e}") from e
            except (TooLarge, TooManyRedirects, UnsupportedContentType) as e:
                raise PageUnavailable(f"{url}: {e}") from e
            except CrawlError as e:
                status = getattr(e, "status", None)
                if status:
                    await self._report(url, status)
                last = f"{url}: {e}"
                if status in (404, 410):
                    raise PageUnavailable(last) from e
                if status is not None and status != 429 and status < 500:
                    break
                continue
            if isinstance(page, NotModified):  # we never send validators, so this is a server bug
                raise StrategyFailed(f"unexpected 304 for {url}")
            await self._report(url, page.status)
            return page
        raise StrategyFailed(last)


class Strategy(Protocol):
    """One way to get a source's data. The key it has in ``Connector.strategies()`` must be one of
    ``open_data``, ``bulk``, ``scrape``, ``api_free``, ``api_paid``."""

    async def available(self, ctx: ConnectorContext) -> bool: ...

    def fetch(
        self, ctx: ConnectorContext, stream: str, since: str | None
    ) -> AsyncIterator[Item]: ...


STRATEGY_NAMES = ("open_data", "bulk", "scrape", "api_free", "api_paid")


class Connector:
    """Subclass once per source, in the application repository, and register it."""

    key: ClassVar[str]
    streams: ClassVar[list[str]]

    def strategies(self) -> dict[str, Strategy]:
        raise NotImplementedError

    def next_cursor(self, item: Item, current: str | None) -> str | None:
        """Cursor after ``item``. Default: the newest ``updated_at`` (ISO string) seen."""
        if item.updated_at is None:
            return current
        value = item.updated_at.isoformat()
        if current is None:
            return value
        reached = instant(current)
        if reached is None:
            return max(value, current)
        return value if as_utc(item.updated_at) > reached else current
