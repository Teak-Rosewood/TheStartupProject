import os
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from tsp.db import url_as
from tsp.notify import (
    Category,
    Preferences,
    build_preferences_router,
    register_with_compliance,
)
from tsp.server import Settings, create_app, db_session

URL = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
APP_URL = url_as(URL, "tsp_suite_app", "suite-test")

CATS = [
    Category(
        "security",
        "Security alerts",
        defaults=frozenset({"email", "push"}),
        required=frozenset({"email"}),
    ),
    Category(
        "product",
        "Product news",
        defaults=frozenset({"in_app"}),
        channels=frozenset({"email", "in_app"}),
    ),
    Category("billing", "Billing", defaults=frozenset({"email", "in_app"})),
]


@pytest.fixture
def prefs():
    return Preferences(CATS, secret="s3cret")


def test_categories_are_validated():
    with pytest.raises(ValueError, match="among"):
        Category("x", "X", defaults=frozenset({"fax"}))
    with pytest.raises(ValueError, match="channels of the category"):
        Category("x", "X", defaults=frozenset({"sms"}), channels=frozenset({"email"}))
    with pytest.raises(ValueError, match="letters"):
        Category("bad key!", "X")
    with pytest.raises(ValueError):
        Preferences([], secret="x")
    with pytest.raises(ValueError, match="secret"):
        Preferences(CATS, secret="")


async def test_defaults_choices_and_required_channels(db, prefs):
    async with db.session() as s:
        m = await prefs.matrix(s, "u1")
        assert m["security"] == {"email": True, "push": True, "in_app": False, "sms": False}
        assert m["product"] == {"email": False, "in_app": True}  # only the channels it uses
        assert await prefs.allowed(s, "u1", "billing", "email") is True
        assert await prefs.allowed(s, "u1", "product", "sms") is False  # never sent that way
        await prefs.set(s, "u1", "billing", "email", False)
        await prefs.set(s, "u1", "product", "email", True)
        await prefs.set(s, "u1", "product", "email", True)  # idempotent
        with pytest.raises(ValueError, match="cannot be switched off"):
            await prefs.set(s, "u1", "security", "email", False)
        with pytest.raises(ValueError, match="not sent by"):
            await prefs.set(s, "u1", "product", "sms", True)
        with pytest.raises(KeyError):
            await prefs.allowed(s, "u1", "nope", "email")
    async with db.session() as s:
        assert await prefs.allowed(s, "u1", "billing", "email") is False
        assert await prefs.channels_for(s, "u1", "billing") == ["in_app"]
        assert await prefs.channels_for(s, "u1", "product") == ["email", "in_app"]
        assert await prefs.allowed(s, "u2", "billing", "email") is True  # other people unaffected
        await prefs.reset(s, "u1")
    async with db.session() as s:
        assert await prefs.allowed(s, "u1", "billing", "email") is True


async def test_set_many_is_all_or_nothing(db, prefs):
    async with db.session() as s:
        with pytest.raises(ValueError):
            await prefs.set_many(
                s, "u1", {"billing": {"email": False}, "security": {"email": False}}
            )
        assert await prefs.allowed(s, "u1", "billing", "email") is True
        await prefs.set_many(s, "u1", {"billing": {"email": False, "in_app": False}})
        assert await prefs.channels_for(s, "u1", "billing") == []


async def test_unsubscribe_tokens_switch_off_one_cell_and_cannot_be_forged(db, prefs):
    async with db.session() as s:
        token = prefs.unsubscribe_token("u1", "billing", "email")
        assert prefs.read_token(token) == ("u1", "billing", "email")
        assert prefs.read_token(token[:-2] + "00") is None
        assert prefs.read_token("nonsense") is None
        assert Preferences(CATS, secret="other").read_token(token) is None
        assert await prefs.unsubscribe(s, token) == ("billing", "email")
        assert await prefs.allowed(s, "u1", "billing", "email") is False
        assert await prefs.allowed(s, "u1", "billing", "in_app") is True
        assert (
            await prefs.unsubscribe(s, prefs.unsubscribe_token("u1", "security", "email")) is None
        )
        assert await prefs.allowed(s, "u1", "security", "email") is True


async def test_export_and_erasure_include_choices(db, prefs):
    exporters, erasers = {}, {}
    comp = SimpleNamespace(
        register_exporter=lambda n, f: exporters.update({n: f}),
        register_eraser=lambda n, f: erasers.update({n: f}),
    )

    async def email_of(session, sub):
        return None

    register_with_compliance(comp, email_of)
    async with db.session() as s:
        await prefs.set(s, "u1", "billing", "email", False)
    async with db.session() as s:
        data = await exporters["notifications"](s, "u1")
        assert data["notification_choices"] == [
            {"category": "billing", "channel": "email", "enabled": False}
        ]
        await erasers["notifications"](s, "u1")
    async with db.session() as s:
        assert (await exporters["notifications"](s, "u1"))["notification_choices"] == []


async def test_http_matrix_and_unsubscribe_link(db, prefs):
    async def account():
        return SimpleNamespace(sub="u1", email="a@example.com")

    app = create_app(Settings(database_url=APP_URL))
    app.include_router(build_preferences_router(prefs, account, db_session), prefix="/api")
    with TestClient(app) as c:
        got = c.get("/api/me/notification-preferences").json()
        assert [x["key"] for x in got] == ["security", "product", "billing"]
        assert got[0]["required"] == ["email"] and got[2]["channels"]["email"] is True
        r = c.put(
            "/api/me/notification-preferences", json={"changes": {"billing": {"email": False}}}
        )
        assert r.status_code == 200 and r.json()[2]["channels"]["email"] is False
        bad = c.put(
            "/api/me/notification-preferences", json={"changes": {"security": {"email": False}}}
        )
        assert bad.status_code == 422 and bad.json()["error"]["type"] == "invalid_preference"
        assert (
            c.put(
                "/api/me/notification-preferences", json={"changes": {"nope": {"email": True}}}
            ).status_code
            == 422
        )
        token = prefs.unsubscribe_token("u1", "billing", "in_app")
        page = c.get("/api/notifications/unsubscribe", params={"token": token})
        assert page.status_code == 200 and "Billing" in page.text
        assert (
            c.get("/api/me/notification-preferences").json()[2]["channels"]["in_app"] is True
        )  # GET changes nothing
        assert "no longer" in c.post("/api/notifications/unsubscribe", params={"token": token}).text
        assert c.get("/api/me/notification-preferences").json()[2]["channels"]["in_app"] is False
        assert (
            c.post("/api/notifications/unsubscribe", params={"token": "bad.token"}).status_code
            == 400
        )
