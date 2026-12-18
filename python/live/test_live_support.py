"""The live-test helpers themselves, without the network (``offline``: they always run)."""

import httpx
import pytest
from fixture_server import RENDER_PAGE, SCRIPT_TEXT, STATIC_TEXT, serve_fixtures
from live_support import backoff_delay, get_with_backoff

pytestmark = pytest.mark.offline
URL = "https://api.gdeltproject.org/api/v2/doc/doc"


def answers(*statuses: int, headers: dict[str, str] | None = None):
    calls: list[int] = []
    queue = list(statuses)

    async def send() -> httpx.Response:
        status = queue.pop(0)
        calls.append(status)
        return httpx.Response(status, headers=headers, request=httpx.Request("GET", URL))

    return send, calls


def recorder():
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    return sleep, waits


async def test_first_answer_is_returned_without_waiting():
    send, calls = answers(200)
    sleep, waits = recorder()
    r = await get_with_backoff(send, URL, sleep=sleep)
    assert r.status_code == 200 and calls == [200] and waits == []


async def test_429_is_retried_with_doubling_waits():
    send, calls = answers(429, 429, 200)
    sleep, waits = recorder()
    r = await get_with_backoff(send, URL, first_delay=5, sleep=sleep)
    assert r.status_code == 200 and calls == [429, 429, 200] and waits == [5, 10]


async def test_retry_after_seconds_is_honoured_and_capped():
    send, _ = answers(429, 200, headers={"Retry-After": "7"})
    sleep, waits = recorder()
    await get_with_backoff(send, URL, sleep=sleep)
    assert waits == [7]
    send, _ = answers(429, 200, headers={"Retry-After": "600"})
    sleep, waits = recorder()
    await get_with_backoff(send, URL, max_delay=60, sleep=sleep)
    assert waits == [60]


def test_unreadable_retry_after_falls_back_to_doubling():
    r = httpx.Response(429, headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"})
    assert backoff_delay(r, 2, first=5, cap=60) == 20


async def test_still_limited_after_every_try_skips_instead_of_failing():
    send, calls = answers(429, 429, 429)
    sleep, waits = recorder()
    with pytest.raises(pytest.skip.Exception, match="rate limited"):
        await get_with_backoff(send, URL, attempts=3, first_delay=1, sleep=sleep)
    assert calls == [429, 429, 429] and waits == [1, 2]  # no wait after the last try


async def test_other_errors_fail_at_once():
    send, calls = answers(503, 200)
    sleep, waits = recorder()
    with pytest.raises(httpx.HTTPStatusError):
        await get_with_backoff(send, URL, sleep=sleep)
    assert calls == [503] and waits == []


def test_fixture_server_serves_the_render_page():
    with serve_fixtures() as base:
        assert base.startswith("http://127.0.0.1:")
        r = httpx.get(base + RENDER_PAGE, timeout=5, trust_env=False)
    assert r.status_code == 200
    assert STATIC_TEXT in r.text
    assert "tsp-live-render-ok" in r.text and SCRIPT_TEXT not in r.text.split("<script>")[0]


@pytest.mark.parametrize(
    ("target", "host"),
    [
        ("http://127.0.0.1:43049/render.html", "127.0.0.1"),
        ("127.0.0.1:443", "127.0.0.1"),
        ("[::1]:443", "::1"),
        ("http://[::1]:8080/x", "::1"),
        ("example.com:443", "example.com"),
        ("nonsense", None),
    ],
)
def test_refused_host_reads_both_proxy_request_forms(target, host):
    from render_check import refused_host

    assert refused_host(target) == host


def test_check_proxied_accepts_an_absolute_form_refusal():
    from types import SimpleNamespace

    from render_check import check_proxied

    check_proxied(SimpleNamespace(blocked=["http://127.0.0.1:43049/render.html"]))
    check_proxied(SimpleNamespace(blocked=["127.0.0.1:43049"]))
    with pytest.raises(AssertionError):
        check_proxied(SimpleNamespace(blocked=["http://example.com/"]))
