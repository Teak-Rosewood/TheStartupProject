import pytest
from sqlalchemy import select, text
from tsp.accounts import (
    Accounts,
    DomainTakenError,
    ForbiddenError,
    NotFoundError,
    Sso,
    SsoError,
    SsoRequiredError,
    provider_of,
)
from tsp.accounts.models import SsoConnection, SsoDomain
from tsp.accounts.sso import clean_settings, email_domain, normalize_domain, record_name
from tsp.db import scope_all_orgs, scope_org

OWNER, ADMIN, OTHER, NEW = "sub-owner", "sub-admin", "sub-other", "sub-new"
SAML = {"metadata_url": "https://idp.acme.test/metadata.xml"}


class Dns:
    def __init__(self) -> None:
        self.records: dict[str, list[str]] = {}
        self.asked: list[str] = []

    async def __call__(self, name: str) -> list[str]:
        self.asked.append(name)
        return self.records.get(name, [])


@pytest.fixture
def dns():
    return Dns()


@pytest.fixture
def sso(dns):
    return Sso(Accounts(), txt_lookup=dns)


async def org_with_admin(s, sso, name="Acme"):
    acc = sso.accounts
    await acc.ensure_user(s, OWNER, email="owner@acme.test", email_verified=True)
    await acc.ensure_user(s, ADMIN, email="admin@acme.test", email_verified=True)
    org = await acc.create_org(s, OWNER, name)
    inv, token = await acc.invite(s, org.id, OWNER, "admin@acme.test", "admin")
    await acc.accept_invite(s, token, ADMIN, "admin@acme.test")
    return org


async def verified(s, sso, dns, org_id, domain="acme.test"):
    row = await sso.add_domain(s, org_id, OWNER, domain)
    dns.records[record_name(row.domain)] = ["unrelated", row.token]
    return await sso.verify_domain(s, org_id, OWNER, domain)


def test_domains_are_normalized_and_public_mail_is_refused():
    assert normalize_domain(" Acme.TEST. ") == "acme.test"
    assert normalize_domain("ann@acme.test") == "acme.test"
    assert normalize_domain("bücher.de") == "xn--bcher-kva.de"
    for bad in ("", "localhost", "acme", "-acme.test", "acme..test", "gmail.com", "a b.test"):
        with pytest.raises(SsoError):
            normalize_domain(bad)
    assert email_domain("Ann@Sub.Acme.test") == "sub.acme.test"
    assert email_domain("not-an-address") is None


def test_settings_are_checked_and_only_known_keys_kept():
    assert clean_settings("saml", {**SAML, "extra": 1}) == SAML
    assert clean_settings(
        "oidc", {"issuer": "https://login.acme.test/", "client_id": " abc ", "client_secret": "s"}
    ) == {"issuer": "https://login.acme.test", "client_id": "abc"}
    with pytest.raises(SsoError):
        clean_settings("saml", {"metadata_url": "http://idp.acme.test/m.xml"})
    with pytest.raises(SsoError):
        clean_settings("oidc", {"issuer": "https://login.acme.test"})
    with pytest.raises(SsoError):
        clean_settings("ldap", {})


async def test_only_owners_change_sso_and_admins_can_read_it(db, sso):
    async with db.session() as s:
        org = await org_with_admin(s, sso)
        with pytest.raises(ForbiddenError):
            await sso.save_connection(s, org.id, ADMIN, protocol="saml", settings=SAML)
        with pytest.raises(ForbiddenError):
            await sso.add_domain(s, org.id, ADMIN, "acme.test")
        conn = await sso.save_connection(s, org.id, OWNER, protocol="saml", settings=SAML)
        assert (conn.enabled, conn.required, conn.default_role) == (False, False, "member")
        assert conn.provider.startswith("sso-") and len(conn.provider) <= 32
        assert (await sso.connection(s, org.id, ADMIN)).id == conn.id
        with pytest.raises(NotFoundError):  # outsiders do not learn that the org exists
            await sso.connection(s, org.id, OTHER)
        again = await sso.save_connection(
            s,
            org.id,
            OWNER,
            protocol="oidc",
            settings={"issuer": "https://x.test", "client_id": "c"},
        )
        assert again.id == conn.id and again.protocol == "oidc"
        with pytest.raises(ForbiddenError):
            await sso.save_connection(
                s, org.id, OWNER, protocol="saml", settings=SAML, default_role="owner"
            )


async def test_a_domain_counts_only_once_its_txt_record_is_there(db, sso, dns):
    async with db.session() as s:
        org = await org_with_admin(s, sso)
        row = await sso.add_domain(s, org.id, OWNER, "Acme.test")
        assert row.domain == "acme.test" and row.token.startswith("tsp-sso=")
        assert (await sso.add_domain(s, org.id, OWNER, "acme.test")).id == row.id
        with pytest.raises(SsoError, match="no TXT record"):
            await sso.verify_domain(s, org.id, OWNER, "acme.test")
        assert dns.asked == ["_tsp-sso.acme.test"]
        dns.records["_tsp-sso.acme.test"] = [row.token]
        done = await sso.verify_domain(s, org.id, OWNER, "acme.test")
        assert done.verified_at is not None
        assert [d.domain for d in await sso.domains(s, org.id, ADMIN)] == ["acme.test"]


