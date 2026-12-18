import pytest
from test_sso import OWNER, SAML, Dns, org_with_admin, verified
from tsp.accounts import Accounts, Sso
from tsp.accounts.federation import CognitoFederation, offered, provider_request


class NotFound(Exception):
    pass


class FakeCognito:
    """Just enough of the cognito-idp client, recording what was asked."""

    class exceptions:
        ResourceNotFoundException = NotFound

    def __init__(self) -> None:
        self.providers: dict[str, dict] = {}
        self.clients = {
            "web": {
                "ClientName": "web",
                "CallbackURLs": ["https://app.test/"],
                "SupportedIdentityProviders": ["COGNITO", "Google"],
                "ClientId": "web",
            }
        }
        self.calls: list[str] = []

    def client(self, *_a, **_kw):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_a):
        return None

    async def describe_identity_provider(self, UserPoolId, ProviderName):
        if ProviderName not in self.providers:
            raise NotFound
        return {"IdentityProvider": self.providers[ProviderName]}

    async def create_identity_provider(self, UserPoolId, **req):
        self.calls.append("create")
        self.providers[req["ProviderName"]] = req

    async def update_identity_provider(self, UserPoolId, **req):
        self.calls.append("update")
        assert "ProviderType" not in req  # Cognito refuses it on update
        self.providers[req["ProviderName"]].update(req)

    async def delete_identity_provider(self, UserPoolId, ProviderName):
        self.calls.append("delete")
        if self.providers.pop(ProviderName, None) is None:
            raise NotFound

    async def describe_user_pool_client(self, UserPoolId, ClientId):
        return {"UserPoolClient": dict(self.clients[ClientId])}

    async def update_user_pool_client(self, UserPoolId, ClientId, **update):
        assert "ClientId" not in update and "ClientSecret" not in update
        self.clients[ClientId] = {**update, "ClientId": ClientId}


def test_the_provider_request_follows_the_protocol():
    saml = provider_request("sso-a", "saml", SAML, None)
    assert saml["ProviderType"] == "SAML"
    assert saml["ProviderDetails"]["MetadataURL"] == SAML["metadata_url"]
    oidc = provider_request("sso-a", "oidc", {"issuer": "https://id.test", "client_id": "c"}, "s")
    assert oidc["ProviderDetails"]["client_secret"] == "s"
    assert oidc["ProviderDetails"]["oidc_issuer"] == "https://id.test"
    kept = provider_request("sso-a", "oidc", {"issuer": "https://id.test", "client_id": "c"}, None)
    assert "client_secret" not in kept["ProviderDetails"]  # an update keeps the stored one
    assert offered(["COGNITO", "sso-a"], "sso-a", True) == ["COGNITO", "sso-a"]
    assert offered(["COGNITO"], "sso-a", True) == ["COGNITO", "sso-a"]
    assert offered(["COGNITO", "sso-a"], "sso-a", False) == ["COGNITO"]


async def test_the_pool_follows_the_connection(db):
    cognito = FakeCognito()
    fed = CognitoFederation("pool", ["web"], session=cognito)
    dns = Dns()
    sso = Sso(Accounts(), txt_lookup=dns, federation=fed)
    async with db.session() as s:
        org = await org_with_admin(s, sso)
        conn = await sso.save_connection(s, org.id, OWNER, protocol="saml", settings=SAML)
        await sso.save_connection(s, org.id, OWNER, protocol="saml", settings=SAML)
        assert cognito.calls == ["create", "update"]
        web = cognito.clients["web"]
        assert conn.provider not in web["SupportedIdentityProviders"]  # off until switched on
        await verified(s, sso, dns, org.id)
        await sso.set_switches(s, org.id, OWNER, enabled=True)
        web = cognito.clients["web"]
        assert web["SupportedIdentityProviders"] == ["COGNITO", "Google", conn.provider]
        assert web["CallbackURLs"] == ["https://app.test/"]  # the rest of the client is kept
        await sso.set_switches(s, org.id, OWNER, enabled=False)
        assert conn.provider not in cognito.clients["web"]["SupportedIdentityProviders"]
        await sso.delete_connection(s, org.id, OWNER)
        assert conn.provider not in cognito.providers and cognito.calls[-1] == "delete"
    await fed.delete(conn.provider)  # already gone: nothing to do


async def test_a_pool_refusal_leaves_the_connection_unsaved(db):
    class Refusing(FakeCognito):
        async def create_identity_provider(self, UserPoolId, **req):
            raise RuntimeError("InvalidParameterException")

    sso = Sso(
        Accounts(), txt_lookup=Dns(), federation=CognitoFederation("p", ["web"], session=Refusing())
    )
    async with db.session() as s:
        org = await org_with_admin(s, sso)
    with pytest.raises(RuntimeError):
        async with db.session() as s:
            await sso.save_connection(s, org.id, OWNER, protocol="saml", settings=SAML)
    async with db.session() as s:
        assert await sso.connection(s, org.id, OWNER) is None


async def test_switched_on_connections_are_offered_again_after_a_reset(db):
    cognito = FakeCognito()
    dns = Dns()
    sso = Sso(
        Accounts(), txt_lookup=dns, federation=CognitoFederation("p", ["web"], session=cognito)
    )
    async with db.session() as s:
        org = await org_with_admin(s, sso)
        conn = await sso.save_connection(s, org.id, OWNER, protocol="saml", settings=SAML)
        await verified(s, sso, dns, org.id)
        await sso.set_switches(s, org.id, OWNER, enabled=True)
    cognito.clients["web"]["SupportedIdentityProviders"] = ["COGNITO", "Google"]  # a deploy
    async with db.session() as s:
        assert await sso.resync(s) == [conn.provider]
    assert cognito.clients["web"]["SupportedIdentityProviders"][-1] == conn.provider
    async with db.session() as s:
        assert await Sso(Accounts()).resync(s) == []  # no pool: nothing to do


def test_saml_metadata_file_goes_to_the_pool_as_a_file():
    xml = '<EntityDescriptor entityID="x"/>'
    req = provider_request("sso-o1", "saml", {"metadata_xml": xml}, None)
    assert req["ProviderDetails"] == {"MetadataFile": xml, "IDPSignout": "false"}
