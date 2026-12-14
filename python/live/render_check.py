"""Browser render checks shared by the live tests and the render worker image.

``render_fixture`` renders the local fixture page with the real Crawl4AI renderer. The page writes
one line with JavaScript, so finding it proves the browser ran the script. It calls the renderer
directly because ``BrowserFetcher`` rightly refuses 127.0.0.1 (``safe_url``).

``fetch_public`` runs the whole ``BrowserFetcher`` path, SSRF checks included, on a real public page,
and ``check_public`` looks only at structure: that page's wording is not ours.

Inside the render worker image (nightly ``live`` workflow)::

    python /live/render_check.py
"""

from __future__ import annotations

import asyncio

from fixture_server import RENDER_PAGE, SCRIPT_TEXT, STATIC_TEXT, serve_fixtures
from tsp.crawl import Page
from tsp.crawl.fetch_browser import BrowserFetcher, Rendered, _crawl4ai_render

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
    page = await fetch_public()
    check_public(page)
    print("rendered", page.final_url + ":", len(page.markdown), "chars")


if __name__ == "__main__":
    asyncio.run(main())
