"""Failover between keys, models and providers."""

import pytest
from tsp.ai import LLMClient, ModelCandidate
from tsp.ai.providers.base import ProviderHttpError

from .stubs import StubProvider

HI = [{"role": "user", "content": "hi"}]


class Flaky(StubProvider):
    """Fails for the keys in ``bad``; remembers the key of every call."""

    def __init__(self, platform="stub", bad=(), status=500, after=0):
        super().__init__(platform)
        self.bad, self.status, self.after, self.calls = set(bad), status, after, []

    def _check(self, api_key):
        self.calls.append(api_key)
        if api_key in self.bad:
            raise ProviderHttpError("no", status=self.status)

    async def chat_completion(self, api_key, messages, model_id, options=None):
        self._check(api_key)
        return await super().chat_completion(api_key, messages, model_id, options)

    async def stream_chat_completion(self, api_key, messages, model_id, options=None):
        if self.after:  # fail once part of the answer has been sent
            self.calls.append(api_key)
            yield {"choices": [{"delta": {"content": "po"}, "finish_reason": None}]}
            raise ProviderHttpError("cut off", status=500)
        self._check(api_key)
        async for chunk in super().stream_chat_completion(api_key, messages, model_id, options):
            yield chunk


def client(*setups):
    """One provider per ``(provider, [keys])``; earlier providers are preferred."""
    c = LLMClient()
    for rank, (provider, keys) in enumerate(setups, start=1):
        name = provider.platform
        model = ModelCandidate(name, f"{name}-1", name, intelligence_rank=rank * 40)
        c._router.add_provider(name, provider, [model])
        for key in keys:
            c._router.add_key(name, key)
    return c


async def text(c, stream):
    if not stream:
        r = await c.chat.create(messages=HI)
        return r.choices[0].message.content
    chunks = c.chat.create(messages=HI, stream=True)
    return "".join([x.choices[0].delta.content or "" async for x in chunks])


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("status", [401, 402, 429, 500])
async def test_a_failing_key_gives_way_to_the_next_key(status, stream):
    p = Flaky(bad={"bad"}, status=status)
    assert await text(client((p, ["bad", "good"])), stream) == "pong"
    assert p.calls[-1] == "good"


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("status", [400, 401, 402, 500])
async def test_a_failing_provider_gives_way_to_the_next_one(status, stream):
    first, second = Flaky("first", bad={"k"}, status=status), Flaky("second")
    assert await text(client((first, ["k"]), (second, ["k2"])), stream) == "pong"
    assert second.calls == ["k2"]


@pytest.mark.parametrize("stream", [False, True])
async def test_when_every_route_fails_the_call_ends_with_an_error(stream):
    p = Flaky(bad={"k"})
    with pytest.raises(ProviderHttpError):
        await text(client((p, ["k"])), stream)
    assert 1 <= len(p.calls) <= 10


@pytest.mark.parametrize("stream", [False, True])
async def test_a_bad_request_keeps_its_status_and_does_not_bench_the_model(stream):
    p = Flaky(bad={"k"}, status=400)
    c = client((p, ["k"]))
    with pytest.raises(ProviderHttpError) as e:
        await text(c, stream)
    assert e.value.status == 400 and len(p.calls) == 1
    p.bad.clear()  # the next caller's request is fine
    assert await text(c, stream) == "pong"


async def test_a_stream_cut_off_midway_is_not_started_again():
    p = Flaky(after=1)
    seen = []
    with pytest.raises(ProviderHttpError):
        async for chunk in client((p, ["a", "b"])).chat.create(messages=HI, stream=True):
            seen.append(chunk.choices[0].delta.content)
    assert seen == ["po"] and len(p.calls) == 1


@pytest.mark.parametrize("stream", [False, True])
async def test_successful_calls_count_towards_rate_limits(stream):
    p = Flaky()
    c = client((p, ["a", "b"]))
    c._router._models["stub"][0].rpm_limit = 1
    for _ in range(2):
        assert await text(c, stream) == "pong"
    assert p.calls == ["a", "b"]
    assert c._router._models["stub"][0].successes == 2


@pytest.mark.parametrize("stream", [False, True])
def test_the_server_refuses_fields_that_are_python_arguments(stream):
    from fastapi.testclient import TestClient
    from tsp.ai.server import create_app

    c = client((Flaky(), ["k"]))
    body = {"messages": [{"role": "user", "content": "hi"}], "stream": stream}
    with TestClient(create_app(c)) as http:
        for field in ({"capability": "x"}, {"cache": [9]}, {"documents": "text"}):
            r = http.post("/v1/chat/completions", json=body | field)
            assert r.status_code == 400, field
            assert r.json()["error"]["type"] == "invalid_request_error"
