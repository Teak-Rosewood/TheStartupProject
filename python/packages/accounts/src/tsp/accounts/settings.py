"""Per-organization settings: typed, validated, with a history of every change.

Register each setting once at start-up with its type and default, then read and change it per
organization. A change needs an admin, is checked against the type, is kept in the history table
and is written to the audit log. A value equal to the default is still stored, so a later change
of the default does not move organizations that chose it.

    settings = OrgSettings(accounts)
    settings.register("digest.hour", int, default=8, description="Hour (IST) the digest goes out")
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor, record
from tsp.db import rescope_org

from .models import OrgSetting, OrgSettingChange
from .service import Accounts, AccountsError


class SettingError(AccountsError):
    code = "invalid_setting"


@dataclass(frozen=True)
class Definition:
    key: str
    adapter: TypeAdapter[Any]
    default: Any
    description: str


@dataclass(frozen=True)
class Change:
    key: str
    before: Any
    after: Any
    changed_by: str | None
    changed_at: datetime


class OrgSettings:
    def __init__(self, accounts: Accounts):
        self.accounts = accounts
        self._defs: dict[str, Definition] = {}

    def register(self, key: str, type_: Any, *, default: Any, description: str = "") -> None:
        if key in self._defs:
            raise ValueError(f"setting {key!r} is already registered")
        adapter: TypeAdapter[Any] = TypeAdapter(type_)
        try:
            default = adapter.validate_python(default)
        except ValidationError as e:
            raise ValueError(f"the default of {key!r} does not fit its type: {e}") from e
        self._defs[key] = Definition(key, adapter, default, description)

    def definitions(self) -> list[Definition]:
        return sorted(self._defs.values(), key=lambda d: d.key)

    def _def(self, key: str) -> Definition:
        d = self._defs.get(key)
        if d is None:
            raise SettingError(f"unknown setting {key!r}")
        return d

    async def get(self, session: AsyncSession, org_id: str, key: str) -> Any:
        d = self._def(key)
        await rescope_org(session, org_id)
        row = await session.get(OrgSetting, (org_id, key))
        return d.default if row is None else d.adapter.validate_python(row.value)

    async def all(self, session: AsyncSession, org_id: str) -> dict[str, Any]:
        await rescope_org(session, org_id)
        rows = {
            r.key: r.value
            for r in (
                await session.execute(select(OrgSetting).where(OrgSetting.org_id == org_id))
            ).scalars()
        }
        return {
            d.key: d.adapter.validate_python(rows[d.key]) if d.key in rows else d.default
            for d in self.definitions()
        }

    async def set(
        self,
        session: AsyncSession,
        org_id: str,
        actor_sub: str,
        key: str,
        value: Any,
        *,
        request: Any = None,
    ) -> Any:
        d = self._def(key)
        await rescope_org(session, org_id)
        await self.accounts.require_membership(session, org_id, actor_sub, "admin")
        try:
            clean = d.adapter.validate_python(value)
            stored = d.adapter.dump_python(clean, mode="json")
        except ValidationError as e:
            raise SettingError(f"{key}: {e.errors()[0]['msg']}") from e
        if stored is None:
            raise SettingError(f"{key}: a setting cannot be null; use reset to go back to default")
        row = await session.get(OrgSetting, (org_id, key))
        before = None if row is None else row.value
        if row is not None and before == stored:
            return clean
        if row is None:
            session.add(OrgSetting(org_id=org_id, key=key, value=stored, updated_by=actor_sub))
        else:
            row.value, row.updated_by = stored, actor_sub
            row.updated_at = datetime.now(row.updated_at.tzinfo)
        session.add(
            OrgSettingChange(
                org_id=org_id, key=key, before=before, after=stored, changed_by=actor_sub
            )
        )
        await record(
            session,
            "org.setting_changed",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            key=key,
        )
        return clean

    async def reset(
        self,
        session: AsyncSession,
        org_id: str,
        actor_sub: str,
        key: str,
        *,
        request: Any = None,
    ) -> None:
        """Back to the default (the stored value is removed; the history keeps it)."""
        self._def(key)
        await rescope_org(session, org_id)
        await self.accounts.require_membership(session, org_id, actor_sub, "admin")
        row = await session.get(OrgSetting, (org_id, key))
        if row is None:
            return
        session.add(
            OrgSettingChange(
                org_id=org_id, key=key, before=row.value, after=None, changed_by=actor_sub
            )
        )
        await session.delete(row)
        await record(
            session,
            "org.setting_reset",
            actor=Actor(actor_sub),
            target=("org", org_id),
            request=request,
            key=key,
        )

    async def history(
        self, session: AsyncSession, org_id: str, actor_sub: str, key: str, *, limit: int = 50
    ) -> list[Change]:
        self._def(key)
        await rescope_org(session, org_id)
        await self.accounts.require_membership(session, org_id, actor_sub, "admin")
        rows = (
            await session.execute(
                select(OrgSettingChange)
                .where(OrgSettingChange.org_id == org_id, OrgSettingChange.key == key)
                .order_by(OrgSettingChange.id.desc())
                .limit(limit)
            )
        ).scalars()
        return [Change(r.key, r.before, r.after, r.changed_by, r.changed_at) for r in rows]
