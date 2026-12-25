"""Who wants which notifications where: a matrix of categories (billing, product news ...) by
channels (email, push, in-app, sms), with defaults, categories that cannot be switched off, and
one-click unsubscribe links for a single category and channel.

Only a person's own choices are stored. A cell nobody has touched follows the category's default,
so adding a category later needs no migration. Ask :meth:`Preferences.allowed` before sending.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from .models import NotificationPreference

CHANNELS = ("email", "push", "in_app", "sms")


@dataclass(frozen=True)
class Category:
    """``defaults`` lists the channels that are on until a person chooses otherwise. ``required``
    channels are always on and cannot be switched off (security alerts, receipts)."""

    key: str
    label: str
    defaults: frozenset[str] = frozenset({"email", "in_app"})
    required: frozenset[str] = frozenset()
    channels: frozenset[str] = frozenset(CHANNELS)  # the channels this category is ever sent on

    def __post_init__(self) -> None:
        if not self.key or not self.key.replace("_", "").replace(".", "").isalnum():
            raise ValueError("a category key is letters, digits, _ and .")
        for name, group in (
            ("defaults", self.defaults),
            ("required", self.required),
            ("channels", self.channels),
        ):
            if not set(group) <= set(CHANNELS):
                raise ValueError(f"{name} must be among {', '.join(CHANNELS)}")
        if not (self.defaults | self.required) <= self.channels:
            raise ValueError("defaults and required must be channels of the category")


@dataclass
class Preferences:
    """The category list, plus the signing secret for unsubscribe links."""

    categories: Mapping[str, Category]
    secret: str
    _secret: bytes = field(init=False, repr=False)

    def __init__(self, categories: Iterable[Category], secret: str):
        self.categories = {c.key: c for c in categories}
        if not self.categories:
            raise ValueError("at least one category is needed")
        if not secret:
            raise ValueError("a secret is needed to sign unsubscribe links")
        self.secret = ""  # never kept in the repr
        self._secret = secret.encode()

    def _cell(self, category: str, channel: str) -> Category:
        cat = self.categories.get(category)
        if cat is None:
            raise KeyError(f"unknown category {category!r}")
        if channel not in cat.channels:
            raise ValueError(f"{category!r} is not sent by {channel}")
        return cat

    async def matrix(self, session: AsyncSession, user_sub: str) -> dict[str, dict[str, bool]]:
        """Every category and each of its channels, with whether it is on for this person."""
        rows = (
            await session.execute(
                select(NotificationPreference).where(NotificationPreference.user_sub == user_sub)
            )
        ).scalars()
        chosen = {(r.category, r.channel): r.enabled for r in rows}
        out: dict[str, dict[str, bool]] = {}
        for key, cat in self.categories.items():
            out[key] = {
                ch: True if ch in cat.required else chosen.get((key, ch), ch in cat.defaults)
                for ch in CHANNELS
                if ch in cat.channels
            }
        return out

    async def allowed(
        self, session: AsyncSession, user_sub: str, category: str, channel: str
    ) -> bool:
        """Whether to send ``category`` to this person on ``channel``. A channel the category is
        never sent on is False."""
        cat = self.categories.get(category)
        if cat is None:
            raise KeyError(f"unknown category {category!r}")
        if channel not in cat.channels:
            return False
        if channel in cat.required:
            return True
        row = await session.get(NotificationPreference, (user_sub, category, channel))
        return row.enabled if row is not None else channel in cat.defaults

    async def channels_for(self, session: AsyncSession, user_sub: str, category: str) -> list[str]:
        """The channels to use for this person and category, in the order of ``CHANNELS``."""
        m = (await self.matrix(session, user_sub))[category]
        return [ch for ch, on in m.items() if on]

    async def set(
        self, session: AsyncSession, user_sub: str, category: str, channel: str, enabled: bool
    ) -> None:
        cat = self._cell(category, channel)
        if channel in cat.required and not enabled:
            raise ValueError(f"{category!r} always goes by {channel} and cannot be switched off")
        stmt = insert(NotificationPreference).values(
            user_sub=user_sub, category=category, channel=channel, enabled=enabled
        )
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["user_sub", "category", "channel"],
                set_={"enabled": enabled, "updated_at": stmt.excluded.updated_at},
            )
        )

    async def set_many(
        self, session: AsyncSession, user_sub: str, changes: Mapping[str, Mapping[str, bool]]
    ) -> None:
        """Apply ``{category: {channel: enabled}}``; nothing changes if any cell is refused."""
        for category, chans in changes.items():
            for channel, enabled in chans.items():
                cat = self._cell(category, channel)
                if channel in cat.required and not enabled:
                    raise ValueError(f"{category!r} always goes by {channel}")
        for category, chans in changes.items():
            for channel, enabled in chans.items():
                await self.set(session, user_sub, category, channel, enabled)

    async def reset(self, session: AsyncSession, user_sub: str) -> None:
        """Forget a person's choices: every cell goes back to its default."""
        await session.execute(
            delete(NotificationPreference).where(NotificationPreference.user_sub == user_sub)
        )

    # -- one-click unsubscribe -------------------------------------------------------------

    def unsubscribe_token(self, user_sub: str, category: str, channel: str) -> str:
        """A link token that switches off one category on one channel. Signed, no expiry (an
        unsubscribe link must keep working), and it can only ever switch that cell off."""
        self._cell(category, channel)
        body = base64.urlsafe_b64encode(f"{user_sub}\n{category}\n{channel}".encode()).rstrip(b"=")
        return f"{body.decode()}.{self._sign(body)}"

    def _sign(self, body: bytes) -> str:
        return hmac.new(self._secret, b"notif-unsub:" + body, hashlib.sha256).hexdigest()[:32]

    def read_token(self, token: str) -> tuple[str, str, str] | None:
        body, _, sig = token.partition(".")
        if not body or not hmac.compare_digest(self._sign(body.encode()), sig):
            return None
        try:
            sub, category, channel = (
                base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode().split("\n")
            )
        except Exception:
            return None
        return (sub, category, channel) if category in self.categories else None

    async def unsubscribe(self, session: AsyncSession, token: str) -> tuple[str, str] | None:
        """Switch off what the token names; returns ``(category, channel)``, or None for a bad
        token. A required category is left on and answers None too."""
        parts = self.read_token(token)
        if parts is None:
            return None
        sub, category, channel = parts
        try:
            await self.set(session, sub, category, channel, False)
        except ValueError:
            return None
        return category, channel
