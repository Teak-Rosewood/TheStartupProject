"""Single sign-on per organization (docs/modules/accounts-admin.md#single-sign-on).

An organization owner adds one SAML or OIDC connection and the email domains it covers. A domain
counts only after a DNS TXT record proves the organization controls it, and a verified domain
belongs to one organization, so nobody can route another company's people to their own provider.

Sign-in uses Cognito: each connection is a Cognito identity provider named ``provider``. The web app
asks :meth:`Sso.route` where an email address should sign in; after a sign-in through a connection,
:meth:`Sso.join` adds the person to its organization. A connection's identity provider can claim
any email address, so ``join`` admits only addresses on the organization's own verified domains.
"""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor, record
from tsp.db import all_orgs_scope, rescope_all_orgs, rescope_org, scope_org

from .federation import Federation
from .models import Membership, Org, SsoConnection, SsoDomain
from .service import Accounts, AccountsError, ForbiddenError, NotFoundError

TXT_PREFIX = "_tsp-sso"  # the record goes at _tsp-sso.<domain>
_DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
# Mail providers anyone can sign up to; claiming one would route strangers to your provider.
PUBLIC_MAIL = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "msn.com",
        "yahoo.com",
        "ymail.com",
        "icloud.com",
        "me.com",
        "mac.com",
        "aol.com",
        "proton.me",
        "protonmail.com",
        "zoho.com",
        "gmx.com",
        "mail.com",
        "yandex.com",
        "rediffmail.com",
    }
)

TxtLookup = Callable[[str], Awaitable[list[str]]]


class SsoError(AccountsError):
    code = "invalid_sso"


class DomainTakenError(SsoError):
    code = "domain_taken"


class SsoRequiredError(ForbiddenError):
    """The address is on a domain whose organization requires its own sign-in."""

    code = "sso_required"

    def __init__(self, provider: str) -> None:
        super().__init__("this organization requires signing in through its identity provider")
        self.provider = provider


def _now() -> datetime:
    return datetime.now(UTC)


def normalize_domain(value: str) -> str:
    """Lower-case ASCII form of an email domain; raises SsoError for anything else."""
    d = value.strip().lower().rstrip(".")
    if "@" in d:
        d = d.rsplit("@", 1)[1]
    try:
        d = d.encode("idna").decode("ascii")
    except UnicodeError as e:
        raise SsoError(f"{value!r} is not a domain") from e
    if not _DOMAIN.match(d):
        raise SsoError(f"{value!r} is not a domain")
    if d in PUBLIC_MAIL:
        raise SsoError(f"{d} is a public mail provider; add your company's own domain")
    return d


def email_domain(email: str) -> str | None:
    if "@" not in email:
        return None
    try:
        return normalize_domain(email.rsplit("@", 1)[1])
    except SsoError:
        return None


def _https(value: Any, what: str) -> str:
    url = str(value or "").strip()
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise SsoError(f"{what} must be an https:// address")
    return url


# The user pool takes a metadata file of up to this many characters.
METADATA_MAX = 131_072


def clean_settings(protocol: str, settings: dict[str, Any]) -> dict[str, Any]:
    """The settings a connection keeps, checked. Secrets never go here: an OIDC client secret is
    stored in Secrets Manager by the step that creates the Cognito identity provider."""
    if protocol == "saml":
        xml = str(settings.get("metadata_xml") or "").strip()
        if xml and settings.get("metadata_url"):
            raise SsoError("give the SAML metadata as a URL or as a file, not both")
        if xml:
            if len(xml) > METADATA_MAX or not xml.startswith("<") or "EntityDescriptor" not in xml:
                raise SsoError("the SAML metadata file must be the provider's metadata XML")
            return {"metadata_xml": xml}
        return {"metadata_url": _https(settings.get("metadata_url"), "the SAML metadata URL")}
    if protocol == "oidc":
        client_id = str(settings.get("client_id") or "").strip()
        if not client_id or len(client_id) > 255:
            raise SsoError("the OIDC client ID is required")
        return {
            "issuer": _https(settings.get("issuer"), "the OIDC issuer").rstrip("/"),
            "client_id": client_id,
        }
    raise SsoError("protocol must be saml or oidc")


PROVIDER_PREFIX = "sso-"


