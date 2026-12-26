from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from tsp.db import Base

_TS = DateTime(timezone=True)


class Poll(Base):
    __tablename__ = "en_polls"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    org_id: Mapped[str] = mapped_column(Text)
    item_id: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)  # scale1d | scale2d | single | multi
    # {"x": {"label": "...", "min": 0, "max": 10, "min_label": "...", "max_label": "..."}, "y": {...},
    #  "before_required": true}; a choice poll has {"options": ["...", ...], "max_picks": 1}
    axes: Mapped[dict[str, Any]] = mapped_column(JSONB)
    opens_at: Mapped[datetime | None] = mapped_column(_TS)
    closes_at: Mapped[datetime | None] = mapped_column(_TS)
    frozen_at: Mapped[datetime | None] = mapped_column(_TS)  # set when the closing job froze it
    final: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # the result at that moment

    __table_args__ = (Index("ix_en_polls_item", "org_id", "item_id"),)


class Response(Base):
    __tablename__ = "en_responses"

    poll_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("en_polls.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    phase: Mapped[str] = mapped_column(Text, primary_key=True)  # before | after
    x: Mapped[float] = mapped_column(Float)
    y: Mapped[float | None] = mapped_column(Float)
    picks: Mapped[list[int] | None] = mapped_column(JSONB)  # single | multi polls; x is 0 there
    at: Mapped[datetime] = mapped_column(_TS, server_default=func.now())


class Receipt(Base):
    __tablename__ = "en_receipts"

    user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    item_id: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column(Text)
    version_id: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(_TS, server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(_TS)
    expected_seconds: Mapped[int | None] = mapped_column(Integer)
    dwell_seconds: Mapped[int] = mapped_column(Integer, server_default="0")
    max_scroll: Mapped[float] = mapped_column(Float, server_default="0")
    reached_end: Mapped[bool] = mapped_column(Boolean, server_default="false")
    served_full: Mapped[bool] = mapped_column(Boolean, server_default="true")


class Streak(Base):
    __tablename__ = "en_streaks"

    user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column(Text, primary_key=True)
    period: Mapped[str] = mapped_column(Text, primary_key=True, server_default="week")
    current: Mapped[int] = mapped_column(Integer, server_default="0")
    best: Mapped[int] = mapped_column(Integer, server_default="0")
    last_period_key: Mapped[str | None] = mapped_column(Text)  # the last week the goal was met
    progress_key: Mapped[str | None] = mapped_column(Text)  # the week being counted now
    progress_count: Mapped[int] = mapped_column(Integer, server_default="0")


class Point(Base):
    __tablename__ = "en_points"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(Text)
    org_id: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    points: Mapped[int] = mapped_column(Integer)
    ref_kind: Mapped[str] = mapped_column(Text, server_default="")
    ref_id: Mapped[str] = mapped_column(Text, server_default="")
    at: Mapped[datetime] = mapped_column(_TS, server_default=func.now())

    __table_args__ = (
        UniqueConstraint(
            "user_id", "org_id", "reason", "ref_kind", "ref_id", name="uq_en_points_ref"
        ),
        Index("ix_en_points_user", "user_id", "org_id"),
    )


class Badge(Base):
    __tablename__ = "en_badges"

    user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column(Text, primary_key=True)
    badge: Mapped[str] = mapped_column(Text, primary_key=True)
    at: Mapped[datetime] = mapped_column(_TS, server_default=func.now())


class OnboardingStep(Base):
    __tablename__ = "en_onboarding"

    user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column(Text, primary_key=True)
    step: Mapped[str] = mapped_column(Text, primary_key=True)
    completed_at: Mapped[datetime] = mapped_column(_TS, server_default=func.now())


class Submission(Base):
    """A reader's take on an item: a side and some text. Replies, when switched on, are ``Reply`` rows."""

    __tablename__ = "en_submissions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    org_id: Mapped[str] = mapped_column(Text)
    item_id: Mapped[str] = mapped_column(Text)
    user_id: Mapped[str] = mapped_column(Text)
    author_name: Mapped[str] = mapped_column(Text, server_default="")
    side: Mapped[str] = mapped_column(Text)  # free text, for example for | against
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        Text, server_default="pending"
    )  # pending|accepted|rejected|appealed
    needs_review: Mapped[bool] = mapped_column(Boolean, server_default="false")
    reasons: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]")
    scores: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    points_awarded: Mapped[int] = mapped_column(Integer, server_default="0")
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    appeal_complaint_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(_TS, server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(_TS)

    __table_args__ = (
        UniqueConstraint("item_id", "user_id", "side", name="uq_en_submissions_take"),
    )


class PollSnapshot(Base):
    """A poll's aggregate at one hour (see ``jobs.snapshot_polls``)."""

    __tablename__ = "en_poll_snapshots"

    poll_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("en_polls.id", ondelete="CASCADE"), primary_key=True
    )
    at: Mapped[datetime] = mapped_column(_TS, primary_key=True)
    org_id: Mapped[str] = mapped_column(Text)
    n_before: Mapped[int] = mapped_column(Integer)
    n_after: Mapped[int] = mapped_column(Integer)
    before: Mapped[Any] = mapped_column(JSONB)
    after: Mapped[Any] = mapped_column(JSONB)
    mean_shift: Mapped[Any] = mapped_column(JSONB)


class Reaction(Base):
    """A reader's one reaction to an item (a kind from the configured list)."""

    __tablename__ = "en_reactions"

    user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    item_id: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(_TS, server_default=func.now())

    __table_args__ = (Index("ix_en_reactions_item", "org_id", "item_id", "kind"),)


class Reply(Base):
    """A reply to an accepted take, or to another reply of the same take (see ``tsp.engage.replies``).
    Off unless ``EngageConfig.reply_depth`` is set. ``status``: accepted | rejected | removed."""

    __tablename__ = "en_replies"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    org_id: Mapped[str] = mapped_column(Text)
    item_id: Mapped[str] = mapped_column(Text)
    take_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("en_submissions.id", ondelete="CASCADE")
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("en_replies.id", ondelete="CASCADE")
    )
    depth: Mapped[int] = mapped_column(Integer)  # 1 = a reply to the take itself
    user_id: Mapped[str] = mapped_column(Text)
    author_name: Mapped[str] = mapped_column(Text, server_default="")
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="accepted")
    reason: Mapped[str] = mapped_column(Text, server_default="")  # why it was rejected or removed
    created_at: Mapped[datetime] = mapped_column(_TS, server_default=text("clock_timestamp()"))
    decided_at: Mapped[datetime | None] = mapped_column(_TS)

    __table_args__ = (
        Index("ix_en_replies_take", "take_id", "created_at"),
        Index("ix_en_replies_user", "user_id"),
    )
