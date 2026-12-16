"""The readers' routes over HTTP, with the response shapes the generated API client is built from."""

from types import SimpleNamespace

import httpx
from engage_support import ORG
from tsp.engage import EngageConfig, Polls, Receipts, build_router
from tsp.server import Settings, create_app, db_session

AX = {"x": {"label": "Would you cook it again?", "min": 0, "max": 10}}


def app_for(db, who):
    async def account():
        return who["u"]

    app = create_app(Settings())
    app.state.db = db
    cfg = EngageConfig(required_onboarding=("welcome",))
    app.include_router(build_router(account, db_session, cfg), prefix="/api")
    return app


async def test_a_reader_sees_their_own_answers_on_each_poll_and_the_aggregate_shape(db):
    who = {"u": SimpleNamespace(sub="u1")}
    async with db.session() as s:
        poll = await Polls(s).create(ORG, "pancakes", "scale1d", AX)
        pid = str(poll.id)
    transport = httpx.ASGITransport(app=app_for(db, who))
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as h:
        params = {"org_id": ORG, "item_id": "pancakes"}
        [listed] = (await h.get("/api/engage/polls", params=params)).json()
        assert listed["id"] == pid and listed["shift"] is None
        assert listed["mine"] == {"before": None, "after": None}

        first = await h.post(f"/api/engage/polls/{pid}/answers", json={"phase": "before", "x": 2})
        assert first.status_code == 201 and first.json() == {"points": 0, "shift": None}
        [listed] = (await h.get("/api/engage/polls", params=params)).json()
        assert listed["mine"]["before"]["x"] == 2 and listed["mine"]["after"] is None

        second = await h.post(f"/api/engage/polls/{pid}/answers", json={"phase": "after", "x": 7})
        assert second.json()["shift"] == [5, None] and second.json()["points"] > 0
        again = await h.post(f"/api/engage/polls/{pid}/answers", json={"phase": "after", "x": 1})
        assert again.status_code == 422 and again.json()["error"]["type"] == "poll_rejected"

        who["u"] = SimpleNamespace(sub="u2")
        [theirs] = (await h.get("/api/engage/polls", params=params)).json()
        assert theirs["mine"] == {"before": None, "after": None}  # never someone else's answers

        agg = (await h.get(f"/api/engage/polls/{pid}/aggregate")).json()
        assert agg == {
            "n_before": 1,
            "n_after": 1,
            "before": None,
            "after": None,
            "mean_shift": None,
            "min_k": 20,
        }


async def test_pings_and_onboarding_answer_with_their_typed_shapes(db):
    who = {"u": SimpleNamespace(sub="u1")}
    async with db.session() as s:
        await Receipts(s).start("u1", ORG, "pancakes", "v1", expected_seconds=60)
    transport = httpx.ASGITransport(app=app_for(db, who))
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as h:
        ping = await h.post(
            "/api/engage/receipts/pancakes/ping",
            json={"org_id": ORG, "dwell": 5, "scroll": 0.5, "reached_end": False},
        )
        assert ping.json() == {"read": False, "points": 0, "badges": [], "streak_week_met": False}
        done = await h.post("/api/engage/onboarding/welcome", params={"org_id": ORG})
        assert done.json()["remaining"] == [] and done.json()["points"] >= 0


async def test_the_readers_own_history_has_a_typed_shape(db):
    who = {"u": SimpleNamespace(sub="u1")}
    async with db.session() as s:
        poll = await Polls(s).create(ORG, "pancakes", "scale1d", AX)
    app = app_for(db, who)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as h:
        await h.post(f"/api/engage/polls/{poll.id}/answers", json={"phase": "before", "x": 2})
        await h.post(f"/api/engage/polls/{poll.id}/answers", json={"phase": "after", "x": 6})
        me = (await h.get("/api/engage/me", params={"org_id": ORG})).json()
    assert set(me) == {"polls", "streak", "points", "badges", "onboarding", "reads"}
    [answered] = me["polls"]
    assert answered["poll_id"] == str(poll.id) and answered["shift"] == [4, None]
    assert answered["before"]["x"] == 2 and answered["after"]["x"] == 6
    assert set(me["streak"]) == {"current", "best", "week", "progress", "goal", "met_this_week"}
    assert me["onboarding"] == {"done": [], "remaining": ["welcome"]} and me["reads"] == 0


def test_the_readers_own_routes_declare_their_responses():
    from tsp.engage import build_submissions_router

    async def account():
        return None

    app = create_app(Settings())
    app.include_router(build_router(account, db_session), prefix="/api")
    app.include_router(build_submissions_router(account, db_session, lambda s: None), prefix="/api")
    spec = app.openapi()

    def response(path):
        return spec["paths"][path]["get"]["responses"]["200"]["content"]["application/json"]

    me = response("/api/engage/me")["schema"]["$ref"].rsplit("/", 1)[1]
    assert set(spec["components"]["schemas"][me]["properties"]) == {
        "polls", "streak", "points", "badges", "onboarding", "reads"
    }  # fmt: skip
    mine = response("/api/engage/me/submissions")["schema"]
    item = mine["items"]["$ref"].rsplit("/", 1)[1]
    assert {"id", "item_id", "status", "reasons", "appeal"} <= set(
        spec["components"]["schemas"][item]["properties"]
    )