async def test_a_verified_domain_belongs_to_one_organization(db, sso, dns):
    async with db.session() as s:
        first = await org_with_admin(s, sso)
        await verified(s, sso, dns, first.id)
        await sso.accounts.ensure_user(s, OTHER, email="x@rival.test", email_verified=True)
        rival = await sso.accounts.create_org(s, OTHER, "Rival")
        row = await sso.add_domain(s, rival.id, OTHER, "acme.test")  # a claim is allowed
        dns.records[record_name("acme.test")].append(row.token)
        with pytest.raises(DomainTakenError):
            await sso.verify_domain(s, rival.id, OTHER, "acme.test")
        await scope_org(s, rival.id)
        mine = (await s.execute(select(SsoDomain))).scalars().all()
        assert [(d.domain, d.verified_at) for d in mine] == [("acme.test", None)]


async def test_routing_needs_a_verified_domain_and_a_switched_on_connection(db, sso, dns):
    async with db.session() as s:
        org = await org_with_admin(s, sso)
        conn = await sso.save_connection(s, org.id, OWNER, protocol="saml", settings=SAML)
        await sso.add_domain(s, org.id, OWNER, "acme.test")
        assert await sso.route(s, "ann@acme.test") is None  # not verified
        await verified(s, sso, dns, org.id)
        assert await sso.route(s, "ann@acme.test") is None  # connection off
        await sso.set_switches(s, org.id, OWNER, enabled=True)
        assert await sso.route(s, "Ann@ACME.test") == (conn.provider, False)
        assert await sso.route(s, "ann@sub.acme.test") is None
        assert await sso.route(s, "ann@gmail.com") is None
        await sso.set_switches(s, org.id, OWNER, required=True)
        assert await sso.route(s, "ann@acme.test") == (conn.provider, True)
        await sso.set_switches(s, org.id, OWNER, enabled=False)
        assert (conn.enabled, conn.required) == (False, False)


async def test_requiring_sso_needs_a_verified_domain(db, sso, dns):
    async with db.session() as s:
        org = await org_with_admin(s, sso)
        await sso.save_connection(s, org.id, OWNER, protocol="saml", settings=SAML)
        with pytest.raises(SsoError, match="verify a domain"):
            await sso.set_switches(s, org.id, OWNER, enabled=True, required=True)
    async with db.session() as s:
        await verified(s, sso, dns, org.id)
        conn = await sso.set_switches(s, org.id, OWNER, enabled=True, required=True)
        assert conn.required
        await sso.remove_domain(s, org.id, OWNER, "acme.test")
        assert not conn.required  # nobody could sign in through it otherwise


async def test_signing_in_through_the_connection_joins_the_organization(db, sso, dns):
    async with db.session() as s:
        org = await org_with_admin(s, sso)
        conn = await sso.save_connection(
            s, org.id, OWNER, protocol="saml", settings=SAML, default_role="admin"
        )
        await verified(s, sso, dns, org.id)
        await sso.set_switches(s, org.id, OWNER, enabled=True)
        await sso.accounts.ensure_user(s, NEW, email="new@acme.test", email_verified=True)
        m = await sso.join(s, NEW, "new@acme.test", conn.provider)
        assert (m.org_id, m.role) == (org.id, "admin")
        assert (await sso.join(s, NEW, "new@acme.test", conn.provider)).role == "admin"
        # The provider can claim any address; only the organization's own domains get in.
        with pytest.raises(ForbiddenError):
            await sso.join(s, NEW, "new@rival.test", conn.provider)
        with pytest.raises(ForbiddenError):
            await sso.join(s, NEW, "new@acme.test", "sso-somebody-else")
        with pytest.raises(ForbiddenError):
            await sso.join(s, NEW, None, conn.provider)


async def test_sso_rows_are_per_organization(db, sso, dns):
    async with db.session() as s:
        org = await org_with_admin(s, sso)
        await sso.save_connection(s, org.id, OWNER, protocol="saml", settings=SAML)
        await sso.add_domain(s, org.id, OWNER, "acme.test")
    async with db.session() as s:
        await scope_org(s, "someone-else")
        assert (await s.execute(select(SsoConnection))).scalars().all() == []
        assert (await s.execute(select(SsoDomain))).scalars().all() == []
    async with db.session() as s:
        await scope_all_orgs(s)
        count = (await s.execute(text("SELECT count(*) FROM sso_domains"))).scalar_one()
        assert count == 1


