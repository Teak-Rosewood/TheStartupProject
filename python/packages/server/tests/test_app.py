import os
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, Request
from fastapi.testclient import TestClient
from tsp.auth import Claims
from tsp.server import Settings, create_app, current_user, require_groups

ISS = "https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_T"
SECRET = "s" * 32


def base(**kw) -> Settings:
    return Settings(origin_verify=SECRET, **kw)


def edge(extra=None):
    return {"X-Origin-Verify": SECRET, **(extra or {})}


def test_health_is_exempt_from_origin_check_but_everything_else_is_not():
    with TestClient(create_app(base())) as c:
        assert c.get("/api/health").json() == {"status": "ok"}
        r = c.get("/api/ready")
        assert r.status_code == 403 and r.json()["error"]["type"] == "forbidden"
        assert c.get("/api/ready", headers={"X-Origin-Verify": "wrong"}).status_code == 403
        assert c.get("/api/ready", headers=edge()).status_code == 200


def test_no_origin_secret_means_open():
    with TestClient(create_app(Settings())) as c:
        assert c.get("/api/ready").status_code == 200


def test_request_id_header_and_error_envelope():
    app = create_app(Settings())
    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.get("/api/nope", headers={"x-request-id": "abc"})
        assert r.status_code == 404 and r.json()["error"]["type"] == "http_error"
        assert r.headers["x-request-id"] == "abc"

        @app.get("/api/boom")
        async def boom():
            raise RuntimeError("secret detail")

        r = c.get("/api/boom")
        assert r.status_code == 500 and "secret detail" not in r.text


def test_validation_error_envelope():
    app = create_app(Settings())

    @app.get("/api/n")
    async def n(x: int):
        return {"x": x}

    with TestClient(app) as c:
        r = c.get("/api/n?x=abc")
        assert r.status_code == 422 and r.json()["error"]["type"] == "invalid_request"


@pytest.fixture
def authed():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = {
        **jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True),
        "kid": "k",
        "alg": "RS256",
    }
    app = create_app(Settings(auth_issuer=ISS, auth_client_ids=["cid"]))

    @app.get("/api/me")
    async def me(user: Claims = Depends(current_user)):
        return {"sub": user.sub}

    @app.get("/api/admin")
    async def admin(user: Claims = Depends(require_groups("admin"))):
        return {"sub": user.sub}

    def tok(groups):
        now = int(time.time())
        return jwt.encode(
            {
                "sub": "u1",
                "iss": ISS,
                "exp": now + 300,
                "token_use": "access",
                "client_id": "cid",
                "cognito:groups": groups,
            },
            key,
            algorithm="RS256",
            headers={"kid": "k"},
        )

    with TestClient(app) as c:
        c.app.state.verifier._http = httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"keys": [jwk]}))
        )
        yield c, tok


def test_auth_dependency(authed):
    c, tok = authed
    assert c.get("/api/me").status_code == 401
    assert c.get("/api/me", headers={"Authorization": "Bearer junk"}).status_code == 401
    r = c.get("/api/me", headers={"Authorization": f"Bearer {tok([])}"})
    assert r.status_code == 200 and r.json() == {"sub": "u1"}


def test_group_check(authed):
    c, tok = authed
    assert (
        c.get("/api/admin", headers={"Authorization": f"Bearer {tok(['user'])}"}).status_code == 403
    )
    assert (
        c.get("/api/admin", headers={"Authorization": f"Bearer {tok(['admin'])}"}).status_code
        == 200
    )


def test_auth_not_configured_is_503():
    app = create_app(Settings())

    @app.get("/api/me")
    async def me(user: Claims = Depends(current_user)):
        return {}

    with TestClient(app) as c:
        assert c.get("/api/me", headers={"Authorization": "Bearer x"}).status_code == 503


