"""Custom roles: named permission sets on top of member, admin and owner.

Register the permissions your product checks once at start-up, each with the base role that holds
it by default (``register("exports.run", "admin")``). Without a custom role a member holds exactly
the permissions their base role reaches; owners hold all of them. An organization's admins can
define a role (a name and a set of registered permissions) and give it to members, and a member
with a custom role holds exactly that set instead. Giving a role needs an admin; only owners
change what an admin holds, and an owner's permissions cannot be narrowed.

    roles = Roles(accounts)
    roles.register("exports.run", "admin")
    await roles.require(session, org_id, sub, "exports.run")
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor, record
from tsp.db import rescope_org

from .models import Membership, OrgRole
from .service import (
    ROLES,
    Accounts,
    AccountsError,
    ForbiddenError,
    NotFoundError,
    OwnershipError,
    has_role,
)

_NAME = re.compile(r"^[a-z0-9][a-z0-9 _-]{0,39}$")


class RoleError(AccountsError):
    code = "invalid_role"


class Roles:
    def __init__(self, accounts: Accounts):
        self.accounts = accounts
        self._minimum: dict[str, str] = {}

    def register(self, permission: str, minimum_role: str = "admin") -> None:
        if minimum_role not in ROLES:
            raise ValueError(f"unknown role {minimum_role!r}")
        self._minimum[permission] = minimum_role

    def permissions(self) -> dict[str, str]:
        return dict(sorted(self._minimum.items()))

    async def _custom(self, session: AsyncSession, m: Membership) -> OrgRole | None:
        if not m.custom_role:
            return None
        return await session.get(OrgRole, (m.org_id, m.custom_role))

    async def held(self, session: AsyncSession, m: Membership) -> set[str]:
        """Every registered permission this membership holds."""
        if m.suspended_at is not None:
            return set()
        if m.role == "owner":
            return set(self._minimum)
        custom = await self._custom(session, m)
        if custom is not None:
            return {p for p in custom.permissions if p in self._minimum}
        return {p for p, minimum in self._minimum.items() if has_role(m.role, minimum)}

    async def can(self, session: AsyncSession, org_id: str, sub: str, permission: str) -> bool:
        if permission not in self._minimum:
            raise RoleError(f"unknown permission {permission!r}")
        m = await self.accounts.membership(session, org_id, sub)
        return m is not None and permission in await self.held(session, m)

    async def require(self, session: AsyncSession, org_id: str, sub: str, permission: str) -> None:
        # Not a member (or a suspended one) reads as "no such organization", as everywhere else.
        m = await self.accounts.require_membership(session, org_id, sub)
        if permission not in self._minimum:
            raise RoleError(f"unknown permission {permission!r}")
        if permission not in await self.held(session, m):
            raise ForbiddenError(f"requires the {permission} permission")

    # -- managing roles ----------------------------------------------------------------------

    def _check(self, name: str, permissions: list[str]) -> tuple[str, list[str]]:
        name = name.strip().lower()
        if not _NAME.match(name):
            raise RoleError("a role name is 1-40 letters, digits, spaces, - or _")
        unknown = sorted(set(permissions) - set(self._minimum))
        if unknown:
            raise RoleError(f"unknown permissions: {', '.join(unknown)}")
        return name, sorted(set(permissions))

    async def list_roles(self, session: AsyncSession, org_id: str, actor_sub: str) -> list[OrgRole]:
        await rescope_org(session, org_id)
        await self.accounts.require_membership(session, org_id, actor_sub, "admin")
        q = select(OrgRole).where(OrgRole.org_id == org_id).order_by(OrgRole.name)
        return list((await session.execute(q)).scalars())

    async def save(
        self,
        session: AsyncSession,
        org_id: str,
        actor_sub: str,
        name: str,
        permissions: list[str],
        *,
        request: Any = None,
    ) -> OrgRole:
        """Create the role or replace its permissions (members who hold it see the change)."""
        name, permissions = self._check(name, permissions)
        await rescope_org(session, org_id)
        await self.accounts.require_membership(session, org_id, actor_sub, "admin")
        row = await session.get(OrgRole, (org_id, name))
        before = None if row is None else row.permissions
        if row is None:
            row = OrgRole(org_id=org_id, name=name, permissions=permissions, created_by=actor_sub)
            session.add(row)
        else:
            row.permissions = permissions
        await session.flush()
        await record(
            session,
            "org.role_saved",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            role=name,
            before=before,
            after=permissions,
        )
        return row

    async def delete(
        self, session: AsyncSession, org_id: str, actor_sub: str, name: str, *, request: Any = None
    ) -> None:
        await rescope_org(session, org_id)
        await self.accounts.require_membership(session, org_id, actor_sub, "admin")
        row = await session.get(OrgRole, (org_id, name.strip().lower()))
        if row is None:
            raise NotFoundError("role")
        in_use = (
            await session.execute(
                select(Membership.user_sub).where(
                    Membership.org_id == org_id, Membership.custom_role == row.name
                )
            )
        ).first()
        if in_use:
            raise RoleError("someone still holds this role; move them first")
        await session.delete(row)
        await record(
            session,
            "org.role_deleted",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            role=row.name,
        )

    async def assign(
        self,
        session: AsyncSession,
        org_id: str,
        actor_sub: str,
        target_sub: str,
        name: str | None,
        *,
        request: Any = None,
    ) -> None:
        """Give a member a custom role, or ``None`` to go back to their base role's permissions."""
        await rescope_org(session, org_id)
        await self.accounts._lock_owners(session, org_id)
        actor = await self.accounts.require_membership(session, org_id, actor_sub, "admin")
        target = await self.accounts.membership(session, org_id, target_sub)
        if target is None:
            raise NotFoundError("member")
        if target.role == "owner":
            raise OwnershipError("owners hold every permission; change them to admin first")
        if target.role == "admin" and actor.role != "owner":
            raise ForbiddenError("only an owner can change what an admin holds")
        if name is not None:
            name = name.strip().lower()
            if await session.get(OrgRole, (org_id, name)) is None:
                raise NotFoundError("role")
        before, target.custom_role = target.custom_role, name
        await record(
            session,
            "org.role_assigned",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            member=target_sub,
            before=before,
            after=name,
        )