async def test_deleting_the_connection_keeps_the_domains(db, sso, dns):
    async with db.session() as s:
        org = await org_with_admin(s, sso)
        await sso.save_connection(s, org.id, OWNER, protocol="saml", settings=SAML)
        await verified(s, sso, dns, org.id)
        await sso.delete_connection(s, org.id, OWNER)
        assert await sso.connection(s, org.id, OWNER) is None
        assert await sso.route(s, "ann@acme.test") is None
        assert len(await sso.domains(s, org.id, OWNER)) == 1
        with pytest.raises(NotFoundError):
            await sso.delete_connection(s, org.id, OWNER)


def test_the_provider_comes_from_the_token():
    ids = [{"providerName": "Google"}, {"providerName": "sso-abc123"}]
    assert provider_of({"identities": ids}) == "sso-abc123"
    assert provider_of({"identities": '[{"providerName": "sso-abc123"}]'}) == "sso-abc123"
    assert provider_of({}, "sso-abc123_9f8e") == "sso-abc123"  # access tokens: the username
    assert provider_of({"cognito:username": "sso-abc123_9f8e"}) == "sso-abc123"
    for raw, user in (
        ({"identities": [{"providerName": "Google"}]}, None),
        ({"identities": "not json"}, None),
        ({}, "Google_12345"),
        ({}, "sso-without-an-id"),
        ({}, None),
        (None, "3f2c-uuid"),
    ):
        assert provider_of(raw, user) is None


async def test_each_sign_in_is_checked_against_the_organization(db, sso, dns):
    async with db.session() as s:
        org = await org_with_admin(s, sso)
        conn = await sso.save_connection(s, org.id, OWNER, protocol="saml", settings=SAML)
        await verified(s, sso, dns, org.id)
        await sso.set_switches(s, org.id, OWNER, enabled=True)
        for sub, email in ((NEW, "new@acme.test"), (OTHER, "other@acme.test")):
            await sso.accounts.ensure_user(s, sub, email=email, email_verified=True)
        await scope_org(s, "")
        # Not required yet: other sign-ins on the domain go on as before.
        assert await sso.sign_in(s, NEW, "new@acme.test", None) is None
        m = await sso.sign_in(s, NEW, "new@acme.test", conn.provider)
        assert m is not None and m.org_id == org.id
        with pytest.raises(ForbiddenError):
            await sso.sign_in(s, OTHER, "other@rival.test", conn.provider)
        await sso.set_switches(s, org.id, OWNER, enabled=True, required=True)
        await scope_org(s, "")
        with pytest.raises(SsoRequiredError) as e:
            await sso.sign_in(s, OTHER, "Other@Acme.test", None)
        assert e.value.provider == conn.provider and e.value.code == "sso_required"
        assert await sso.sign_in(s, OTHER, "other@elsewhere.test", None) is None
        # The caller's organization scope is put back afterwards.
        scope = (await s.execute(text("SELECT current_setting('app.org_id', true)"))).scalar()
        assert scope in ("", None)


async def test_owners_on_the_domain_use_the_connection_before_requiring_it(db, sso, dns):
    async with db.session() as s:
        org = await org_with_admin(s, sso)
        conn = await sso.save_connection(s, org.id, OWNER, protocol="saml", settings=SAML)
        await verified(s, sso, dns, org.id)
        await sso.set_switches(s, org.id, OWNER, enabled=True)
        with pytest.raises(SsoError, match="lock you out"):
            await sso.set_switches(s, org.id, OWNER, required=True, actor_email="owner@acme.test")
        c = await sso.set_switches(
            s,
            org.id,
            OWNER,
            required=True,
            actor_email="owner@acme.test",
            actor_provider=conn.provider,
        )
        assert c.required
        # Already required: other changes do not need the provider again.
        c = await sso.set_switches(s, org.id, OWNER, enabled=True, actor_email="owner@acme.test")
        assert c.required
        # An owner whose address is elsewhere is not locked out by requiring it.
        await sso.set_switches(s, org.id, OWNER, required=False)
        assert (
            await sso.set_switches(s, org.id, OWNER, required=True, actor_email="o@else.test")
        ).required


def test_saml_metadata_as_a_file():
    xml = '<EntityDescriptor xmlns="urn:oasis:names:tc:SAML:2.0:metadata" entityID="x"/>'
    assert clean_settings("saml", {"metadata_xml": f"  {xml}\n"}) == {"metadata_xml": xml}
    with pytest.raises(SsoError, match="not both"):
        clean_settings("saml", {"metadata_xml": xml, "metadata_url": "https://idp.acme.test/m.xml"})
    for bad in ("not xml", "<html></html>", "<EntityDescriptor " + "a" * 131_072 + "/>"):
        with pytest.raises(SsoError, match="metadata XML"):
            clean_settings("saml", {"metadata_xml": bad})