def provider_of(raw: dict[str, Any] | None, username: str | None = None) -> str | None:
    """The single sign-on provider a token was issued through, or None for any other sign-in.

    ID tokens carry Cognito's ``identities`` claim (a list, or a JSON string of one); access
    tokens only carry the username, which Cognito sets to ``<provider>_<id>`` for federated
    users. Only provider names this module made (``sso-...``) count."""
    raw = raw or {}
    ids: Any = raw.get("identities")
    if isinstance(ids, str):
        try:
            ids = json.loads(ids)
        except ValueError:
            ids = None
    if isinstance(ids, dict):
        ids = [ids]
    if isinstance(ids, list):
        for i in ids:
            name = i.get("providerName") if isinstance(i, dict) else None
            if isinstance(name, str) and name.startswith(PROVIDER_PREFIX):
                return name
    name = username or raw.get("cognito:username") or raw.get("username")
    if isinstance(name, str) and name.startswith(PROVIDER_PREFIX) and "_" in name:
        return name.split("_", 1)[0]
    return None


def record_name(domain: str) -> str:
    return f"{TXT_PREFIX}.{domain}"


async def dns_txt(name: str) -> list[str]:
    """TXT values at ``name``; an empty list when there are none."""
    import dns.asyncresolver
    import dns.exception
    import dns.resolver

    try:
        answer = await dns.asyncresolver.resolve(name, "TXT", lifetime=5)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer, dns.resolver.NoNameservers):
        return []
    except dns.exception.Timeout as e:
        raise SsoError("DNS did not answer in time; try again") from e
    return [b"".join(r.strings).decode("ascii", "replace") for r in answer]  # type: ignore[attr-defined]


