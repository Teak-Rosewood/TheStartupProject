"""``tsp-sources new KEY``: write a connector, a parser stub, sample fixtures and a test."""

from __future__ import annotations

import re
from pathlib import Path

KEY = re.compile(r"^[a-z][a-z0-9-]{1,40}$")

CONNECTOR = '''"""Connector for {url}: scrapes the listing at {url}/{stream}.

Edit ``parse_listing`` for the real site and keep ``fixtures/`` and the test in step with it.
Register it by importing this module (list it in TSP_SOURCES_CONNECTORS), and add a row to the
sources CSV:

    key,name,url,strategies,schedule,rate_limit_rps
    {key},{key},{url},scrape,daily 02:00,1
"""

from __future__ import annotations

import re
from typing import Any

from tsp.crawl import Page
from tsp.sources import Connector, Entry, HttpListStrategy, Listing, register_connector

BASE = "{url}"
# Item pages end in /{stream}/<id>; the next list page ends in ?page=N.
_ITEM = re.compile(r"/{stream}/(?P<id>[\\w-]+)$")
_NEXT = re.compile(r"/{stream}\\?page=\\d+$")


def parse_listing(page: Page) -> Listing:
    """Entries are the links to item pages. ``Page.links`` is absolute and normalised."""
    entries = [
        Entry(external_id=m.group("id"), url=link)
        for link in page.links
        if (m := _ITEM.search(link))
    ]
    nxt = next((link for link in page.links if _NEXT.search(link)), None)
    return Listing(entries, nxt)


@register_connector
class {cls}(Connector):
    key = "{key}"
    streams = ["{stream}"]

    def strategies(self) -> dict[str, Any]:
        return {{"scrape": HttpListStrategy(lambda stream, since: f"{{BASE}}/{{stream}}", parse_listing)}}
'''

TEST = '''"""Offline test for the {key} connector: parses the saved listing in fixtures/."""

from datetime import UTC, datetime
from pathlib import Path

from tsp.crawl import Page
from tsp.crawl.fetch_http import extract_links

from {module} import BASE, {cls}, parse_listing

FIXTURES = Path(__file__).parent / "fixtures"


def listing_page(name: str) -> Page:
    html = (FIXTURES / name).read_text()
    url = f"{{BASE}}/{stream}"
    links, canonical = extract_links(html, url)
    return Page(
        url=url, final_url=url, status=200, title=None, markdown="", links=links,
        content_hash="x", etag=None, last_modified=None, fetched_at=datetime.now(UTC),
        content_type="text/html", fetcher="test", canonical_url=canonical,
    )


def test_listing_fixture_yields_entries_and_next_page():
    listing = parse_listing(listing_page("listing.html"))
    assert [e.external_id for e in listing.entries] == ["one", "two"]
    assert listing.next_url == f"{{BASE}}/{stream}?page=2"


def test_connector_declares_its_stream_and_strategy():
    c = {cls}()
    assert c.streams == ["{stream}"] and set(c.strategies()) == {{"scrape"}}
'''

LISTING = """<html><body>
<a href="/{stream}/one">One</a>
<a href="/{stream}/two">Two</a>
<a href="/{stream}?page=2">Next</a>
<a href="/about">About</a>
</body></html>
"""

ITEM = "<html><head><title>One</title></head><body><h1>One</h1><p>Sample item page.</p></body></html>\n"


class ScaffoldError(Exception):
    pass


def scaffold(key: str, url: str, directory: str | Path, stream: str = "items") -> list[Path]:
    """Write the files under ``directory/<module>/`` and return them. Refuses to overwrite."""
    if not KEY.match(key):
        raise ScaffoldError(
            "key must be lower case letters, digits and dashes, starting with a letter"
        )
    if not re.match(r"^https?://[^/\s]+$", url.rstrip("/")):
        raise ScaffoldError("url must be a site address such as https://example.org")
    if not re.match(r"^[a-z][a-z0-9_]*$", stream):
        raise ScaffoldError("stream must be lower case letters, digits and underscores")
    module = key.replace("-", "_")
    cls = "".join(w.capitalize() for w in key.split("-")) + "Connector"
    root = Path(directory) / module
    vars = {"key": key, "url": url.rstrip("/"), "module": module, "cls": cls, "stream": stream}
    files = {
        root / f"{module}.py": CONNECTOR.format(**vars),
        root / f"test_{module}.py": TEST.format(**vars),
        root / "fixtures" / "listing.html": LISTING.format(**vars),
        root / "fixtures" / "item.html": ITEM,
    }
    clash = [str(p) for p in files if p.exists()]
    if clash:
        raise ScaffoldError("would overwrite: " + ", ".join(clash))
    for path, body in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
    return list(files)
