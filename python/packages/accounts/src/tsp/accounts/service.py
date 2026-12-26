from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor, record
from tsp.db import all_orgs_scope, org_scope, rescope_all_orgs, rescope_org, scope_org

from .models import ApiKey, Invite, Membership, Org, SsoConnection, User

ROLES = ("member", "admin", "owner")  # increasing privilege
_KEY = re.compile(r"^tsp_([0-9a-f]{8})_([A-Za-z0-9_-]{20,})$")


class AccountsError(Exception):
    """Base class; ``code`` is a stable machine-readable reason."""

    code = "accounts_error"


class NotFoundError(AccountsError):
    code = "not_found"


class ForbiddenError(AccountsError):
    code = "forbidden"


class OwnershipError(AccountsError):
    code = "ownership"


class InviteError(AccountsError):
    code = "invalid_invite"


class InviteLimitError(AccountsError):
    """The organization sent its invites for the day (``Accounts(invites_per_day=)``)."""

    code = "rate_limited"


def has_role(role: str, minimum: str) -> bool:
    return ROLES.index(role) >= ROLES.index(minimum)


@dataclass(frozen=True)
class ApiKeyInfo:
    id: str
    org_id: str
    name: str
    scopes: list[str]


def _now() -> datetime:
    return datetime.now(UTC)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "org"


class _Compliance(Protocol):
    def register_exporter(
        self, name: str, fn: Callable[[AsyncSession, str], Awaitable[Any]]
    ) -> None: ...

    def register_eraser(
        self, name: str, fn: Callable[[AsyncSession, str], Awaitable[None]], *, last: bool = False
    ) -> None: ...

    def register_evidence(
        self, name: str, fn: Callable[[AsyncSession, Any], Awaitable[Any]]
    ) -> None: ...


class SeatLimitError(AccountsError):
    """The organization has as many members and open invites as its plan has seats."""

    code = "seat_limit"


