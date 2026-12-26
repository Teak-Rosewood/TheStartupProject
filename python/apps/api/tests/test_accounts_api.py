import asyncio
import os
from pathlib import Path

import pytest
from api_support import ALL_TABLES, app_db
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import text
from tsp.accounts import Accounts, ApiKeyInfo, Sso
from tsp.accounts import api as accounts_api
from tsp.auth import Claims
from tsp.db import Database, upgrade
from tsp.server import Settings, create_app, current_user, db_session

DB = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
APP_DB = app_db(DB)
MIGRATIONS = Path(__file__).parents[1] / "migrations"
TABLES = ALL_TABLES
ANN, BEA = "aaaaaaaa-0000-0000-0000-00000000000a", "bbbbbbbb-0000-0000-0000-00000000000b"


async def _drop():
    d = Database(DB)
    async with d.session() as s:
        await s.execute(text("ALTER TABLE IF EXISTS audit_log DISABLE TRIGGER USER"))
        await s.execute(text(f"DROP TABLE IF EXISTS {TABLES} CASCADE"))
        await s.execute(text("DROP FUNCTION IF EXISTS tsp_audit_log_immutable() CASCADE"))
    await d.dispose()


@pytest.fixture
def client():
    try:
        asyncio.run(_drop())
    except Exception:
        pytest.skip("local services not running (docker compose up -d)")
    asyncio.run(
        asyncio.to_thread(
            upgrade,
            DB,
            MIGRATIONS,
            modules=["tsp.audit", "tsp.compliance", "tsp.accounts"],
            app_url=APP_DB,
        )
    )
    accounts = Accounts()
    txt: dict[str, list[str]] = {}

    async def lookup(name: str) -> list[str]:
        return txt.get(name, [])

    lookups: list[str] = []

    async def allow(client: str) -> bool:
        lookups.append(client)
        return len(lookups) <= 5

    api = accounts_api.build(
        accounts,
        current_user,
        db_session,
        sso=Sso(accounts, txt_lookup=lookup),
        sso_route_allow=allow,
    )
    app = create_app(Settings(database_url=APP_DB))
    app.include_router(api.router, prefix="/api")
    app.include_router(api.public, prefix="/api")

    @app.get("/api/keyed")
    async def keyed(info: ApiKeyInfo = Depends(api.api_key)):
        return {"org": info.org_id, "scopes": info.scopes}

    who = {"sub": ANN, "email": "ann@example.com", "identities": None, "verified": True}
    app.dependency_overrides[current_user] = lambda: Claims(
        sub=who["sub"],
        token_use="id",
        email=who["email"],
        raw={
            "email": who["email"],
            "email_verified": who["verified"],
            "name": "Someone",
            **({"identities": who["identities"]} if who["identities"] else {}),
        },
    )
    with TestClient(app) as c:
        c.who = who
        c.txt = txt
        c.accounts = accounts
        yield c
    asyncio.run(_drop())


def test_first_request_creates_the_profile(client):
    me = client.get("/api/me").json()
    assert (me["sub"], me["email"], me["organizations"]) == (ANN, "ann@example.com", [])


def test_profile_and_org_routes_declare_their_shapes(client):
    org = client.post("/api/orgs", json={"name": "Acme"}).json()
    assert set(org) == {"id", "name", "slug", "role"}
    assert client.get("/api/orgs").json() == [
        {"id": org["id"], "name": "Acme", "slug": org["slug"], "plan": "free", "role": "owner"}
    ]
    me = client.get("/api/me").json()
    assert me["organizations"] == [
        {"id": org["id"], "name": "Acme", "slug": org["slug"], "role": "owner"}
    ]
    assert client.patch("/api/me", json={"name": " Ann "}).json() == {"sub": ANN, "name": "Ann"}
    assert me["language"] is None
    assert client.put("/api/me/language", json={"language": "hi"}).json() == {"language": "hi"}
    assert client.get("/api/me").json()["language"] == "hi"
    assert client.put("/api/me/language", json={"language": "Hindi!"}).status_code == 422
    paths = client.app.openapi()["paths"]

    def ref(path, method, code="200"):
        schema = paths[path][method]["responses"][code]["content"]["application/json"]["schema"]
        return (schema.get("items") or schema)["$ref"].rsplit("/", 1)[-1]

    assert ref("/api/me", "get") == "MeOut"
    assert ref("/api/me", "patch") == "ProfileOut"
    assert ref("/api/orgs", "post", "201") == "OrgMembership"
    assert ref("/api/orgs", "get") == "OrgOut"


