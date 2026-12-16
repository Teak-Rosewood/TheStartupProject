"""The render browser's request guard: every request a page makes goes through ``safe_url``."""

from tsp.crawl import fetch_browser
from tsp.crawl.fetch_browser import BrowserFetcher, Rendered, RequestGuard

ADDRESSES = {
    "public.test": ["93.184.216.34"],
    "cdn.test": ["93.184.216.35"],
    "inside.test": ["10.0.0.5"],
    "rebind.test": ["93.184.216.36", "127.0.0.1"],
}


def resolver(calls=None):
    async def resolve(host):
        if calls is not None:
            calls.append(host)
        if host not in ADDRESSES:
            raise OSError("no such host")
        return ADDRESSES[host]

    return resolve


class FakeRoute:
    def __init__(self, url):
        self.request = type("Request", (), {"url": url})()
        self.outcome = None

    async def fallback(self):
        self.outcome = "continued"

    async def abort(self, error_code=None):
        self.outcome = f"aborted:{error_code}"


class FakeWebSocket:
    def __init__(self, url):
        self.url = url
        self.outcome = None

    def connect_to_server(self):
        self.outcome = "connected"

    async def close(self, code=None, reason=None):
        self.outcome = "closed"


class FakePage:
    def __init__(self):
        self.routes = []
        self.socket_routes = []

    async def route(self, pattern, handler):
        self.routes.append((pattern, handler))

    async def route_web_socket(self, pattern, handler):
        self.socket_routes.append((pattern, handler))


async def test_public_subresources_go_through_and_private_ones_are_aborted():
    guard = RequestGuard(resolver())
    routes = [
        FakeRoute(u)
        for u in (
            "https://cdn.test/app.js",
            "http://169.254.169.254/latest/meta-data/",
            "https://inside.test/admin",
            "https://rebind.test/x.png",
            "http://localhost:8080/",
            "https://public.test:8443/api",
            "ftp://public.test/file",
            "https://unknown.test/",
        )
    ]
    for r in routes:
        await guard.on_route(r)
    assert [r.outcome for r in routes] == ["continued"] + ["aborted:blockedbyclient"] * 7
    assert len(guard.blocked) == 7


async def test_inline_data_is_not_checked():
    calls = []
    guard = RequestGuard(resolver(calls))
    for url in ("data:image/png;base64,AAAA", "blob:https://public.test/1", "about:blank"):
        assert await guard.allows(url)
    assert calls == []


async def test_verdicts_are_kept_per_host_for_one_render():
    calls = []
    guard = RequestGuard(resolver(calls))
    for path in ("a.js", "b.css", "c.png"):
        assert await guard.allows(f"https://cdn.test/{path}")
    for _ in range(2):
        assert not await guard.allows("https://inside.test/x")
    assert calls == ["cdn.test", "inside.test"]
    assert guard.blocked == ["https://inside.test/x"] * 2


async def test_websockets_are_checked_like_http():
    guard = RequestGuard(resolver())
    good, bad = FakeWebSocket("wss://public.test/live"), FakeWebSocket("ws://inside.test/feed")
    await guard.on_websocket(good)
    await guard.on_websocket(bad)
    assert (good.outcome, bad.outcome) == ("connected", "closed")


async def test_the_guard_routes_all_page_traffic_and_hands_the_page_back():
    guard, page = RequestGuard(resolver()), FakePage()
    assert await guard.install(page, context=None, config=None) is page
    assert [p for p, _ in page.routes] == ["**/*"]
    assert len(page.socket_routes) == 1
    pattern, _ = page.socket_routes[0]
    assert pattern("wss://anything.test/")


async def test_the_default_renderer_always_gets_a_guard_and_a_proxy(monkeypatch):
    seen = {}

    async def fake_render(url, guard=None, proxy=None):
        seen["guard"], seen["proxy_port"] = guard, proxy.port if proxy else None
        return Rendered(final_url=url, status=200, title="t", markdown="hello")

    monkeypatch.setattr(fetch_browser, "_crawl4ai_render", fake_render)
    fetcher = BrowserFetcher(resolver=resolver(), allowed_ports=(443,))
    await fetcher.fetch("https://public.test/")
    guard = seen["guard"]
    assert isinstance(guard, RequestGuard)
    assert seen["proxy_port"]  # an egress proxy was running for the render
    assert not await guard.allows("http://public.test/")  # port 80 is not in this fetcher's list
    assert await guard.allows("https://cdn.test/")
