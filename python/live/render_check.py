"""Browser render checks shared by the live tests and the render worker image.

``render_fixture`` renders the local fixture page with the real Crawl4AI renderer. The page writes
one line with JavaScript, so finding it proves the browser ran the script. It calls the renderer
directly because ``BrowserFetcher`` rightly refuses 127.0.0.1 (``safe_url``).

``render_guarded`` renders the same page with a ``RequestGuard``, and ``render_proxied`` through an
``EgressProxy``; each must stop the browser's request to 127.0.0.1. That proves both are wired into
the real browser (for the proxy: that the browser really sends loopback traffic through it).

``fetch_public`` runs the whole ``BrowserFetcher`` path, SSRF checks included, on a real public page,
and ``check_public`` looks only at structure: that page's wording is not ours.

Inside the render worker image (nightly ``live`` workflow)::

    python /live/render_check.py
"""

from __future__ import annotations

import asyncio
from urllib.parse import urlsplit

from fixture_server import RENDER_PAGE, SCRIPT_TEXT, STATIC_TEXT, serve_fixtures
from tsp.crawl import Page
from tsp.crawl.egress_proxy import EgressProxy
from tsp.crawl.fetch_browser import BrowserFetcher, Rendered, RequestGuard, _crawl4ai_render

PUBLIC_URL = "https://example.com/"


async def render_fixture() -> Rendered:
    with serve_fixtures() as base:
        return await _crawl4ai_render(base + RENDER_PAGE)


def check_fixture(rendered: Rendered) -> None:
    assert rendered.status == 200, f"fixture page answered {rendered.status}"
    assert STATIC_TEXT in rendered.markdown, rendered.markdown[:500]
    assert SCRIPT_TEXT in rendered.markdown, (
        f"the page's script did not run: {rendered.markdown[:500]}"
    )


async def render_guarded() -> RequestGuard:
    guard = RequestGuard()
    with serve_fixtures() as base:
        try:
            await _crawl4ai_render(base + RENDER_PAGE, guard)
        except Exception:  # the blocked navigation makes the render fail, which is the point
            pass
    return guard


def check_guarded(guard: RequestGuard) -> None:
    assert any("127.0.0.1" in url for url in guard.blocked), (
        f"the request guard did not stop the request to 127.0.0.1: {guard.blocked}"
    )


async def render_proxied() -> EgressProxy:
    async with EgressProxy() as proxy:
        with serve_fixtures() as base:
            try:
                await _crawl4ai_render(base + RENDER_PAGE, proxy=proxy)
            except Exception:  # the refused connection makes the render fail, which is the point
                pass
    return proxy


def refused_host(target: str) -> str | None:
    """The host of a target the proxy refused. A browser asks for a plain http:// page in
    absolute form (``http://127.0.0.1:8000/page``) and for anything else with CONNECT
    (``127.0.0.1:443``); Chrome 153 switched the fixture page from the second to the first."""
    if "://" in target:
        return urlsplit(target).hostname
    host = target.rpartition(":")[0]
    return host.strip("[]") or None


def check_proxied(proxy: EgressProxy) -> None:
    assert any(refused_host(t) == "127.0.0.1" for t in proxy.blocked), (
        f"the browser did not send its request to 127.0.0.1 through the proxy: {proxy.blocked}"
    )


async def fetch_public(url: str = PUBLIC_URL) -> Page:
    page = await BrowserFetcher().fetch(url)
    assert isinstance(page, Page)
    return page


def check_public(page: Page) -> None:
    assert page.status == 200 and page.fetcher == "browser", (page.status, page.fetcher)
    assert page.final_url.startswith("https://"), page.final_url
    assert page.markdown.strip() and page.content_hash, "rendered an empty page"


async def main() -> None:
    rendered = await render_fixture()
    check_fixture(rendered)
    print("rendered the fixture page:", len(rendered.markdown), "chars")
    guard = await render_guarded()
    check_guarded(guard)
    print("the request guard stopped", len(guard.blocked), "request(s) to 127.0.0.1")
    proxy = await render_proxied()
    check_proxied(proxy)
    print("the egress proxy refused", len(proxy.blocked), "request(s) to 127.0.0.1")
    page = await fetch_public()
    check_public(page)
    print("rendered", page.final_url + ":", len(page.markdown), "chars")


if __name__ == "__main__":
    asyncio.run(main())
