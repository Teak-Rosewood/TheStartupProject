"""The sample's one connector: a recipe site, scraped from its HTML listing, with a free JSON API as
the fallback. The site is invented (``SAMPLE_RECIPES_URL``, default ``https://recipes.example.com``);
point it at a site you may crawl, or write your own connector the same way. Its row is in
``sample/sources.csv``."""

from __future__ import annotations

import os
import re
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

from tsp.crawl import Page
from tsp.sources import (
    ApiPage,
    Connector,
    Entry,
    HttpListStrategy,
    Item,
    JsonApiStrategy,
    Listing,
    register_connector,
)

DEFAULT_BASE = "https://recipes.example.com"

_RECIPE = re.compile(r"/recipes/(?P<id>\d+)$")
_NEXT = re.compile(r"/recipes\?page=\d+$")


def base_url() -> str:
    return os.environ.get("SAMPLE_RECIPES_URL", DEFAULT_BASE).rstrip("/")


def parse_listing(page: Page) -> Listing:
    """Recipe pages are the links ending in ``/recipes/<id>``; the next list page ends in ``?page=N``."""
    entries = [
        Entry(external_id=m.group("id"), url=link)
        for link in page.links
        if (m := _RECIPE.search(link))
    ]
    nxt = next((link for link in page.links if _NEXT.search(link)), None)
    return Listing(entries, nxt)


def api_url(stream: str, since: str | None, token: str | None) -> str:
    params = {k: v for k, v in (("updated_since", since), ("page", token)) if v}
    query = f"?{urlencode(params)}" if params else ""  # a "+" left bare reads as a space
    return f"{base_url()}/api/{stream}{query}"


def parse_api(doc: Any) -> ApiPage:
    return ApiPage(
        [
            Item(
                external_id=str(r["id"]),
                url=f"{base_url()}/recipes/{r['id']}",
                content=r["body"].encode(),
                content_type="text/markdown",
                metadata={"title": r["title"]},
                updated_at=datetime.fromisoformat(r["updated"]),
            )
            for r in doc["results"]
        ],
        doc.get("next"),
    )


@register_connector
class RecipesConnector(Connector):
    key = "recipes-sample"
    streams = ["recipes"]

    def strategies(self) -> dict[str, Any]:
        return {
            "scrape": HttpListStrategy(
                lambda stream, since: f"{base_url()}/{stream}", parse_listing
            ),
            "api_free": JsonApiStrategy(api_url, parse_api, auth_key="recipes_api_key"),
        }