class Sso:
    """Connections, domains, sign-in routing and joining. Org-facing methods need an owner, except
    reading the connection, which an admin may do."""

    def __init__(
        self,
        accounts: Accounts,
        *,
        txt_lookup: TxtLookup = dns_txt,
        federation: Federation | None = None,
    ) -> None:
        """``federation`` keeps the identity provider in the user pool in step with the stored
        connection; without it only the database changes (tests, or a pool set up by hand)."""
        self.accounts = accounts
        self.txt_lookup = txt_lookup
        self.federation = federation

    # -- connection -------------------------------------------------------------------------

    async def connection(
        self, session: AsyncSession, org_id: str, actor_sub: str
    ) -> SsoConnection | None:
        await rescope_org(session, org_id)
        await self.accounts.require_membership(session, org_id, actor_sub, "admin")
        return await self._connection(session, org_id)

    async def _connection(self, session: AsyncSession, org_id: str) -> SsoConnection | None:
        return (
            await session.execute(select(SsoConnection).where(SsoConnection.org_id == org_id))
        ).scalar_one_or_none()

    async def save_connection(
        self,
        session: AsyncSession,
        org_id: str,
        actor_sub: str,
        *,
        protocol: str,
        settings: dict[str, Any],
        default_role: str = "member",
        secret: str | None = None,
        request: Any = None,
    ) -> SsoConnection:
        """Create or change the organization's connection. A new one starts switched off.
        ``secret`` (an OIDC client secret) goes to the user pool only, never into the table."""
        await rescope_org(session, org_id)
        await self.accounts.require_membership(session, org_id, actor_sub, "owner")
        if default_role not in ("member", "admin"):
            raise ForbiddenError("people who sign in with SSO join as member or admin")
        cleaned = clean_settings(protocol, settings)
        conn = await self._connection(session, org_id)
        if conn is None:
            conn = SsoConnection(
                org_id=org_id,
                provider=f"{PROVIDER_PREFIX}{org_id[:24]}",
                protocol=protocol,
                settings=cleaned,
                default_role=default_role,
                required=False,
                enabled=False,
                created_by=actor_sub,
            )
            session.add(conn)
        else:
            conn.protocol, conn.settings, conn.default_role = protocol, cleaned, default_role
            conn.updated_at = _now()
        await session.flush()
        if self.federation is not None:
            await self.federation.put(conn.provider, protocol, cleaned, secret)
        await record(
            session,
            "org.sso_saved",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            protocol=protocol,
            default_role=default_role,
        )
        return conn

    async def set_switches(
        self,
        session: AsyncSession,
        org_id: str,
        actor_sub: str,
        *,
        enabled: bool | None = None,
        required: bool | None = None,
        actor_email: str | None = None,
        actor_provider: str | None = None,
        request: Any = None,
    ) -> SsoConnection:
        """Turn the connection on or off, and require it for the organization's domains. Requiring
        needs it on and at least one verified domain, or nobody could sign in through it. An owner
        whose own address (``actor_email``) is on one of those domains must be signed in through
        the connection (``actor_provider``) to require it, so a broken setup cannot lock them out."""
        await rescope_org(session, org_id)
        await self.accounts.require_membership(session, org_id, actor_sub, "owner")
        conn = await self._connection(session, org_id)
        if conn is None:
            raise NotFoundError("sso connection")
        was_enabled, was_required = conn.enabled, conn.required
        if enabled is not None:
            conn.enabled = enabled
        if required is not None:
            conn.required = required
        if not conn.enabled:
            conn.required = False
        domains = await self._verified(session, org_id) if conn.required else []
        if conn.required and not domains:
            raise SsoError("verify a domain before requiring single sign-on")
        mine = email_domain(actor_email or "")
        if (
            conn.required
            and not was_required
            and mine in {d.domain for d in domains}
            and actor_provider != conn.provider
        ):
            raise SsoError(
                "sign in through your identity provider once before requiring it, "
                "so a mistake in its setup cannot lock you out"
            )
        conn.updated_at = _now()
        await session.flush()
        if self.federation is not None and conn.enabled != was_enabled:
            await self.federation.offer(conn.provider, conn.enabled)
        await record(
            session,
            "org.sso_switched",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            enabled=conn.enabled,
            required=conn.required,
        )
        return conn

    async def delete_connection(
        self, session: AsyncSession, org_id: str, actor_sub: str, *, request: Any = None
    ) -> None:
        await rescope_org(session, org_id)
        await self.accounts.require_membership(session, org_id, actor_sub, "owner")
        conn = await self._connection(session, org_id)
        if conn is None:
            raise NotFoundError("sso connection")
        provider = conn.provider
        await session.delete(conn)
        await session.flush()
        if self.federation is not None:
            await self.federation.delete(provider)
        await record(
            session,
            "org.sso_deleted",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
        )

    # -- domains ----------------------------------------------------------------------------

    async def domains(self, session: AsyncSession, org_id: str, actor_sub: str) -> list[SsoDomain]:
        await rescope_org(session, org_id)
        await self.accounts.require_membership(session, org_id, actor_sub, "admin")
        rows = await session.execute(
            select(SsoDomain).where(SsoDomain.org_id == org_id).order_by(SsoDomain.domain)
        )
        return list(rows.scalars())

    async def _verified(self, session: AsyncSession, org_id: str) -> list[SsoDomain]:
        rows = await session.execute(
            select(SsoDomain).where(SsoDomain.org_id == org_id, SsoDomain.verified_at.is_not(None))
        )
        return list(rows.scalars())

    async def add_domain(
        self,
        session: AsyncSession,
        org_id: str,
        actor_sub: str,
        domain: str,
        *,
        request: Any = None,
    ) -> SsoDomain:
        """Claim a domain. Add a TXT record at :func:`record_name` with the returned token, then
        call :meth:`verify_domain`. Adding the same domain again returns the same claim."""
        await rescope_org(session, org_id)
        await self.accounts.require_membership(session, org_id, actor_sub, "owner")
        d = normalize_domain(domain)
        existing = (
            await session.execute(
                select(SsoDomain).where(SsoDomain.org_id == org_id, SsoDomain.domain == d)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing
        row = SsoDomain(org_id=org_id, domain=d, token=f"tsp-sso={secrets.token_urlsafe(24)}")
        session.add(row)
        await session.flush()
        await record(
            session,
            "org.sso_domain_added",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            domain=d,
        )
        return row

    async def verify_domain(
        self,
        session: AsyncSession,
        org_id: str,
        actor_sub: str,
        domain: str,
        *,
        request: Any = None,
    ) -> SsoDomain:
        """Look for the TXT record now. Raises SsoError while it is missing and DomainTakenError if
        another organization verified the domain first."""
        await rescope_org(session, org_id)
        await self.accounts.require_membership(session, org_id, actor_sub, "owner")
        d = normalize_domain(domain)
        row = (
            await session.execute(
                select(SsoDomain).where(SsoDomain.org_id == org_id, SsoDomain.domain == d)
            )
        ).scalar_one_or_none()
        if row is None:
            raise NotFoundError("domain")
        if row.verified_at is not None:
            return row
        values = await self.txt_lookup(record_name(d))
        if row.token not in (v.strip() for v in values):
            raise SsoError(f"no TXT record at {record_name(d)} with this organization's value yet")
        # One verification of a domain at a time, then look across organizations; the unique index
        # on verified domains backs this up.
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('accounts.sso_domain:' || :d))"), {"d": d}
        )
        await rescope_all_orgs(session)
        taken = (
            await session.execute(
                select(SsoDomain.id).where(
                    SsoDomain.domain == d,
                    SsoDomain.verified_at.is_not(None),
                    SsoDomain.org_id != org_id,
                )
            )
        ).first()
        await rescope_org(session, org_id)
        if taken is not None:
            raise DomainTakenError(f"{d} is already verified by another organization")
        row.verified_at = _now()
        await session.flush()
        await record(
            session,
            "org.sso_domain_verified",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            domain=d,
        )
        return row

    async def remove_domain(
        self,
        session: AsyncSession,
        org_id: str,
        actor_sub: str,
        domain: str,
        *,
        request: Any = None,
    ) -> None:
        await rescope_org(session, org_id)
        await self.accounts.require_membership(session, org_id, actor_sub, "owner")
        d = normalize_domain(domain)
        row = (
            await session.execute(
                select(SsoDomain).where(SsoDomain.org_id == org_id, SsoDomain.domain == d)
            )
        ).scalar_one_or_none()
        if row is None:
            raise NotFoundError("domain")
        await session.delete(row)
        await session.flush()
        conn = await self._connection(session, org_id)
        if conn is not None and conn.required and not await self._verified(session, org_id):
            conn.required = False  # nobody could sign in through a required connection otherwise
        await record(
            session,
            "org.sso_domain_removed",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            domain=d,
        )

    # -- sign-in ----------------------------------------------------------------------------

    async def _by_domain(
        self, session: AsyncSession, domain: str
    ) -> tuple[SsoConnection, SsoDomain] | None:
        await rescope_all_orgs(session)
        row = (
            await session.execute(
                select(SsoConnection, SsoDomain)
                .join(SsoDomain, SsoDomain.org_id == SsoConnection.org_id)
                .join(Org, Org.id == SsoConnection.org_id)
                .where(
                    SsoDomain.domain == domain,
                    SsoDomain.verified_at.is_not(None),
                    SsoConnection.enabled.is_(True),
                    Org.deleted_at.is_(None),
                )
            )
        ).first()
        return None if row is None else (row[0], row[1])

    async def route(self, session: AsyncSession, email: str) -> tuple[str, bool] | None:
        """Where ``email`` signs in: ``(provider, required)`` for an address on a verified domain of
        an organization whose connection is on, else None (the usual sign-in)."""
        d = email_domain(email)
        if d is None:
            return None
        found = await self._by_domain(session, d)
        if found is None:
            return None
        conn, _ = found
        return conn.provider, conn.required

    async def covers(self, session: AsyncSession, provider: str, email: str) -> bool:
        """Whether ``email`` is on a verified domain of the organization whose switched-on
        connection is ``provider``. The caller's organization scope is kept."""
        d = email_domain(email)
        if d is None:
            return False
        async with all_orgs_scope(session):
            found = await self._by_domain(session, d)
        return found is not None and found[0].provider == provider

    async def join(
        self,
        session: AsyncSession,
        sub: str,
        email: str | None,
        provider: str,
        *,
        request: Any = None,
    ) -> Membership:
        """After a sign-in through ``provider``, add the person to its organization (or return their
        membership). Their address must be on one of that organization's verified domains."""
        d = email_domain(email or "")
        found = await self._by_domain(session, d) if d else None
        if found is None or found[0].provider != provider:
            raise ForbiddenError("this address is not on a domain this sign-in covers")
        conn = found[0]
        await scope_org(session, conn.org_id)
        existing = await self.accounts.membership(session, conn.org_id, sub)
        if existing is not None:
            return existing
        m = Membership(org_id=conn.org_id, user_sub=sub, role=conn.default_role)
        session.add(m)
        await session.flush()
        await record(
            session,
            "org.sso_joined",
            actor=Actor(sub),
            target=("org", conn.org_id),
            request=request,
            role=conn.default_role,
        )
        return m

    async def sign_in(
        self,
        session: AsyncSession,
        sub: str,
        email: str | None,
        provider: str | None,
        *,
        request: Any = None,
    ) -> Membership | None:
        """Check a signed-in person against single sign-on, for every authenticated request.

        Signed in through an organization's provider (``provider``, see :func:`provider_of`):
        join that organization, or raise ForbiddenError when the address is not on one of its
        verified domains. Signed in any other way with an address on a domain whose organization
        requires its own sign-in: raise SsoRequiredError. Otherwise nothing happens. The caller's
        organization scope is kept."""
        async with all_orgs_scope(session):
            if provider is not None:
                return await self.join(session, sub, email, provider, request=request)
            routed = await self.route(session, email or "")
            if routed is not None and routed[1]:
                raise SsoRequiredError(routed[0])
        return None

    async def resync(self, session: AsyncSession) -> list[str]:
        """Offer every switched-on connection on the app clients again, and return their
        providers. A deploy that changes an app client resets its providers to the configured
        ones; the API runs this on start so organizations' sign-ins come back by themselves."""
        if self.federation is None:
            return []
        async with all_orgs_scope(session):
            rows = await session.execute(
                select(SsoConnection.provider).where(SsoConnection.enabled.is_(True))
            )
            providers = sorted(rows.scalars())
        for p in providers:
            await self.federation.offer(p, True)
        return providers
