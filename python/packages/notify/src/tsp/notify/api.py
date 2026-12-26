"""Routes: unsubscribe (one click), email preferences, device tokens, in-app notifications."""

from __future__ import annotations

import html
from collections.abc import Callable
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import inapp
from .mailer import Notifier
from .models import EmailPreference, Notification
from .prefs import Preferences


class PrefsIn(BaseModel):
    marketing: bool
    lang: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$",
        max_length=16,
        description="Language for marketing mail; left out, the stored choice stays",
    )


class DeviceIn(BaseModel):
    token: str = Field(min_length=10, max_length=4096)
    platform: str = Field(pattern="^(android|ios|web)$")


class ReadIn(BaseModel):
    ids: list[int] | None = None


class DigestPrefs(BaseModel):
    topics: list[str] = Field(
        default_factory=list,
        max_length=10,
        description="Digest topics the reader wants; empty means everything",
    )
    send_hour: int | None = Field(
        default=None, ge=0, le=23, description="Local hour the digest should arrive at"
    )
    tz: str | None = Field(default=None, max_length=64, description="IANA zone of send_hour")


class EmailPreferencesOut(BaseModel):
    email: str | None = Field(description="The account's verified email, if it has one")
    marketing: bool
    lang: str | None = Field(default=None, description="Language chosen for marketing mail")


class NotificationOut(BaseModel):
    id: int
    kind: str
    title: str
    body: str
    url: str | None
    created_at: datetime
    read: bool


class NotificationsOut(BaseModel):
    unread: int = Field(description="Unread notifications in all, not only on this page")
    items: list[NotificationOut]


class MarkedReadOut(BaseModel):
    marked: int


