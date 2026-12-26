from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from tsp.db import Base


class Policy(Base):
    """How much a reader gets free: ``free_items`` different items per ``window_days``."""

    __tablename__ = "pw_policies"
    __mapper_args__ = {"eager_defaults": True}  # created_at is read back on insert

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=lambda: uuid.uuid4().hex)
    org_id: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    free_items: Mapped[int] = mapped_column(Integer)
    window_days: Mapped[int] = mapped_column(Integer)
    wall: Mapped[str] = mapped_column(Text, server_default="hard")
    applies_to: Mapped[list[str]] = mapped_column(
        JSONB, server_default="[]"
    )  # item types; empty = all
    require_account_after: Mapped[int | None] = mapped_column(Integer)
    # count free items separately for each topic (the item's first topic), not across all of them
    per_topic: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    # clock_timestamp, not now(): two policies made in one transaction still keep their order
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("clock_timestamp()")
    )


class Read(Base):
    __tablename__ = "pw_reads"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    org_id: Mapped[str] = mapped_column(Text)
    user_id: Mapped[str | None] = mapped_column(Text)
    meter_id: Mapped[str | None] = mapped_column(Text)
    item_id: Mapped[str] = mapped_column(Text)
    topic: Mapped[str] = mapped_column(Text, server_default="", default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Gift(Base):
    __tablename__ = "pw_gifts"

    token_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column(Text)
    item_id: Mapped[str] = mapped_column(Text)
    giver_user_id: Mapped[str] = mapped_column(Text)
    max_uses: Mapped[int] = mapped_column(Integer)
    uses: Mapped[int] = mapped_column(Integer, server_default="0")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Credit(Base):
    __tablename__ = "pw_credits"

    user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column(Text, primary_key=True)
    balance: Mapped[int] = mapped_column(Integer, server_default="0")


class Unlock(Base):
    __tablename__ = "pw_unlocks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    subject: Mapped[str] = mapped_column(Text)
    org_id: Mapped[str] = mapped_column(Text)
    item_id: Mapped[str] = mapped_column(Text)
    via: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (UniqueConstraint("subject", "org_id", "item_id", name="uq_pw_unlocks"),)


class OfferGrant(Base):
    """A trial extension or winback offer made to one reader (see ``tsp.paywall.offers``)."""

    __tablename__ = "pw_offers"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=lambda: uuid.uuid4().hex)
    org_id: Mapped[str] = mapped_column(Text)
    user_id: Mapped[str] = mapped_column(Text)
    rule_code: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    days: Mapped[int] = mapped_column(Integer, server_default="0")
    discount_percent: Mapped[int] = mapped_column(Integer, server_default="0")
    state: Mapped[str] = mapped_column(Text, server_default="granted")  # granted | redeemed | void
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    redeemed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_pw_offers_user", "org_id", "user_id"),)