class Accounts:
    """``seat_limit_hook(session, org_id)`` returns the most members the organization may have, or
    ``None`` for no limit (a plan's seats). Members plus open invites count against it.

    ``invite_hook(session, invite, token, org)`` and ``user_created_hook(session, user)`` let the app send
    email without this module knowing about it. Those two are best effort: a failure is logged, never raised.

    ``member_offboarded_hook(session, org_id, sub)`` runs when a member is offboarded, to end what
    this module cannot see (their sign-in sessions elsewhere); a failure fails the offboarding.

    ``org_closed_hook(session, org_id, sub)`` is not: it stops what an organization closing with its only
    member would go on costing (a subscription), so a failure there fails the deletion, to be retried."""

    def __init__(
        self,
        *,
        invite_ttl: timedelta = timedelta(days=7),
        touch_interval: timedelta = timedelta(minutes=5),
        invite_hook: Callable[[AsyncSession, Invite, str, Org], Awaitable[None]] | None = None,
        user_created_hook: Callable[[AsyncSession, User], Awaitable[None]] | None = None,
        org_closed_hook: Callable[[AsyncSession, str, str], Awaitable[None]] | None = None,
        invites_per_day: int | None = 50,
        seat_limit_hook: Callable[[AsyncSession, str], Awaitable[int | None]] | None = None,
        member_offboarded_hook: Callable[[AsyncSession, str, str], Awaitable[None]] | None = None,
    ):
        """``invites_per_day`` caps the invites one organization creates in any 24 hours, since
        each one can send an email to any address; ``None`` turns the cap off."""
        if invites_per_day is not None and invites_per_day < 1:
            raise ValueError("invites_per_day must be at least 1, or None for no cap")
        self.invites_per_day = invites_per_day
        self.invite_ttl = invite_ttl
        self.touch_interval = touch_interval
        self.invite_hook = invite_hook
        self.user_created_hook = user_created_hook
        self.org_closed_hook = org_closed_hook
        self.seat_limit_hook = seat_limit_hook
        self.member_offboarded_hook = member_offboarded_hook

    async def seats(self, session: AsyncSession, org_id: str) -> tuple[int, int | None]:
        """Seats in use (members plus open invites) and the limit, ``None`` when there is none."""
        members = (
            await session.execute(
                select(func.count()).select_from(Membership).where(Membership.org_id == org_id)
            )
        ).scalar_one()
        open_invites = (
            await session.execute(
                select(func.count())
                .select_from(Invite)
                .where(
                    Invite.org_id == org_id,
                    Invite.accepted_at.is_(None),
                    Invite.revoked_at.is_(None),
                    Invite.expires_at > _now(),
                )
            )
        ).scalar_one()
        limit = await self.seat_limit_hook(session, org_id) if self.seat_limit_hook else None
        return members + open_invites, limit

    @staticmethod
    async def _lock_seats(session: AsyncSession, org_id: str) -> None:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('accounts.seats:' || :o))"), {"o": org_id}
        )

    @staticmethod
    async def _hook(
        session: AsyncSession, fn: Callable[..., Awaitable[None]] | None, *args: Any
    ) -> None:
        if fn is None:
            return
        try:
            async with session.begin_nested():
                await fn(session, *args)
        except Exception:
            logging.getLogger("tsp.accounts").exception("accounts hook failed")

    # -- users -------------------------------------------------------------------------------

    async def ensure_user(
        self,
        session: AsyncSession,
        sub: str,
        *,
        email: str | None = None,
        email_verified: bool = False,
        name: str | None = None,
    ) -> User:
        """Create the local profile on first sight and keep it fresh. Only verified emails are stored.
        ``name`` fills an empty profile; one already there, which the person may have set, is kept."""
        now = _now()
        created = await session.execute(
            insert(User)
            .values(sub=sub, created_at=now)
            .on_conflict_do_nothing(index_elements=["sub"])
            .returning(User.sub)
        )
        is_new = created.first() is not None
        user = (await session.execute(select(User).where(User.sub == sub))).scalar_one()
        if email and email_verified and user.email != email.lower():
            user.email = email.lower()
        if name and not user.name:
            user.name = name
        if user.last_seen_at is None or now - user.last_seen_at > self.touch_interval:
            user.last_seen_at = now
        if is_new:
            await self._hook(session, self.user_created_hook, user)
        return user

    async def set_disabled(
        self,
        session: AsyncSession,
        sub: str,
        disabled: bool,
        *,
        actor: Actor,
        reason: str,
        request: Any = None,
    ) -> None:
        user = await session.get(User, sub)
        if user is None:
            raise NotFoundError("user")
        user.disabled_at = _now() if disabled else None
        await record(
            session,
            "user.disabled" if disabled else "user.enabled",
            actor=actor,
            target=("user", sub),
            request=request,
            reason=reason,
        )

    # -- organizations -----------------------------------------------------------------------

    async def create_org(
        self, session: AsyncSession, sub: str, name: str, *, request: Any = None
    ) -> Org:
        base = _slug(name)
        slug = base
        while (await session.execute(select(Org.id).where(Org.slug == slug))).first():
            slug = f"{base}-{secrets.token_hex(2)}"
        org = Org(name=name.strip(), slug=slug, created_by=sub)
        session.add(org)
        await session.flush()
        await scope_org(session, org.id)
        session.add(Membership(org_id=org.id, user_sub=sub, role="owner"))
        await record(
            session,
            "org.created",
            actor=Actor(sub),
            target=("org", org.id),
            request=request,
            name=org.name,
        )
        return org

    async def rename_org(
        self, session: AsyncSession, org_id: str, actor_sub: str, name: str, *, request: Any = None
    ) -> Org:
        """Change an organization's display name (admins and owners). The slug stays."""
        name = name.strip()
        if len(name) < 2:
            raise ForbiddenError("the name is too short")
        await rescope_org(session, org_id)
        await self.require_membership(session, org_id, actor_sub, "admin")
        org = await session.get(Org, org_id)
        if org is None or org.deleted_at:
            raise NotFoundError("organization")
        before, org.name = org.name, name
        await record(
            session,
            "org.renamed",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            before=before,
            after=name,
        )
        return org

    async def delete_org(
        self, session: AsyncSession, org_id: str, actor_sub: str, *, request: Any = None
    ) -> None:
        """Mark an organization deleted (owners only). It leaves every list and its invites stop
        working; its data is erased by the retention job, not here. Cancel billing first."""
        await rescope_org(session, org_id)
        await self._lock_owners(session, org_id)
        await self.require_membership(session, org_id, actor_sub, "owner")
        org = await session.get(Org, org_id)
        if org is None or org.deleted_at:
            raise NotFoundError("organization")
        org.deleted_at = _now()
        await record(
            session,
            "org.deleted",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            name=org.name,
        )

    async def list_orgs(self, session: AsyncSession, sub: str) -> list[tuple[Org, str]]:
        # One person's memberships span organizations; other modules call this mid-request.
        async with all_orgs_scope(session):
            rows = await session.execute(
                select(Org, Membership.role)
                .join(Membership, Membership.org_id == Org.id)
                .where(Membership.user_sub == sub, Org.deleted_at.is_(None))
                .order_by(Org.created_at)
            )
            return [(o, r) for o, r in rows]

    async def membership(self, session: AsyncSession, org_id: str, sub: str) -> Membership | None:
        # Route dependencies and other modules ask this, so their own scope comes back afterwards.
        async with org_scope(session, org_id):
            return (
                await session.execute(
                    select(Membership)
                    .join(Org, Org.id == Membership.org_id)
                    .where(
                        Membership.org_id == org_id,
                        Membership.user_sub == sub,
                        Org.deleted_at.is_(None),
                    )
                )
            ).scalar_one_or_none()

    async def require_membership(
        self, session: AsyncSession, org_id: str, sub: str, minimum: str = "member"
    ) -> Membership:
        m = await self.membership(session, org_id, sub)
        if m is None:
            raise NotFoundError("org")  # do not reveal that the org exists
        if m.suspended_at is not None:
            raise ForbiddenError("your access to this organization is suspended")
        if not has_role(m.role, minimum):
            raise ForbiddenError(f"requires {minimum}")
        return m

    async def members(self, session: AsyncSession, org_id: str) -> list[tuple[Membership, User]]:
        await rescope_org(session, org_id)
        rows = await session.execute(
            select(Membership, User)
            .join(User, User.sub == Membership.user_sub)
            .where(Membership.org_id == org_id)
            .order_by(Membership.created_at)
        )
        return [(m, u) for m, u in rows]

    @staticmethod
    async def _lock_owners(session: AsyncSession, org_id: str) -> None:
        """One change of an organization's owners at a time, so two owners demoting or removing
        each other cannot both see the other still there."""
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('accounts.owners:' || :o))"), {"o": org_id}
        )

    async def _owner_count(self, session: AsyncSession, org_id: str) -> int:
        return int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(Membership)
                    .where(Membership.org_id == org_id, Membership.role == "owner")
                )
            ).scalar_one()
        )

    async def set_role(
        self,
        session: AsyncSession,
        org_id: str,
        actor_sub: str,
        target_sub: str,
        role: str,
        *,
        request: Any = None,
    ) -> None:
        if role not in ROLES:
            raise ForbiddenError("unknown role")
        await rescope_org(session, org_id)
        await self._lock_owners(session, org_id)
        actor = await self.require_membership(session, org_id, actor_sub, "admin")
        target = await self.membership(session, org_id, target_sub)
        if target is None:
            raise NotFoundError("member")
        if (role == "owner" or target.role == "owner") and actor.role != "owner":
            raise ForbiddenError("only an owner can change owners")
        if (
            target.role == "owner"
            and role != "owner"
            and await self._owner_count(session, org_id) <= 1
        ):
            raise OwnershipError("an organization needs at least one owner")
        before, target.role = target.role, role
        await record(
            session,
            "org.role_changed",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            member=target_sub,
            before=before,
            after=role,
        )

    async def transfer_ownership(
        self,
        session: AsyncSession,
        org_id: str,
        actor_sub: str,
        target_sub: str,
        *,
        confirm: str,
        request: Any = None,
    ) -> None:
        """Hand the organization to another member. The actor (an owner) becomes an admin and the
        target an owner in one transaction; `confirm` must be the organization's slug, so a
        stray call cannot do it. Use `set_role` to add an owner without stepping down."""
        await rescope_org(session, org_id)
        await self._lock_owners(session, org_id)
        actor = await self.require_membership(session, org_id, actor_sub, "owner")
        org = await session.get(Org, org_id)
        if org is None or org.deleted_at:
            raise NotFoundError("organization")
        if confirm != org.slug:
            raise ForbiddenError("confirmation does not match the organization")
        if target_sub == actor_sub:
            raise OwnershipError("choose another member")
        target = await self.membership(session, org_id, target_sub)
        if target is None:
            raise NotFoundError("member")
        if target.role != "owner":
            target.role = "owner"
        actor.role = "admin"
        await record(
            session,
            "org.ownership_transferred",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            to=target_sub,
        )

    async def suspend_member(
        self,
        session: AsyncSession,
        org_id: str,
        actor_sub: str,
        target_sub: str,
        *,
        reason: str = "",
        request: Any = None,
    ) -> None:
        """Lock a member out without removing them: they keep their role and seat, and their API
        keys stop working. Admins suspend members; only owners suspend admins; owners are demoted
        first. Nobody suspends themselves."""
        await rescope_org(session, org_id)
        await self._lock_owners(session, org_id)
        actor = await self.require_membership(session, org_id, actor_sub, "admin")
        if target_sub == actor_sub:
            raise OwnershipError("you cannot suspend yourself")
        target = await self.membership(session, org_id, target_sub)
        if target is None:
            raise NotFoundError("member")
        if target.role == "owner":
            raise OwnershipError("change an owner to admin before suspending them")
        if target.role == "admin" and actor.role != "owner":
            raise ForbiddenError("only an owner can suspend an admin")
        if target.suspended_at is None:
            target.suspended_at, target.suspended_reason = _now(), reason.strip() or None
            await record(
                session,
                "org.member_suspended",
                actor=Actor(actor_sub),
                target=("org", org_id),
                request=request,
                member=target_sub,
                reason=reason.strip(),
            )

    async def reactivate_member(
        self,
        session: AsyncSession,
        org_id: str,
        actor_sub: str,
        target_sub: str,
        *,
        request: Any = None,
    ) -> None:
        await rescope_org(session, org_id)
        actor = await self.require_membership(session, org_id, actor_sub, "admin")
        target = await self.membership(session, org_id, target_sub)
        if target is None:
            raise NotFoundError("member")
        if target.role == "admin" and actor.role != "owner":
            raise ForbiddenError("only an owner can reactivate an admin")
        if target.suspended_at is not None:
            target.suspended_at = target.suspended_reason = None
            await record(
                session,
                "org.member_reactivated",
                actor=Actor(actor_sub),
                target=("org", org_id),
                request=request,
                member=target_sub,
            )

    async def offboard_member(
        self,
        session: AsyncSession,
        org_id: str,
        actor_sub: str,
        target_sub: str,
        *,
        request: Any = None,
    ) -> int:
        """Remove a member and revoke every API key they created here; returns how many keys.
        The same rules as `remove_member`, but by an admin (a person leaving uses that)."""
        await rescope_org(session, org_id)
        await self.require_membership(session, org_id, actor_sub, "admin")
        await self.remove_member(session, org_id, actor_sub, target_sub, request=request)
        keys = list(
            (
                await session.execute(
                    select(ApiKey).where(
                        ApiKey.org_id == org_id,
                        ApiKey.created_by == target_sub,
                        ApiKey.revoked_at.is_(None),
                    )
                )
            ).scalars()
        )
        for key in keys:
            key.revoked_at = _now()
        await record(
            session,
            "org.member_offboarded",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            member=target_sub,
            keys_revoked=len(keys),
        )
        if self.member_offboarded_hook:
            await self.member_offboarded_hook(session, org_id, target_sub)
        return len(keys)

    async def remove_member(
        self,
        session: AsyncSession,
        org_id: str,
        actor_sub: str,
        target_sub: str,
        *,
        request: Any = None,
    ) -> None:
        # Members may remove themselves; otherwise admin+ (and only owners may remove owners).
        await rescope_org(session, org_id)
        await self._lock_owners(session, org_id)
        actor = await self.require_membership(
            session, org_id, actor_sub, "member" if actor_sub == target_sub else "admin"
        )
        target = await self.membership(session, org_id, target_sub)
        if target is None:
            raise NotFoundError("member")
        if target.role == "owner":
            if actor.role != "owner":
                raise ForbiddenError("only an owner can remove an owner")
            if await self._owner_count(session, org_id) <= 1:
                raise OwnershipError("an organization needs at least one owner")
        await session.delete(target)
        await record(
            session,
            "org.member_removed",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            member=target_sub,
        )

    # -- invites -----------------------------------------------------------------------------

    async def invite(
        self,
        session: AsyncSession,
        org_id: str,
        actor_sub: str,
        email: str,
        role: str = "member",
        *,
        request: Any = None,
    ) -> tuple[Invite, str]:
        """Create an invitation. The raw token is returned once; only its hash is stored."""
        if role not in ("member", "admin"):
            raise ForbiddenError(
                "invites can grant member or admin; owners are promoted afterwards"
            )
        await rescope_org(session, org_id)
        await self.require_membership(session, org_id, actor_sub, "admin")
        if self.invites_per_day is not None:
            # Serialize this organization's invites so parallel requests cannot pass the cap.
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext('accounts.invites:' || :o))"),
                {"o": org_id},
            )
            sent = (
                await session.execute(
                    select(func.count())
                    .select_from(Invite)
                    .where(Invite.org_id == org_id, Invite.created_at > _now() - timedelta(days=1))
                )
            ).scalar_one()
            if sent >= self.invites_per_day:
                raise InviteLimitError(
                    f"this organization sent {sent} invites in the last 24 hours, the most allowed;"
                    " try again later"
                )
        if self.seat_limit_hook is not None:
            await self._lock_seats(session, org_id)
            used, limit = await self.seats(session, org_id)
            if limit is not None and used >= limit:
                raise SeatLimitError(
                    f"this organization's plan has {limit} seats and {used} are taken by members"
                    " and open invites; remove a member or revoke an invite, or change plan"
                )
        token = secrets.token_urlsafe(32)
        inv = Invite(
            org_id=org_id,
            email=email.strip().lower(),
            role=role,
            token_hash=_hash(token),
            invited_by=actor_sub,
            expires_at=_now() + self.invite_ttl,
        )
        session.add(inv)
        await session.flush()
        await record(
            session,
            "org.invited",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            email_hash=_hash(inv.email)[:12],
            role=role,
        )
        org = await session.get(Org, org_id)
        if org is not None:
            await self._hook(session, self.invite_hook, inv, token, org)
        return inv, token

    async def pending_invites(
        self, session: AsyncSession, org_id: str, actor_sub: str
    ) -> list[Invite]:
        """Invites not yet accepted, revoked or expired, newest first. Admins only."""
        await rescope_org(session, org_id)
        await self.require_membership(session, org_id, actor_sub, "admin")
        rows = await session.execute(
            select(Invite)
            .where(
                Invite.org_id == org_id,
                Invite.accepted_at.is_(None),
                Invite.revoked_at.is_(None),
                Invite.expires_at > _now(),
            )
            .order_by(Invite.created_at.desc(), Invite.id)
        )
        return list(rows.scalars())

    async def accept_invite(
        self, session: AsyncSession, token: str, sub: str, email: str | None, *, request: Any = None
    ) -> Membership:
        # The token names the invite in whichever organization sent it.
        await rescope_all_orgs(session)
        inv = (
            await session.execute(
                select(Invite).where(Invite.token_hash == _hash(token)).with_for_update()
            )
        ).scalar_one_or_none()
        await scope_org(session, inv.org_id if inv is not None else "")
        if inv is None or inv.revoked_at or inv.accepted_at or inv.expires_at < _now():
            raise InviteError("this invitation is invalid or has expired")
        if not email or email.lower() != inv.email:
            raise InviteError("this invitation was sent to a different email address")
        org = await session.get(Org, inv.org_id)
        if org is None or org.deleted_at:
            raise InviteError("this invitation is invalid or has expired")
        existing = await self.membership(session, inv.org_id, sub)
        if existing:
            inv.accepted_at = _now()
            return existing
        if self.seat_limit_hook is not None:
            # This invite holds a seat itself, so only a limit lowered since it was sent bites.
            await self._lock_seats(session, inv.org_id)
            used, limit = await self.seats(session, inv.org_id)
            if limit is not None and used > limit:
                raise SeatLimitError(
                    f"this organization's plan has {limit} seats and all are taken"
                )
        inv.accepted_at = _now()
        m = Membership(org_id=inv.org_id, user_sub=sub, role=inv.role)
        session.add(m)
        await record(
            session,
            "org.invite_accepted",
            actor=Actor(sub),
            target=("org", inv.org_id),
            request=request,
            role=inv.role,
        )
        return m

    async def revoke_invite(
        self,
        session: AsyncSession,
        org_id: str,
        actor_sub: str,
        invite_id: str,
        *,
        request: Any = None,
    ) -> None:
        await rescope_org(session, org_id)
        await self.require_membership(session, org_id, actor_sub, "admin")
        inv = await session.get(Invite, invite_id)
        if inv is None or inv.org_id != org_id:
            raise NotFoundError("invite")
        inv.revoked_at = _now()
        await record(
            session,
            "org.invite_revoked",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            invite=invite_id,
        )

    # -- API keys ----------------------------------------------------------------------------

    async def create_api_key(
        self,
        session: AsyncSession,
        org_id: str,
        actor_sub: str,
        name: str,
        scopes: list[str] | None = None,
        *,
        expires_at: datetime | None = None,
        request: Any = None,
    ) -> tuple[ApiKey, str]:
        await rescope_org(session, org_id)
        await self.require_membership(session, org_id, actor_sub, "admin")
        prefix, secret = secrets.token_hex(4), secrets.token_urlsafe(32)
        key = ApiKey(
            org_id=org_id,
            name=name.strip(),
            prefix=prefix,
            key_hash=_hash(secret),
            scopes=list(scopes or []),
            created_by=actor_sub,
            expires_at=expires_at,
        )
        session.add(key)
        await session.flush()
        await record(
            session,
            "api_key.created",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            key=key.id,
            name=key.name,
        )
        return key, f"tsp_{prefix}_{secret}"

    async def list_api_keys(
        self, session: AsyncSession, org_id: str, actor_sub: str
    ) -> list[ApiKey]:
        await rescope_org(session, org_id)
        await self.require_membership(session, org_id, actor_sub, "admin")
        return list(
            (
                await session.execute(
                    select(ApiKey).where(ApiKey.org_id == org_id).order_by(ApiKey.created_at)
                )
            ).scalars()
        )

    async def revoke_api_key(
        self,
        session: AsyncSession,
        org_id: str,
        actor_sub: str,
        key_id: str,
        *,
        request: Any = None,
    ) -> None:
        await rescope_org(session, org_id)
        await self.require_membership(session, org_id, actor_sub, "admin")
        key = await session.get(ApiKey, key_id)
        if key is None or key.org_id != org_id:
            raise NotFoundError("api key")
        key.revoked_at = _now()
        await record(
            session,
            "api_key.revoked",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            key=key_id,
        )

    async def verify_api_key(self, session: AsyncSession, raw: str) -> ApiKeyInfo | None:
        m = _KEY.match(raw or "")
        if not m:
            return None
        prefix, secret = m.groups()
        # The prefix names the key in any organization; the request then belongs to the key's.
        await rescope_all_orgs(session)
        key = (
            await session.execute(select(ApiKey).where(ApiKey.prefix == prefix))
        ).scalar_one_or_none()
        await scope_org(session, key.org_id if key is not None else "")
        # Compare even when the key is unknown so timing does not reveal which prefixes exist.
        expected = key.key_hash if key else _hash("x")
        if not hmac.compare_digest(expected, _hash(secret)) or key is None:
            return None
        now = _now()
        if key.revoked_at or (key.expires_at and key.expires_at < now):
            return None
        org = await session.get(Org, key.org_id)
        if org is None or org.deleted_at:
            return None
        owner = await self.membership(session, key.org_id, key.created_by)
        if owner is not None and owner.suspended_at is not None:
            return None  # a suspended member's keys are on hold with them
        if key.last_used_at is None or now - key.last_used_at > self.touch_interval:
            key.last_used_at = now
        return ApiKeyInfo(key.id, key.org_id, key.name, list(key.scopes or []))

    # -- compliance --------------------------------------------------------------------------

    def register_with_compliance(self, compliance: _Compliance) -> None:
        compliance.register_exporter("accounts", self._export)
        compliance.register_eraser("accounts", self._erase)
        # Cleared after every other module's eraser: they find records by the profile's email.
        compliance.register_eraser("profile", self._erase_profile, last=True)
        compliance.register_evidence("org-members", self._evidence_members)
        compliance.register_evidence("api-keys", self._evidence_api_keys)
        compliance.register_evidence("sso-connections", self._evidence_sso)

    # Snapshots for an access review. Ids only: evidence is kept after a person is erased.

    async def _evidence_members(self, session: AsyncSession, period: Any) -> dict[str, Any]:
        q = (
            select(Membership, User.disabled_at)
            .join(Org, Org.id == Membership.org_id)
            .join(User, User.sub == Membership.user_sub)
            .where(Org.deleted_at.is_(None), User.deleted_at.is_(None))
            .order_by(Membership.org_id, Membership.user_sub)
        )
        return {
            "members": [
                {
                    "org": m.org_id,
                    "user": m.user_sub,
                    "role": m.role,
                    "since": m.created_at,
                    "disabled": disabled is not None,
                }
                for m, disabled in (await session.execute(q)).all()
            ]
        }

    async def _evidence_api_keys(self, session: AsyncSession, period: Any) -> dict[str, Any]:
        q = select(ApiKey).order_by(ApiKey.org_id, ApiKey.id)
        return {
            "keys": [
                {
                    "id": k.id,
                    "org": k.org_id,
                    "scopes": list(k.scopes or []),
                    "created_by": k.created_by,
                    "created_at": k.created_at,
                    "expires_at": k.expires_at,
                    "last_used_at": k.last_used_at,
                    "revoked_at": k.revoked_at,
                }
                for k in (await session.execute(q)).scalars()
            ]
        }

    async def _evidence_sso(self, session: AsyncSession, period: Any) -> dict[str, Any]:
        q = select(SsoConnection).order_by(SsoConnection.org_id)
        return {
            "connections": [
                {
                    "org": c.org_id,
                    "protocol": c.protocol,
                    "enabled": c.enabled,
                    "required": c.required,
                    "default_role": c.default_role,
                }
                for c in (await session.execute(q)).scalars()
            ]
        }

    async def _export(self, session: AsyncSession, sub: str) -> dict[str, Any]:
        await rescope_all_orgs(session)
        user = await session.get(User, sub)
        orgs = await self.list_orgs(session, sub)
        keys = (
            (await session.execute(select(ApiKey).where(ApiKey.created_by == sub))).scalars().all()
        )
        return {
            "profile": None
            if user is None
            else {"email": user.email, "name": user.name, "created_at": user.created_at},
            "organizations": [{"id": o.id, "name": o.name, "role": r} for o, r in orgs],
            "api_keys_created": [
                {"id": k.id, "name": k.name, "created_at": k.created_at, "revoked_at": k.revoked_at}
                for k in keys
            ],
        }

    async def _erase(self, session: AsyncSession, sub: str) -> None:
        await rescope_all_orgs(session)
        closed: list[str] = []
        for org, _ in await self.list_orgs(session, sub):
            await self._lock_owners(session, org.id)
            m = await self.membership(session, org.id, sub)
            if m is None:
                continue
            others = int(
                (
                    await session.execute(
                        select(func.count())
                        .select_from(Membership)
                        .where(Membership.org_id == org.id, Membership.user_sub != sub)
                    )
                ).scalar_one()
            )
            if m.role == "owner" and await self._owner_count(session, org.id) <= 1:
                if others:
                    raise OwnershipError(
                        f"transfer ownership of organization {org.id} before deleting this account"
                    )
                org.deleted_at = _now()  # sole member: the organization goes with them
                await session.execute(
                    update(ApiKey).where(ApiKey.org_id == org.id).values(revoked_at=_now())
                )
                closed.append(org.id)
        # After the ownership checks, so a refused deletion changes nothing outside the database.
        if self.org_closed_hook:
            for org_id in closed:
                await self.org_closed_hook(session, org_id, sub)
        user = await session.get(User, sub)
        if user is not None:
            if user.email:
                await session.execute(delete(Invite).where(Invite.email == user.email))
            await session.execute(delete(Membership).where(Membership.user_sub == sub))

    async def _erase_profile(self, session: AsyncSession, sub: str) -> None:
        user = await session.get(User, sub)
        if user is not None:
            user.email, user.name, user.deleted_at, user.attribution = None, None, _now(), {}