def test_team_flow_end_to_end(client):
    org = client.post("/api/orgs", json={"name": "Acme Inc"}).json()
    assert org["role"] == "owner"
    inv = client.post(
        f"/api/orgs/{org['id']}/invites", json={"email": "bea@example.com", "role": "member"}
    ).json()
    client.who.update(sub=BEA, email="bea@example.com")
    assert client.get("/api/orgs").json() == []
    assert (
        client.get(f"/api/orgs/{org['id']}/members").status_code == 404
    )  # not a member: org is invisible
    assert (
        client.post("/api/invites/accept", json={"token": inv["token"]}).json()["role"] == "member"
    )
    assert {m["sub"] for m in client.get(f"/api/orgs/{org['id']}/members").json()} == {ANN, BEA}
    # a plain member cannot invite or manage keys
    assert (
        client.post(f"/api/orgs/{org['id']}/invites", json={"email": "x@example.com"}).status_code
        == 403
    )
    assert client.post(f"/api/orgs/{org['id']}/api-keys", json={"name": "k"}).status_code == 403
    client.who.update(sub=ANN, email="ann@example.com")
    assert (
        client.patch(f"/api/orgs/{org['id']}/members/{BEA}", json={"role": "admin"}).status_code
        == 200
    )
    assert client.delete(f"/api/orgs/{org['id']}/members/{ANN}").status_code == 409  # last owner


def test_team_routes_declare_their_shapes(client):
    org = client.post("/api/orgs", json={"name": "Acme"}).json()
    base = f"/api/orgs/{org['id']}"
    inv = client.post(f"{base}/invites", json={"email": "bea@example.com"}).json()
    assert set(inv) == {"id", "email", "role", "expires_at", "token"}
    key = client.post(f"{base}/api-keys", json={"name": "ci", "scopes": ["chat"]}).json()
    assert set(key) == {"id", "name", "scopes", "key"}
    (listed,) = client.get(f"{base}/api-keys").json()
    assert set(listed) == {"id", "name", "prefix", "scopes", "last_used_at", "revoked_at"}
    client.who.update(sub=BEA, email="bea@example.com")
    assert client.post("/api/invites/accept", json={"token": inv["token"]}).json() == {
        "org_id": org["id"],
        "role": "member",
    }
    client.who.update(sub=ANN, email="ann@example.com")
    members = {m["sub"]: m for m in client.get(f"{base}/members").json()}
    assert members[BEA] == {
        "sub": BEA,
        "role": "member",
        "email": "bea@example.com",
        "name": "Someone",
        "suspended": False,
    }
    assert client.patch(f"{base}/members/{BEA}", json={"role": "admin"}).json() == {
        "sub": BEA,
        "role": "admin",
    }
    paths = client.app.openapi()["paths"]

    def ref(path, method, code="200"):
        schema = paths[path][method]["responses"][code]["content"]["application/json"]["schema"]
        return (schema.get("items") or schema)["$ref"].rsplit("/", 1)[-1]

    assert ref("/api/orgs/{org_id}/members", "get") == "MemberOut"
    assert ref("/api/orgs/{org_id}/members/{sub}", "patch") == "RoleOut"
    assert ref("/api/orgs/{org_id}/invites", "post", "201") == "InviteOut"
    assert ref("/api/invites/accept", "post") == "AcceptedOut"
    assert ref("/api/orgs/{org_id}/invites", "get") == "PendingInviteOut"
    assert ref("/api/orgs/{org_id}/api-keys", "post", "201") == "NewApiKeyOut"
    assert ref("/api/orgs/{org_id}/api-keys", "get") == "ApiKeyOut"


def test_invites_past_the_daily_cap_are_refused(client, monkeypatch):
    from tsp_api.main import invites_per_day

    assert invites_per_day({}) == 50 and invites_per_day({"INVITES_PER_DAY": "0"}) is None
    org = client.post("/api/orgs", json={"name": "Acme"}).json()
    monkeypatch.setattr(client.accounts, "invites_per_day", 1)
    url = f"/api/orgs/{org['id']}/invites"
    assert client.post(url, json={"email": "a@example.com"}).status_code == 201
    r = client.post(url, json={"email": "b@example.com"})
    assert r.status_code == 429 and r.json()["error"]["type"] == "rate_limited"