def test_ready_checks_real_dependencies():
    s = Settings(
        database_url=os.environ.get(
            "TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test"
        ),
        cache_url=os.environ.get("TSP_TEST_CACHE_URL", "redis://127.0.0.1:56379/0"),
    )
    with TestClient(create_app(s)) as c:
        r = c.get("/api/ready")
        if r.status_code != 200:
            pytest.skip(f"local services not running: {r.json()}")
        assert r.json()["checks"] == {"db": "ok", "cache": "ok"}
    bad = Settings(cache_url="redis://127.0.0.1:1/0")
    with TestClient(create_app(bad)) as c:
        r = c.get("/api/ready")
        assert r.status_code == 503 and r.json()["checks"]["cache"] == "fail"


def test_settings_from_env():
    s = Settings.from_env(
        {
            "TSP_ENV": "prod",
            "AUTH_CLIENT_IDS": "a, b",
            "CORS_ORIGINS": "https://x.com",
            "DATABASE_URL": "",
        }
    )
    assert (
        s.env == "prod" and s.auth_client_ids == ["a", "b"] and s.cors_origins == ["https://x.com"]
    )
    assert s.database_url is None


def test_database_url_built_from_injected_parts():
    s = Settings.from_env(
        {"DB_HOST": "10.0.0.5", "DB_USER": "app", "DB_PASSWORD": "p@ss/w:rd", "DB_NAME": "db"}
    )
    assert s.database_url == "postgresql://app:p%40ss%2Fw%3Ard@10.0.0.5:5432/db"
    assert (
        Settings.from_env({"DATABASE_URL": "postgresql://x", "DB_HOST": "h"}).database_url
        == "postgresql://x"
    )
    assert Settings.from_env({"DB_HOST": "h"}).database_url is None


def test_migration_owner_url_is_separate_from_the_app_role():
    parts = {"DB_HOST": "h", "DB_NAME": "db", "DB_USER": "tsp_app", "DB_PASSWORD": "a"}
    s = Settings.from_env({**parts, "DB_MIGRATE_USER": "app", "DB_MIGRATE_PASSWORD": "o/w"})
    assert s.database_url == "postgresql://tsp_app:a@h:5432/db"
    assert s.migration_database_url == "postgresql://app:o%2Fw@h:5432/db"
    assert Settings.from_env(parts).migration_database_url is None
    assert (
        Settings.from_env({"MIGRATION_DATABASE_URL": "postgresql://o"}).migration_database_url
        == "postgresql://o"
    )
    assert "o%2Fw" not in repr(s)


def test_structured_http_errors_keep_their_fields():
    from fastapi import HTTPException

    app = create_app(Settings())

    @app.get("/api/gate")
    async def gate():
        raise HTTPException(
            403,
            detail={
                "type": "consent_required",
                "message": "accept",
                "documents": [{"id": "terms"}],
            },
        )

    with TestClient(app) as c:
        r = c.get("/api/gate")
        assert r.status_code == 403
        assert r.json()["error"] == {
            "type": "consent_required",
            "message": "accept",
            "documents": [{"id": "terms"}],
        }


def test_request_id_is_available_to_handlers():
    from fastapi import Request

    app = create_app(Settings())

    @app.get("/api/rid")
    async def rid(request: Request):
        return {"rid": request.state.request_id}

    with TestClient(app) as c:
        assert c.get("/api/rid", headers={"x-request-id": "abc123"}).json() == {"rid": "abc123"}


async def test_warns_when_the_app_role_would_skip_row_level_security(caplog):
    from tsp.db import Database
    from tsp.server.app import warn_if_rls_bypassed

    db = Database(
        os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
    )
    try:
        await db.ping()
    except Exception:
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    try:
        assert "is a superuser" in await warn_if_rls_bypassed(db)  # the test user is the owner
        assert "row-level security is not enforced" in caplog.text
    finally:
        await db.dispose()
    unreachable = Database("postgresql://x:y@127.0.0.1:1/none")
    assert await warn_if_rls_bypassed(unreachable) == []
    await unreachable.dispose()


def _who(app):
    @app.get("/api/who")
    async def who(request: Request):
        return {"ip": request.client.host if request.client else None, "scheme": request.url.scheme}


