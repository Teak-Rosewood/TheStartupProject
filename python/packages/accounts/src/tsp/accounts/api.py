"""FastAPI routes and dependencies. User and session dependencies are passed in (no tsp.server import)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Membership, User
from .service import (
    Accounts,
    AccountsError,
    ApiKeyInfo,
    ForbiddenError,
    InviteError,
    InviteLimitError,
    NotFoundError,
    OwnershipError,
)
from .sso import DomainTakenError, Sso, SsoError, record_name

_STATUS = {
    NotFoundError: 404,
    ForbiddenError: 403,
    OwnershipError: 409,
    InviteError: 400,
    InviteLimitError: 429,
    SsoError: 400,
    DomainTakenError: 409,
}


def to_http(e: AccountsError) -> HTTPException:
    return HTTPException(_STATUS.get(type(e), 400), detail={"type": e.code, "message": str(e)})


class OrgIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)


class InviteIn(BaseModel):
    email: EmailStr
    role: str = "member"


class AcceptIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class RoleIn(BaseModel):
    role: str


class KeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    scopes: list[str] = []


class ProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class OrgMembership(BaseModel):
    id: str
    name: str
    slug: str
    role: str = Field(description="owner, admin or member")


class MeOut(BaseModel):
    sub: str
    email: str | None = Field(description="Set only when the identity provider verified it")
    name: str | None
    organizations: list[OrgMembership]


class ProfileOut(BaseModel):
    sub: str
    name: str | None


class OrgOut(OrgMembership):
    plan: str


class MemberOut(BaseModel):
    sub: str
    role: str = Field(description="owner, admin or member")
    email: str | None
    name: str | None


class RoleOut(BaseModel):
    sub: str
    role: str


class InviteOut(BaseModel):
    id: str
    email: str
    role: str
    expires_at: datetime
    token: str = Field(description="Shown once: email it to the invitee or copy the link")


class PendingInviteOut(BaseModel):
    """An invite that has not been accepted, revoked or expired. The token is never listed."""

    id: str
    email: str
    role: str
    created_at: datetime
    expires_at: datetime


class AcceptedOut(BaseModel):
    org_id: str
    role: str


class NewApiKeyOut(BaseModel):
    id: str
    name: str
    scopes: list[str]
    key: str = Field(description="Shown once; only its hash is stored")


class ApiKeyOut(BaseModel):
    id: str
    name: str
    prefix: str
    scopes: list[str]
    last_used_at: datetime | None
    revoked_at: datetime | None


class SsoConnectionIn(BaseModel):
    protocol: str = Field(description="saml or oidc")
    settings: dict[str, str] = Field(
        description="SAML: metadata_url. OIDC: issuer and client_id. All addresses https://."
    )
    default_role: str = Field("member", description="member or admin: the role people join with")


class SsoSwitchesIn(BaseModel):
    enabled: bool | None = None
    required: bool | None = Field(
        None, description="People on the verified domains must sign in through this connection"
    )


class SsoConnectionOut(BaseModel):
    provider: str = Field(description="The identity provider's name at sign-in")
    protocol: str
    settings: dict[str, str]
    default_role: str
    enabled: bool
    required: bool


class SsoDomainIn(BaseModel):
    domain: str = Field(min_length=4, max_length=253)


class SsoDomainOut(BaseModel):
    domain: str
    record_name: str = Field(description="Where to add the TXT record")
    record_value: str = Field(description="The TXT record's value")
    verified_at: datetime | None


def _conn_out(c: Any) -> SsoConnectionOut:
    return SsoConnectionOut(
        provider=c.provider,
        protocol=c.protocol,
        settings=c.settings,
        default_role=c.default_role,
        enabled=c.enabled,
        required=c.required,
    )


def _domain_out(d: Any) -> SsoDomainOut:
    return SsoDomainOut(
        domain=d.domain,
        record_name=record_name(d.domain),
        record_value=d.token,
        verified_at=d.verified_at,
    )


@dataclass
class AccountsApi:
    router: APIRouter
    account: Callable[..., Any]  # dependency: the signed-in local User
    org_member: Callable[[str], Callable[..., Any]]  # dependency factory: org_member("admin")
    api_key: Callable[..., Any]  # dependency: ApiKeyInfo from a customer API key


def build(
    accounts: Accounts,
    user: Callable[..., Any],
    session: Callable[..., Any],
    *,
    sso: Sso | None = None,
) -> AccountsApi:
    """Routes for ``accounts``; pass ``sso`` to add the single sign-on settings routes."""

    async def account(claims: Any = Depends(user), s: AsyncSession = Depends(session)) -> User:
        raw = getattr(claims, "raw", {}) or {}
        u = await accounts.ensure_user(
            s,
            claims.sub,
            email=claims.email or raw.get("email"),
            email_verified=raw.get("email_verified") in (True, "true"),
            name=raw.get("name"),
        )
        if u.deleted_at or u.disabled_at:
            raise HTTPException(
                403, detail={"type": "account_disabled", "message": "this account is disabled"}
            )
        return u

    def org_member(minimum: str = "member") -> Callable[..., Any]:
        async def dep(
            org_id: str, u: User = Depends(account), s: AsyncSession = Depends(session)
        ) -> Membership:
            try:
                return await accounts.require_membership(s, org_id, u.sub, minimum)
            except AccountsError as e:
                raise to_http(e) from e

        return dep

    async def api_key(request: Request, s: AsyncSession = Depends(session)) -> ApiKeyInfo:
        auth = request.headers.get("authorization", "")
        raw = (
            auth[7:] if auth.lower().startswith("bearer ") else request.headers.get("x-api-key", "")
        )
        info = await accounts.verify_api_key(s, raw)
        if info is None:
            raise HTTPException(
                401, detail={"type": "invalid_api_key", "message": "invalid or revoked API key"}
            )
        return info

    r = APIRouter()

    def guard(fn: Callable[..., Any]) -> Callable[..., Any]:
        async def wrapped(*a: Any, **kw: Any) -> Any:
            try:
                return await fn(*a, **kw)
            except AccountsError as e:
                raise to_http(e) from e

        wrapped.__name__ = fn.__name__
        wrapped.__signature__ = __import__("inspect").signature(fn)  # type: ignore[attr-defined]
        return wrapped

    @r.get("/me", response_model=MeOut)
    async def me(u: User = Depends(account), s: AsyncSession = Depends(session)) -> MeOut:
        orgs = await accounts.list_orgs(s, u.sub)
        return MeOut(
            sub=u.sub,
            email=u.email,
            name=u.name,
            organizations=[
                OrgMembership(id=o.id, name=o.name, slug=o.slug, role=role) for o, role in orgs
            ],
        )

    @r.patch("/me", response_model=ProfileOut)
    async def update_me(body: ProfileIn, u: User = Depends(account)) -> ProfileOut:
        u.name = body.name.strip()
        return ProfileOut(sub=u.sub, name=u.name)

    @r.post("/orgs", status_code=201, response_model=OrgMembership)
    @guard
    async def create_org(
        body: OrgIn,
        request: Request,
        u: User = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> OrgMembership:
        org = await accounts.create_org(s, u.sub, body.name, request=request)
        return OrgMembership(id=org.id, name=org.name, slug=org.slug, role="owner")

    @r.get("/orgs", response_model=list[OrgOut])
    async def list_orgs(
        u: User = Depends(account), s: AsyncSession = Depends(session)
    ) -> list[OrgOut]:
        return [
            OrgOut(id=o.id, name=o.name, slug=o.slug, plan=o.plan, role=role)
            for o, role in await accounts.list_orgs(s, u.sub)
        ]

    @r.get("/orgs/{org_id}/members", response_model=list[MemberOut])
    async def members(
        org_id: str,
        m: Membership = Depends(org_member("member")),  # noqa: B008
        s: AsyncSession = Depends(session),
    ) -> list[MemberOut]:
        return [
            MemberOut(sub=mem.user_sub, role=mem.role, email=usr.email, name=usr.name)
            for mem, usr in await accounts.members(s, org_id)
        ]

    @r.patch("/orgs/{org_id}/members/{sub}", response_model=RoleOut)
    @guard
    async def change_role(
        org_id: str,
        sub: str,
        body: RoleIn,
        request: Request,
        u: User = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> RoleOut:
        await accounts.set_role(s, org_id, u.sub, sub, body.role, request=request)
        return RoleOut(sub=sub, role=body.role)

    @r.delete("/orgs/{org_id}/members/{sub}", status_code=204)
    @guard
    async def remove(
        org_id: str,
        sub: str,
        request: Request,
        u: User = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> None:
        await accounts.remove_member(s, org_id, u.sub, sub, request=request)

    @r.post("/orgs/{org_id}/invites", status_code=201, response_model=InviteOut)
    @guard
    async def invite(
        org_id: str,
        body: InviteIn,
        request: Request,
        u: User = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> InviteOut:
        inv, token = await accounts.invite(s, org_id, u.sub, body.email, body.role, request=request)
        # The token is shown once. Email it to the invitee (tsp.notify) or let the inviter copy the link.
        return InviteOut(
            id=inv.id, email=inv.email, role=inv.role, expires_at=inv.expires_at, token=token
        )

    @r.get("/orgs/{org_id}/invites", response_model=list[PendingInviteOut])
    @guard
    async def pending_invites(
        org_id: str,
        u: User = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> list[PendingInviteOut]:
        return [
            PendingInviteOut(
                id=i.id,
                email=i.email,
                role=i.role,
                created_at=i.created_at,
                expires_at=i.expires_at,
            )
            for i in await accounts.pending_invites(s, org_id, u.sub)
        ]

    @r.delete("/orgs/{org_id}/invites/{invite_id}", status_code=204)
    @guard
    async def revoke_invite(
        org_id: str,
        invite_id: str,
        request: Request,
        u: User = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> None:
        await accounts.revoke_invite(s, org_id, u.sub, invite_id, request=request)

    @r.post("/invites/accept", response_model=AcceptedOut)
    @guard
    async def accept(
        body: AcceptIn,
        request: Request,
        u: User = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> AcceptedOut:
        if not u.email:
            raise HTTPException(
                400,
                detail={
                    "type": "email_unknown",
                    "message": "sign in again with an ID token that carries a verified email",
                },
            )
        m = await accounts.accept_invite(s, body.token, u.sub, u.email, request=request)
        return AcceptedOut(org_id=m.org_id, role=m.role)

    @r.post("/orgs/{org_id}/api-keys", status_code=201, response_model=NewApiKeyOut)
    @guard
    async def create_key(
        org_id: str,
        body: KeyIn,
        request: Request,
        u: User = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> NewApiKeyOut:
        key, raw = await accounts.create_api_key(
            s, org_id, u.sub, body.name, body.scopes, request=request
        )
        return NewApiKeyOut(id=key.id, name=key.name, scopes=key.scopes, key=raw)

    @r.get("/orgs/{org_id}/api-keys", response_model=list[ApiKeyOut])
    @guard
    async def list_keys(
        org_id: str, u: User = Depends(account), s: AsyncSession = Depends(session)
    ) -> list[ApiKeyOut]:
        return [
            ApiKeyOut(
                id=k.id,
                name=k.name,
                prefix=k.prefix,
                scopes=k.scopes,
                last_used_at=k.last_used_at,
                revoked_at=k.revoked_at,
            )
            for k in await accounts.list_api_keys(s, org_id, u.sub)
        ]

    @r.delete("/orgs/{org_id}/api-keys/{key_id}", status_code=204)
    @guard
    async def revoke_key(
        org_id: str,
        key_id: str,
        request: Request,
        u: User = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> None:
        await accounts.revoke_api_key(s, org_id, u.sub, key_id, request=request)

    if sso is not None:
        _sso_routes(r, sso, account, session, guard)

    return AccountsApi(r, account, org_member, api_key)


def _sso_routes(
    r: APIRouter,
    sso: Sso,
    account: Callable[..., Any],
    session: Callable[..., Any],
    guard: Callable[..., Any],
) -> None:
    @r.get("/orgs/{org_id}/sso", response_model=SsoConnectionOut | None)
    @guard
    async def get_sso(
        org_id: str, u: User = Depends(account), s: AsyncSession = Depends(session)
    ) -> SsoConnectionOut | None:
        c = await sso.connection(s, org_id, u.sub)
        return None if c is None else _conn_out(c)

    @r.put("/orgs/{org_id}/sso", response_model=SsoConnectionOut)
    @guard
    async def put_sso(
        org_id: str,
        body: SsoConnectionIn,
        request: Request,
        u: User = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> SsoConnectionOut:
        c = await sso.save_connection(
            s,
            org_id,
            u.sub,
            protocol=body.protocol,
            settings=body.settings,
            default_role=body.default_role,
            request=request,
        )
        return _conn_out(c)

    @r.patch("/orgs/{org_id}/sso", response_model=SsoConnectionOut)
    @guard
    async def switch_sso(
        org_id: str,
        body: SsoSwitchesIn,
        request: Request,
        u: User = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> SsoConnectionOut:
        c = await sso.set_switches(
            s, org_id, u.sub, enabled=body.enabled, required=body.required, request=request
        )
        return _conn_out(c)

    @r.delete("/orgs/{org_id}/sso", status_code=204)
    @guard
    async def delete_sso(
        org_id: str,
        request: Request,
        u: User = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> None:
        await sso.delete_connection(s, org_id, u.sub, request=request)

    @r.get("/orgs/{org_id}/sso/domains", response_model=list[SsoDomainOut])
    @guard
    async def list_domains(
        org_id: str, u: User = Depends(account), s: AsyncSession = Depends(session)
    ) -> list[SsoDomainOut]:
        return [_domain_out(d) for d in await sso.domains(s, org_id, u.sub)]

    @r.post("/orgs/{org_id}/sso/domains", status_code=201, response_model=SsoDomainOut)
    @guard
    async def add_domain(
        org_id: str,
        body: SsoDomainIn,
        request: Request,
        u: User = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> SsoDomainOut:
        return _domain_out(await sso.add_domain(s, org_id, u.sub, body.domain, request=request))

    @r.post("/orgs/{org_id}/sso/domains/{domain}/verify", response_model=SsoDomainOut)
    @guard
    async def verify_domain(
        org_id: str,
        domain: str,
        request: Request,
        u: User = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> SsoDomainOut:
        return _domain_out(await sso.verify_domain(s, org_id, u.sub, domain, request=request))

    @r.delete("/orgs/{org_id}/sso/domains/{domain}", status_code=204)
    @guard
    async def remove_domain(
        org_id: str,
        domain: str,
        request: Request,
        u: User = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> None:
        await sso.remove_domain(s, org_id, u.sub, domain, request=request)