def build_router(
    notifier: Notifier, account: Callable[..., Any], session: Callable[..., Any]
) -> APIRouter:
    """``account`` is a dependency returning an object with ``.sub`` and ``.email``."""
    r = APIRouter()

    def _email(token: str) -> str:
        email = notifier.email_from_token(token)
        if email is None:
            raise HTTPException(
                400,
                detail={"type": "invalid_token", "message": "this unsubscribe link is not valid"},
            )
        return email

    @r.get("/email/unsubscribe", response_class=HTMLResponse)
    async def unsubscribe_page(token: str = Query(...)) -> str:
        """A confirmation page, not an action: mail scanners follow links and must not unsubscribe people."""
        email = _email(token)
        return (
            "<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<h1>Unsubscribe</h1><p>Stop marketing emails to <b>{html.escape(email)}</b>?</p>"
            f"<form method=post action='/api/email/unsubscribe?token={html.escape(token)}'><button>Unsubscribe</button></form>"
            "<p>You will still get essential messages about your account.</p>"
        )

    @r.post("/email/unsubscribe", response_class=PlainTextResponse)
    async def unsubscribe(token: str = Query(...), s: AsyncSession = Depends(session)) -> str:
        """Also the RFC 8058 one-click target mail clients POST to."""
        await notifier.set_marketing(s, _email(token), False)
        return "You have been unsubscribed from marketing email."

    @r.get("/me/email-preferences", response_model=EmailPreferencesOut)
    async def get_prefs(
        u: Any = Depends(account), s: AsyncSession = Depends(session)
    ) -> EmailPreferencesOut:
        pref = await s.get(EmailPreference, (u.email or "").lower()) if u.email else None
        return EmailPreferencesOut(
            email=u.email,
            marketing=bool(pref and pref.marketing),
            lang=pref.lang if pref else None,
        )

    @r.put("/me/email-preferences", response_model=EmailPreferencesOut)
    async def put_prefs(
        body: PrefsIn, u: Any = Depends(account), s: AsyncSession = Depends(session)
    ) -> EmailPreferencesOut:
        if not u.email:
            raise HTTPException(
                400,
                detail={"type": "email_unknown", "message": "no verified email on this account"},
            )
        await notifier.set_marketing(s, u.email, body.marketing, lang=body.lang)
        pref = await s.get(EmailPreference, u.email.lower())
        return EmailPreferencesOut(
            email=u.email, marketing=body.marketing, lang=pref.lang if pref else None
        )

    @r.get("/me/digest-preferences", response_model=DigestPrefs)
    async def get_digest_prefs(
        u: Any = Depends(account), s: AsyncSession = Depends(session)
    ) -> DigestPrefs:
        pref = await s.get(EmailPreference, (u.email or "").lower()) if u.email else None
        if pref is None:
            return DigestPrefs()
        return DigestPrefs(topics=list(pref.topics or []), send_hour=pref.send_hour, tz=pref.tz)

    @r.put("/me/digest-preferences", response_model=DigestPrefs)
    async def put_digest_prefs(
        body: DigestPrefs, u: Any = Depends(account), s: AsyncSession = Depends(session)
    ) -> DigestPrefs:
        """Replaces the reader's digest topics and send time. It is not consent: that is
        ``/me/email-preferences``."""
        if not u.email:
            raise HTTPException(
                400,
                detail={"type": "email_unknown", "message": "no verified email on this account"},
            )
        try:
            await notifier.set_digest_preferences(
                s, u.email, topics=body.topics, send_hour=body.send_hour, tz=body.tz
            )
        except (ValueError, ZoneInfoNotFoundError) as e:
            raise HTTPException(
                422, detail={"type": "digest_preferences_invalid", "message": f"{e}"}
            ) from e
        pref = await s.get(EmailPreference, u.email.lower())
        assert pref is not None
        return DigestPrefs(topics=list(pref.topics or []), send_hour=pref.send_hour, tz=pref.tz)

    @r.put("/me/devices", status_code=204)
    async def add_device(
        body: DeviceIn, u: Any = Depends(account), s: AsyncSession = Depends(session)
    ) -> None:
        await inapp.register_device(s, u.sub, body.token, body.platform)

    @r.delete("/me/devices/{token}", status_code=204)
    async def remove_device(
        token: str, u: Any = Depends(account), s: AsyncSession = Depends(session)
    ) -> None:
        from .models import DeviceToken

        row = await s.get(DeviceToken, token)
        if row is not None and row.user_sub == u.sub:
            await s.delete(row)

    @r.get("/me/notifications", response_model=NotificationsOut)
    async def notifications(
        unread: bool = False,
        limit: int = Query(30, ge=1, le=100),
        u: Any = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> NotificationsOut:
        q = (
            select(Notification)
            .where(Notification.user_sub == u.sub)
            .order_by(Notification.id.desc())
            .limit(limit)
        )
        if unread:
            q = q.where(Notification.read_at.is_(None))
        rows = (await s.execute(q)).scalars().all()
        return NotificationsOut(
            unread=await inapp.unread_count(s, u.sub),
            items=[
                NotificationOut(
                    id=n.id,
                    kind=n.kind,
                    title=n.title,
                    body=n.body,
                    url=n.url,
                    created_at=n.created_at,
                    read=n.read_at is not None,
                )
                for n in rows
            ],
        )

    @r.post("/me/notifications/read", response_model=MarkedReadOut)
    async def read(
        body: ReadIn, u: Any = Depends(account), s: AsyncSession = Depends(session)
    ) -> MarkedReadOut:
        return MarkedReadOut(marked=await inapp.mark_read(s, u.sub, body.ids))

    return r


class PreferenceChanges(BaseModel):
    """``{category: {channel: enabled}}``; cells left out stay as they are."""

    changes: dict[str, dict[str, bool]]


class CategoryOut(BaseModel):
    key: str
    label: str
    required: list[str] = Field(description="Channels that cannot be switched off")
    channels: dict[str, bool] = Field(
        description="Each channel the category uses, and whether it is on"
    )


def build_preferences_router(
    prefs: Preferences, account: Callable[..., Any], session: Callable[..., Any]
) -> APIRouter:
    """The settings page's notification matrix, and one-click unsubscribe links per category.
    ``account`` returns an object with ``.sub``."""
    r = APIRouter()

    @r.get("/me/notification-preferences")
    async def matrix(
        u: Any = Depends(account), s: AsyncSession = Depends(session)
    ) -> list[CategoryOut]:
        m = await prefs.matrix(s, u.sub)
        return [
            CategoryOut(key=k, label=c.label, required=sorted(c.required), channels=m[k])
            for k, c in prefs.categories.items()
        ]

    @r.put("/me/notification-preferences")
    async def change(
        body: PreferenceChanges,
        u: Any = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> list[CategoryOut]:
        try:
            await prefs.set_many(s, u.sub, body.changes)
        except (KeyError, ValueError) as e:
            raise HTTPException(
                422, detail={"type": "invalid_preference", "message": str(e).strip("'\"")}
            ) from e
        return await matrix(u, s)

    @r.get("/notifications/unsubscribe", response_class=HTMLResponse)
    async def page(token: str = Query(...)) -> str:
        """A confirmation page, not an action: mail scanners follow links."""
        parts = prefs.read_token(token)
        if parts is None:
            raise HTTPException(
                400, detail={"type": "invalid_token", "message": "this link is not valid"}
            )
        label = prefs.categories[parts[1]].label
        return (
            f"<h1>Unsubscribe</h1><p>Stop <b>{html.escape(label)}</b> by {html.escape(parts[2])}?</p>"
            f"<form method=post action='/api/notifications/unsubscribe?token={html.escape(token)}'>"
            "<button>Unsubscribe</button></form>"
        )

    @r.post("/notifications/unsubscribe", response_class=PlainTextResponse)
    async def unsubscribe(token: str = Query(...), s: AsyncSession = Depends(session)) -> str:
        done = await prefs.unsubscribe(s, token)
        if done is None:
            raise HTTPException(
                400,
                detail={
                    "type": "invalid_token",
                    "message": "this link is not valid, or this kind of message cannot be switched off",
                },
            )
        return f"You will no longer get {prefs.categories[done[0]].label} by {done[1]}."

    return r
