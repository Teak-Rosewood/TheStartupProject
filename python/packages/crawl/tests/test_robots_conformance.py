"""RFC 9309 conformance over saved robots.txt files. Cases live in fixtures/robots_cases.json."""

import json
from pathlib import Path

import pytest
from crawl_fakes import MemCache
from tsp.crawl import RobotsCache

FIX = Path(__file__).parent / "fixtures"
CASES = json.loads((FIX / "robots_cases.json").read_text())
PARAMS = [
    pytest.param(name, c, id=f"{name}:{c['ua']}:{c['path']}")
    for name, cases in CASES.items()
    for c in cases
]


def cache_for(name: str) -> RobotsCache:
    body = (
        (FIX / "robots" / name).read_bytes().decode("utf-8")
    )  # a byte order mark stays in the text, as a fetcher would give it

    async def fetch(url):
        assert url == "https://a.test/robots.txt"
        return 200, body

    return RobotsCache(MemCache(), fetch)


@pytest.mark.parametrize(("name", "case"), PARAMS)
async def test_case(name, case):
    r = cache_for(name)
    url = "https://a.test" + case["path"]
    assert await r.allowed(url, case["ua"]) is case["allow"]
    if "delay" in case:
        assert await r.crawl_delay(url, case["ua"]) == case["delay"]
    if "sitemaps" in case:
        assert await r.sitemaps(url) == case["sitemaps"]


def test_every_saved_file_has_cases():
    saved = {p.name for p in (FIX / "robots").glob("*.txt")}
    assert saved == set(CASES)