def test_invite_for_someone_else_is_refused(client):
    org = client.post("/api/orgs", json={"name": "Acme"}).json()
    inv = client.post(f"/api/orgs/{org['id']}/invites", json={"email": "bea@example.com"}).json()
    client.who.update(sub=BEA, email="mallory@example.com")
    r = client.post("/api/invites/accept", json={"token": inv["token"]})
    assert r.status_code == 400 and r.json()["error"]["type"] == "invalid_invite"


def test_customer_api_keys_authenticate_machine_calls(client):
    org = client.post("/api/orgs", json={"name": "Acme"}).json()
    key = client.post(
        f"/api/orgs/{org['id']}/api-keys", json={"name": "ci", "scopes": ["chat"]}
    ).json()
    raw = key["key"]
    listed = client.get(f"/api/orgs/{org['id']}/api-keys").json()
    assert listed[0]["prefix"] and raw not in str(listed)  # the secret is shown once only
    assert client.get("/api/keyed", headers={"Authorization": f"Bearer {raw}"}).json() == {
        "org": org["id"],
        "scopes": ["chat"],
    }
    assert client.get("/api/keyed", headers={"X-API-Key": raw}).status_code == 200
    assert client.get("/api/keyed").status_code == 401
    client.delete(f"/api/orgs/{org['id']}/api-keys/{key['id']}")
    assert client.get("/api/keyed", headers={"Authorization": f"Bearer {raw}"}).status_code == 401


def test_disabled_accounts_are_locked_out(client):
    client.get("/api/me")

    async def disable():
        from tsp.audit import Actor

        d = Database(DB)
        async with d.session() as s:
            await Accounts().set_disabled(
                s, ANN, True, actor=Actor("staff", "support"), reason="test reason"
            )
        await d.dispose()

    asyncio.run(disable())
    r = client.get("/api/me")
    assert r.status_code == 403 and r.json()["error"]["type"] == "account_disabled"


def test_admins_list_and_revoke_pending_invites(client):
    org = client.post("/api/orgs", json={"name": "Acme"}).json()
    base = f"/api/orgs/{org['id']}"
    first = client.post(f"{base}/invites", json={"email": "bea@example.com"}).json()
    second = client.post(
        f"{base}/invites", json={"email": "cal@example.com", "role": "admin"}
    ).json()
    listed = client.get(f"{base}/invites").json()
    assert [(i["id"], i["email"], i["role"]) for i in listed] == [
        (second["id"], "cal@example.com", "admin"),
        (first["id"], "bea@example.com", "member"),
    ]
    assert all("token" not in i for i in listed)
    assert client.delete(f"{base}/invites/{first['id']}").status_code == 204
    assert [i["id"] for i in client.get(f"{base}/invites").json()] == [second["id"]]
    client.who.update(sub=BEA, email="cal@example.com")
    client.post("/api/invites/accept", json={"token": second["token"]})
    assert client.get(f"{base}/invites").status_code == 200  # Bea joined as an admin
    assert client.get(f"{base}/invites").json() == []


def test_owners_set_up_single_sign_on_and_errors_have_codes(client):
    org = client.post("/api/orgs", json={"name": "Acme"}).json()
    base = f"/api/orgs/{org['id']}/sso"
    assert client.get(base).json() is None
    bad = client.put(base, json={"protocol": "saml", "settings": {"metadata_url": "http://x.test"}})
    assert bad.status_code == 400 and bad.json()["error"]["type"] == "invalid_sso"
    conn = client.put(
        base, json={"protocol": "saml", "settings": {"metadata_url": "https://idp.acme.test/m.xml"}}
    ).json()
    assert conn["provider"].startswith("sso-") and not conn["enabled"]
    d = client.post(f"{base}/domains", json={"domain": "Acme.test"})
    assert d.status_code == 201
    assert d.json()["record_name"] == "_tsp-sso.acme.test"
    assert d.json()["record_value"].startswith("tsp-sso=") and d.json()["verified_at"] is None
    assert client.post(f"{base}/domains", json={"domain": "gmail.com"}).status_code == 400
    r = client.patch(base, json={"enabled": True, "required": True})
    assert r.status_code == 400  # no verified domain yet
    assert client.patch(base, json={"enabled": True}).json()["enabled"] is True
    assert [x["domain"] for x in client.get(f"{base}/domains").json()] == ["acme.test"]
    assert client.delete(f"{base}/domains/acme.test").status_code == 204
    assert client.delete(base).status_code == 204
    client.who.update(sub=BEA, email="bea@example.com")
    assert client.get(base).status_code == 404  # outsiders do not learn that the org exists


