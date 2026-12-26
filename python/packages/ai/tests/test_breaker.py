"""Circuit breaker: opens on repeated provider failures, probes once, closes on success."""

import pytest
from tsp.ai import CircuitBreakers, LLMClient, ModelCandidate
from tsp.ai.breaker import counts_against_provider
from tsp.ai.providers.base import ProviderHttpError

from .stubs import StubProvider

HI = [{"role": "user", "content": "hi"}]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(threshold=3, reset=30.0):
    clock = Clock()
    return CircuitBreakers(failure_threshold=threshold, reset_timeout=reset, clock=clock), clock


def fail(b, n=1, platform="p", status=500):
    for _ in range(n):
        b.failure(platform, ProviderHttpError("x", status=status))


def test_opens_after_consecutive_failures_and_a_success_resets_the_count():
    b, _ = make()
    fail(b, 2)
    assert b.state("p") == "closed"
    b.success("p")
    fail(b, 2)
    assert b.state("p") == "closed" and b.available("p")
    fail(b)
    assert b.state("p") == "open" and not b.available("p")


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404, 422, 429])
def test_key_and_request_errors_do_not_count(status):
    b, _ = make(threshold=1)
    fail(b, 5, status=status)
    assert b.state("p") == "closed"


def test_server_errors_timeouts_and_unknown_errors_count():
    assert counts_against_provider(ProviderHttpError("x", status=503))
    assert counts_against_provider(ProviderHttpError("timeout"))  # no status
    assert counts_against_provider(None)
    assert not counts_against_provider(ProviderHttpError("x", status=429))


def test_half_open_lets_one_probe_through_then_closes_on_success():
    b, clock = make()
    fail(b, 3)
    clock.t += 29
    assert not b.available("p")
    clock.t += 2  # past the reset timeout
    assert b.state("p") == "half_open" and b.available("p")
    b.begin("p")  # the probe is routed
    assert not b.available("p")  # nobody else gets through while it runs
    b.success("p")
    assert b.state("p") == "closed" and b.available("p")


def test_failed_probe_reopens_with_a_longer_wait_up_to_the_cap():
    b, clock = make(reset=30)
    b.max_reset_timeout = 100
    fail(b, 3)
    waits = []
    for _ in range(4):
        info = b.snapshot()["p"]
        waits.append(info["retry_in_seconds"])
        clock.t += info["retry_in_seconds"] + 0.1
        assert b.available("p")
        b.begin("p")
        fail(b)
    assert waits == [30.0, 60.0, 100.0, 100.0]
    assert b.snapshot()["p"]["times_opened"] == 5


def test_probe_that_never_reports_back_frees_its_slot():
    b, clock = make()
    b.probe_timeout = 10
    fail(b, 3)
    clock.t += 31
    b.begin("p")
    assert not b.available("p")
    clock.t += 11
    assert b.available("p")


def test_platforms_are_independent_and_validation():
    b, _ = make(threshold=1)
    fail(b, platform="a")
    assert not b.available("a") and b.available("b")
    with pytest.raises(ValueError):
        CircuitBreakers(failure_threshold=0)


class Down(StubProvider):
    def __init__(self, platform, healthy=False):
        super().__init__(platform)
        self.healthy, self.calls = healthy, 0

    async def chat_completion(self, api_key, messages, model_id, options=None):
        self.calls += 1
        if not self.healthy:
            raise ProviderHttpError("down", status=503)
        return await super().chat_completion(api_key, messages, model_id, options)


async def test_router_stops_sending_traffic_to_an_open_provider_and_probes_it_later():
    b, clock = make(threshold=2, reset=30)
    c = LLMClient(breakers=b)
    bad, good = Down("bad"), Down("good", healthy=True)
    for rank, p in enumerate((bad, good), start=1):
        c._router.add_provider(
            p.platform, p, [ModelCandidate(p.platform, "m", "m", intelligence_rank=(3 - rank) * 40)]
        )
        c._router.add_key(p.platform, "k")
    for _ in range(6):
        r = await c.chat.create(model="auto", messages=HI)
        assert r.choices[0].message.content == "pong"
    assert b.state("bad") == "open"
    seen = bad.calls
    for _ in range(5):
        await c.chat.create(model="auto", messages=HI)
    assert bad.calls == seen  # no traffic while open
    clock.t += 31
    bad.healthy = True
    for _ in range(3):
        await c.chat.create(model="auto", messages=HI)
    assert bad.calls == seen + 1  # exactly one probe went out
    assert b.state("bad") == "closed"  # and it worked
    assert c.provider_health()["bad"]["state"] == "closed"
    assert "last_error" not in c.provider_health()["bad"]
