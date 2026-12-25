from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from .egress_proxy import EgressProxy
from .errors import FetchError, RenderUnavailable, UnsafeURL
from .page import NotModified, Page, content_hash
from .safe_url import Resolver, safe_url
from .urls import try_normalise


@dataclass
class Rendered:
    final_url: str
    status: int
    title: str | None
    markdown: str
    links: list[str] = field(default_factory=list)


Renderer = Callable[[str], Awaitable[Rendered]]

log = logging.getLogger("tsp.crawl")

# Schemes that never reach the network, so the guard lets them through.
_LOCAL_SCHEMES = ("data", "blob", "about")
_WS_AS_HTTP = {"ws": "http", "wss": "https"}


class RequestGuard:
    """Checks every request a rendered page makes (scripts, images, fetch and XHR, frames,
    WebSockets) with ``safe_url``, so a page cannot make the browser call a private address or
    the metadata service. One guard serves one render; verdicts are kept per scheme, host and port.

    The browser would resolve names again itself, so the guard alone cannot pin the address it
    checked; ``EgressProxy`` does that, and ``BrowserFetcher`` uses both."""

    def __init__(
        self, resolver: Resolver | None = None, allowed_ports: tuple[int, ...] = (80, 443)
    ):
        self._resolver = resolver
        self._ports = allowed_ports
        self._verdicts: dict[tuple[str, str, int | None], bool] = {}
        self.blocked: list[str] = []

    async def allows(self, url: str) -> bool:
        try:
            parts = urlsplit(url)
            key = (parts.scheme.lower(), (parts.hostname or "").lower(), parts.port)
        except ValueError:
            self.blocked.append(url)
            return False
        if key[0] in _LOCAL_SCHEMES:
            return True
        if key not in self._verdicts:
            scheme = _WS_AS_HTTP.get(key[0], key[0])
            check = scheme + url[len(parts.scheme) :] if scheme != key[0] else url
            try:
                await safe_url(check, resolver=self._resolver, allowed_ports=self._ports)
                self._verdicts[key] = True
            except UnsafeURL as e:
                log.info("render blocked a request to %s: %s", key[1] or url, e)
                self._verdicts[key] = False
        if not self._verdicts[key]:
            self.blocked.append(url)
        return self._verdicts[key]

    async def on_route(self, route: Any) -> None:
        if await self.allows(route.request.url):
            await route.fallback()
        else:
            await route.abort("blockedbyclient")

    async def on_websocket(self, ws: Any) -> None:
        if await self.allows(ws.url):
            ws.connect_to_server()
        else:
            await ws.close()

    async def install(self, page: Any, **_: Any) -> Any:
        """Crawl4AI's ``on_page_context_created`` hook: routes the page's traffic through the guard
        before it opens the URL. Page routes take priority over Crawl4AI's own context routes."""
        await page.route("**/*", self.on_route)
        await page.route_web_socket(lambda _url: True, self.on_websocket)
        return page


async def _crawl4ai_render(
    url: str, guard: RequestGuard | None = None, proxy: EgressProxy | None = None
) -> Rendered:
    """Render ``url`` with Crawl4AI. Pass a ``guard`` to check every request the page makes, and a
    started ``proxy`` to send all browser traffic through it; ``BrowserFetcher`` always passes
    both. Only the live fixture checks render without them."""
    try:
        from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig
    except ImportError as e:
        raise RenderUnavailable("install tsp-crawl[browser] to render JavaScript pages") from e
    browser = BrowserConfig(extra_args=proxy.chromium_args()) if proxy is not None else None
    async with AsyncWebCrawler(config=browser) as crawler:
        if guard is not None:
            crawler.crawler_strategy.set_hook("on_page_context_created", guard.install)
        result = await crawler.arun(url=url, config=CrawlerRunConfig())
    if not result.success:
        raise FetchError(f"render failed: {result.error_message}", status=result.status_code)
    md = result.markdown
    links = [
        found
        for link in (result.links or {}).get("internal", [])
        if link.get("href", "").startswith(("http://", "https://"))
        and (found := try_normalise(link["href"]))
    ]
    return Rendered(
        final_url=result.redirected_url or url,
        status=result.status_code or 200,
        title=(result.metadata or {}).get("title"),
        markdown=str(md),
        links=list(dict.fromkeys(links)),
    )


class BrowserFetcher:
    """Renders JavaScript pages with Crawl4AI (extra ``browser``). Run it only in the isolated render
    worker: no inbound, no database secrets (plan 8b-C).

    The start URL and the final URL are checked with ``safe_url``. The default renderer checks
    every request the page makes with a ``RequestGuard`` and sends all browser traffic through an
    ``EgressProxy``, which connects only to the addresses ``safe_url`` checked, so DNS rebinding
    cannot reach a private address either. Keep the render worker's egress closed to private
    ranges as well, as a second wall. Conditional GET is not supported; ``etag`` and
    ``last_modified`` are ignored."""

    name = "browser"

    def __init__(
        self,
        renderer: Renderer | None = None,
        *,
        resolver: Resolver | None = None,
        allowed_ports: tuple[int, ...] = (80, 443),
    ):
        self._render = renderer or self._guarded_render
        self._resolver = resolver
        self._ports = allowed_ports

    async def _guarded_render(self, url: str) -> Rendered:
        async with EgressProxy(self._resolver, self._ports) as proxy:
            return await _crawl4ai_render(url, RequestGuard(self._resolver, self._ports), proxy)

    async def fetch(
        self, url: str, *, etag: str | None = None, last_modified: str | None = None
    ) -> Page | NotModified:
        await safe_url(url, resolver=self._resolver, allowed_ports=self._ports)
        r = await self._render(url)
        await safe_url(r.final_url, resolver=self._resolver, allowed_ports=self._ports)
        if r.status >= 400:
            raise FetchError(f"HTTP {r.status} for {url}", status=r.status)
        return Page(
            url=url,
            final_url=r.final_url,
            status=r.status,
            title=r.title,
            markdown=r.markdown,
            links=r.links,
            content_hash=content_hash(r.markdown),
            etag=None,
            last_modified=None,
            fetched_at=datetime.now(UTC),
            content_type="text/html",
            fetcher=self.name,
        )