def test_sign_in_follows_the_organizations_single_sign_on(client):
    org = client.post("/api/orgs", json={"name": "Acme"}).json()
    base = f"/api/orgs/{org['id']}/sso"
    conn = client.put(
        base,
        json={"protocol": "oidc", "settings": {"issuer": "https://id.acme.test", "client_id": "c"}},
    ).json()
    d = client.post(f"{base}/domains", json={"domain": "acme.test"}).json()
    client.txt[d["record_name"]] = [d["record_value"]]
    assert client.post(f"{base}/domains/acme.test/verify").status_code == 200
    client.patch(base, json={"enabled": True})
    # Signing in through the organization's provider joins it with the default role.
    client.who.update(
        sub="sub-zoe", email="zoe@acme.test", identities=[{"providerName": conn["provider"]}]
    )
    me = client.get("/api/me").json()
    assert [(o["id"], o["role"]) for o in me["organizations"]] == [(org["id"], "member")]
    # The provider cannot bring in addresses outside the organization's domains.
    client.who.update(sub="sub-eve", email="eve@rival.test")
    assert client.get("/api/me").status_code == 403
    # Once required, other sign-ins on the domain are refused with a code the app can act on.
    client.who.update(sub=ANN, email="ann@example.com", identities=None)
    assert client.patch(base, json={"enabled": True, "required": True}).json()["required"]
    client.who.update(sub="sub-bob", email="bob@acme.test")
    r = client.get("/api/me")
    assert r.status_code == 403 and r.json()["error"]["type"] == "sso_required"
    client.who.update(sub=ANN, email="ann@example.com")
    assert client.get("/api/me").status_code == 200
    # The public lookup needs no sign-in and names only the provider.
    client.app.dependency_overrides.pop(current_user)
    r = client.get("/api/public/sso/route", params={"email": "zoe@Acme.test"})
    assert r.json() == {"provider": conn["provider"], "required": True}
    assert client.get("/api/public/sso/route", params={"email": "zoe@else.test"}).json() == {
        "provider": None,
        "required": False,
    }
    for _ in range(4):
        last = client.get("/api/public/sso/route", params={"email": "zoe@acme.test"})
    assert last.status_code == 429 and last.json()["error"]["type"] == "rate_limited"


def test_a_connections_unverified_address_counts_only_on_its_verified_domains(client):
    org = client.post("/api/orgs", json={"name": "Acme"}).json()
    base = f"/api/orgs/{org['id']}/sso"
    conn = client.put(
        base,
        json={
            "protocol": "saml",
            "settings": {"metadata_url": "https://id.acme.test/metadata.xml"},
        },
    ).json()
    d = client.post(f"{base}/domains", json={"domain": "acme.test"}).json()
    client.txt[d["record_name"]] = [d["record_value"]]
    assert client.post(f"{base}/domains/acme.test/verify").status_code == 200
    client.patch(base, json={"enabled": True})
    through = [{"providerName": conn["provider"]}]
    # The user pool marks a SAML address unverified; the organization's own domain is believed.
    client.who.update(sub="sub-zoe", email="zoe@acme.test", identities=through, verified=False)
    me = client.get("/api/me").json()
    assert (me["email"], [o["id"] for o in me["organizations"]]) == ("zoe@acme.test", [org["id"]])
    # Not an address elsewhere, and not an unverified address from any other sign-in.
    client.who.update(sub="sub-eve", email="eve@rival.test")
    assert client.get("/api/me").status_code == 403
    client.who.update(sub="sub-bob", email="bob@acme.test", identities=None)
    me = client.get("/api/me").json()
    assert (me["email"], me["organizations"]) == (None, [])


def test_a_name_the_person_chose_is_kept(client):
    assert client.get("/api/me").json()["name"] == "Someone"
    client.patch("/api/me", json={"name": "Ann"})
    assert client.get("/api/me").json()["name"] == "Ann"


def test_pool_federation_is_off_unless_asked_for():
    from types import SimpleNamespace

    from tsp_api.main import sso_federation

    s = SimpleNamespace(cognito_user_pool_id="pool", auth_client_ids=["web"], aws_region="x")
    assert sso_federation(s, {}) is None
    assert (
        sso_federation(
            SimpleNamespace(**{**vars(s), "cognito_user_pool_id": None}),
            {"TSP_SSO_FEDERATION": "1"},
        )
        is None
    )
    fed = sso_federation(s, {"TSP_SSO_FEDERATION": "1"})
    assert fed is not None and (fed.pool, fed.client_ids) == ("pool", ["web"])