def test_the_client_address_is_the_one_the_edge_appended():
    app = create_app(Settings())
    _who(app)
    with TestClient(app) as c:
        # The client sent 198.51.100.66; CloudFront appended the viewer it saw, 203.0.113.5.
        r = c.get("/api/who", headers={"x-forwarded-for": "198.51.100.66, 203.0.113.5"})
        assert r.json()["ip"] == "203.0.113.5"
        r = c.get("/api/who", headers={"x-forwarded-for": "[2001:db8::1]:443"})
        assert r.json()["ip"] == "2001:db8::1"
        r = c.get("/api/who", headers={"x-forwarded-for": "203.0.113.5:5000"})
        assert r.json()["ip"] == "203.0.113.5"
        assert c.get("/api/who").json()["ip"] == "testclient"
        r = c.get("/api/who", headers={"x-forwarded-proto": "ftp, https"})
        assert r.json()["scheme"] == "https"
        assert c.get("/api/who", headers={"x-forwarded-proto": "gopher"}).json()["scheme"] == "http"


def test_more_hops_or_none():
    app = create_app(Settings(trusted_proxy_hops=2))
    _who(app)
    with TestClient(app) as c:
        xff = "198.51.100.66, 203.0.113.5, 10.0.1.9"
        assert c.get("/api/who", headers={"x-forwarded-for": xff}).json()["ip"] == "203.0.113.5"
    app = create_app(Settings(trusted_proxy_hops=0))
    _who(app)
    with TestClient(app) as c:
        r = c.get("/api/who", headers={"x-forwarded-for": "198.51.100.66"})
        assert r.json()["ip"] == "testclient"


def test_trusted_proxy_hops_from_the_environment():
    assert Settings.from_env({}).trusted_proxy_hops == 1
    assert Settings.from_env({"TSP_TRUSTED_PROXY_HOPS": "2"}).trusted_proxy_hops == 2
    assert Settings.from_env({"TSP_TRUSTED_PROXY_HOPS": "0"}).trusted_proxy_hops == 0


def _echo(app):
    @app.post("/api/echo")
    async def echo(body: dict):
        return {"n": len(body.get("text", ""))}

    @app.post("/api/raw")
    async def raw(request: Request):
        return {"n": len(await request.body())}


def test_request_bodies_over_the_cap_get_413():
    app = create_app(Settings(max_body_bytes=1000))
    _echo(app)
    with TestClient(app) as c:
        assert c.post("/api/echo", json={"text": "x" * 900}).json() == {"n": 900}
        r = c.post("/api/echo", json={"text": "x" * 2000})
        assert r.status_code == 413 and r.json()["error"]["type"] == "payload_too_large"

        # No Content-Length (chunked): counted as it arrives, through the app's own error body.
        def chunks(n):
            for _ in range(n):
                yield b"y" * 300

        r = c.post("/api/raw", content=chunks(5))
        assert r.status_code == 413 and r.json()["error"]["type"] == "payload_too_large"
        r = c.post("/api/echo", content=(b for b in [b'{"text": "', b"x" * 2000, b'"}']))
        assert r.status_code == 413
        assert c.post("/api/raw", content=chunks(3)).json() == {"n": 900}
        r = c.post("/api/raw", content=b"z", headers={"content-length": "nope"})
        assert r.status_code == 400


def test_the_body_cap_defaults_to_one_mebibyte_and_can_be_turned_off():
    assert Settings.from_env({}).max_body_bytes == 1024 * 1024
    assert Settings.from_env({"TSP_MAX_BODY_BYTES": "0"}).max_body_bytes == 0
    app = create_app(Settings(max_body_bytes=0))
    _echo(app)
    with TestClient(app) as c:
        assert c.post("/api/raw", content=b"x" * 2_000_000).json() == {"n": 2_000_000}


def test_an_unhandled_error_still_names_the_request():
    app = create_app(Settings())

    @app.get("/api/boom")
    async def boom():
        raise RuntimeError("secret detail")

    client = TestClient(app, raise_server_exceptions=False)
    r = client.get("/api/boom", headers={"x-request-id": "r500"})
    assert r.status_code == 500 and r.headers["x-request-id"] == "r500"
    assert r.json()["error"]["request_id"] == "r500" and "secret" not in r.text
