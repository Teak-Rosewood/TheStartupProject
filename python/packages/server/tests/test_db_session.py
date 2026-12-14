"""The request's database session commits before the response leaves. Otherwise a client can get
a success, send its next request and not find what it just wrote (which made the browser tests
flaky when two ran at once), or get a success for a write whose commit then fails."""

from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, HTTPException
from tsp.server import Settings, create_app, db_session


class FakeDb:
    """Database.session's contract: commit when the block ends cleanly, roll back on an error."""

    def __init__(self, events: list[str], fail_commit: bool = False):
        self.events = events
        self.fail_commit = fail_commit
        self.opened = 0

    @asynccontextmanager
    async def session(self):
        self.opened += 1
        session = object()
        try:
            yield session
            if self.fail_commit:
                raise RuntimeError("could not serialize access")
            self.events.append("commit")
        except BaseException:
            self.events.append("rollback")
            raise


def make(events: list[str], **kw):
    app = create_app(Settings())
    app.state.db = FakeDb(events, **kw)

    @app.post("/api/write")
    async def write(s=Depends(db_session), again=Depends(db_session)):
        assert s is again  # one session per request
        events.append("endpoint")
        return {"ok": True}

    @app.post("/api/refuse")
    async def refuse(s=Depends(db_session)):
        events.append("endpoint")
        raise HTTPException(409, "taken")

    async def asgi(scope, receive, send):
        async def watch(message):
            if message["type"] == "http.response.start":
                events.append(f"response {message['status']}")
            await send(message)

        await app(scope, receive, watch)

    return app, asgi


async def post(asgi, path: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=asgi, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        return await c.post(path)


async def test_the_write_is_committed_before_the_response_is_sent():
    events: list[str] = []
    app, asgi = make(events)
    r = await post(asgi, "/api/write")
    assert r.status_code == 200
    assert events == ["endpoint", "commit", "response 200"]
    assert app.state.db.opened == 1


async def test_an_error_rolls_back_before_the_error_response():
    events: list[str] = []
    _, asgi = make(events)
    r = await post(asgi, "/api/refuse")
    assert r.status_code == 409
    assert events == ["endpoint", "rollback", "response 409"]


async def test_a_failed_commit_is_an_error_not_a_success():
    events: list[str] = []
    _, asgi = make(events, fail_commit=True)
    r = await post(asgi, "/api/write")
    assert r.status_code == 500
    assert "response 200" not in events
