from __future__ import annotations

import uuid
from datetime import datetime, time
from typing import Any

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, Text, Time, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column
from tsp.db import Base

_TS = DateTime(timezone=True)


def _id() -> str:
    return uuid.uuid4().hex


class Email(Base):
    """The outbox: one row per message, written in the same transaction as whatever caused it."""

    __tablename__ = "emails"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_id)
    to_addr: Mapped[str] = mapped_column(Text)
    template: Mapped[str] = mapped_column(Text)
    context: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    category: Mapped[str] = mapped_column(Text)  # transactional | marketing
    status: Mapped[str] = mapped_column(
        Text, server_default="queued"
    )  # queued | sent | suppressed | failed
    provider_message_id: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(_TS, server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(_TS)

    __table_args__ = (Index("ix_emails_to_addr", "to_addr"),)


class Suppression(Base):
    """Addresses we must not mail: hard bounces, complaints, and marketing opt-outs."""

    __tablename__ = "email_suppressions"

    email: Mapped[str] = mapped_column(Text, primary_key=True)
    reason: Mapped[str] = mapped_column(Text)  # bounce | complaint | unsubscribed
    created_at: Mapped[datetime] = mapped_column(_TS, server_default=func.now())


class EmailPreference(Base):
    """Marketing consent per address. No row means no consent: marketing is opt-in."""

    __tablename__ = "email_preferences"

    email: Mapped[str] = mapped_column(Text, primary_key=True)
    marketing: Mapped[bool] = mapped_column(Boolean, server_default="false")
    lang: Mapped[str | None] = mapped_column(Text)  # the reader's language, if they chose one
    topics: Mapped[list[str]] = mapped_column(
        ARRAY(Text), server_default="{}"
    )  # digest topics the reader wants; none means everything
    send_hour: Mapped[int | None] = mapped_column(
        Integer
    )  # preferred local hour (0-23) for the digest
    tz: Mapped[str | None] = mapped_column(Text)  # IANA zone that hour is in
    updated_at: Mapped[datetime] = mapped_column(_TS, server_default=func.now())


class NotificationPreference(Base):
    """A choice a person made for one category on one channel (see ``tsp.notify.prefs``)."""

    __tablename__ = "notification_preferences"

    user_sub: Mapped[str] = mapped_column(Text, primary_key=True)
    category: Mapped[str] = mapped_column(Text, primary_key=True)
    channel: Mapped[str] = mapped_column(Text, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean)
    updated_at: Mapped[datetime] = mapped_column(_TS, server_default=func.now())


class NotificationSettings(Base):
    """A person's quiet hours (local wall-clock times in their time zone) and push batching window."""

    __tablename__ = "notification_settings"

    user_sub: Mapped[str] = mapped_column(Text, primary_key=True)
    timezone: Mapped[str] = mapped_column(Text, server_default="UTC")
    quiet_start: Mapped[time | None] = mapped_column(Time)
    quiet_end: Mapped[time | None] = mapped_column(Time)
    batch_minutes: Mapped[int | None] = mapped_column(Integer)  # None = send pushes at once
    updated_at: Mapped[datetime] = mapped_column(_TS, server_default=func.now())


class HeldPush(Base):
    """A push waiting for quiet hours to end or for its batch window to close."""

    __tablename__ = "held_pushes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_sub: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text, server_default="")
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(_TS, server_default=func.now())
    send_after: Mapped[datetime] = mapped_column(_TS)
    sent_at: Mapped[datetime | None] = mapped_column(_TS)

    __table_args__ = (Index("ix_held_pushes_user_sub", "user_sub"),)


class DeviceToken(Base):
    __tablename__ = "device_tokens"

    token: Mapped[str] = mapped_column(Text, primary_key=True)
    user_sub: Mapped[str] = mapped_column(Text)
    platform: Mapped[str] = mapped_column(Text)  # android | ios | web
    created_at: Mapped[datetime] = mapped_column(_TS, server_default=func.now())

    __table_args__ = (Index("ix_device_tokens_user_sub", "user_sub"),)


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_sub: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text, server_default="")
    url: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(_TS, server_default=func.now())
    read_at: Mapped[datetime | None] = mapped_column(_TS)

    __table_args__ = (Index("ix_notifications_user_sub_id", "user_sub", "id"),)


class WebhookEndpoint(Base):
    """An organization's URL that receives signed event deliveries (``tsp.notify.webhooks``)."""

    __tablename__ = "webhook_endpoints"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_id)
    org_id: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    events: Mapped[list[str]] = mapped_column(ARRAY(Text))  # event names, or "*" for every event
    description: Mapped[str] = mapped_column(Text, server_default="")
    secret: Mapped[str] = mapped_column(Text)
    # After a rotation the old secret still signs for a while, so receivers can switch over.
    previous_secret: Mapped[str | None] = mapped_column(Text)
    previous_secret_until: Mapped[datetime | None] = mapped_column(_TS)
    created_at: Mapped[datetime] = mapped_column(_TS, server_default=func.now())
    failures: Mapped[int] = mapped_column(Integer, server_default="0", default=0)  # failed in a row
    disabled_at: Mapped[datetime | None] = mapped_column(_TS)  # turned off: no new events
    disabled_reason: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (Index("ix_webhook_endpoints_org_id", "org_id"),)


class WebhookDelivery(Base):
    """One event for one endpoint, with its attempts. ``status``: pending | delivered | failed."""

    __tablename__ = "webhook_deliveries"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_id)
    org_id: Mapped[str] = mapped_column(Text)
    endpoint_id: Mapped[str] = mapped_column(ForeignKey("webhook_endpoints.id", ondelete="CASCADE"))
    event: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text, server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(_TS)
    last_status: Mapped[int | None] = mapped_column(Integer)  # the receiver's HTTP status
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(_TS, server_default=func.now())
    delivered_at: Mapped[datetime | None] = mapped_column(_TS)

    __table_args__ = (
        Index("ix_webhook_deliveries_org_created", "org_id", "created_at"),
        Index("ix_webhook_deliveries_endpoint_id", "endpoint_id"),
    )
