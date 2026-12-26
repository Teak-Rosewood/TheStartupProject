"""Wire reader engagement into the app: polls, receipts, streaks, points (always) and submissions with
model moderation (when an AI provider is configured)."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from tsp.accounts import User
from tsp.cms import ComplaintsDesk
from tsp.engage import (
    EngageConfig,
    Moderator,
    Submissions,
    all_notices,
    build_workflow,
    default_moderators,
    email_notices,
    inapp_notices,
    push_notices,
    push_prompts,
)
from tsp.growth.metrics import parse_prices
from tsp.notify import notify_user
from tsp.pipeline import Price, Runner

from .subscribers import subscriber_check

__all__ = [
    "EngageLimits",
    "EngageModeration",
    "engage_config",
    "engage_limiters",
    "engage_limits",
    "engage_prompt_dirs",
    "engage_thresholds",
    "user_email",
    "subscriber_check",
]

MODERATION_MODEL = "claude-haiku-5-5"


def engage_config(env: Mapping[str, str] | None = None) -> EngageConfig:
    """Settings from the environment; everything has a default.

    ``ENGAGE_TIMEZONE`` (weeks start Monday there), ``ENGAGE_WEEKLY_GOAL``, ``ENGAGE_ONBOARDING_STEPS``
    (comma separated), ``ENGAGE_REQUIRE_SUBSCRIPTION`` (``0`` lets any onboarded reader submit), ``ENGAGE_REPLY_DEPTH``
    (how deep replies to takes nest; ``0``, the default, switches replies off)."""
    e = os.environ if env is None else env
    base = EngageConfig()
    steps = tuple(s.strip() for s in e.get("ENGAGE_ONBOARDING_STEPS", "").split(",") if s.strip())
    return EngageConfig(
        timezone=e.get("ENGAGE_TIMEZONE", base.timezone),
        weekly_goal=int(e.get("ENGAGE_WEEKLY_GOAL", base.weekly_goal)),
        require_subscription=e.get("ENGAGE_REQUIRE_SUBSCRIPTION", "1") != "0",
        required_onboarding=steps or base.required_onboarding,
        reply_depth=max(0, int(e.get("ENGAGE_REPLY_DEPTH", base.reply_depth))),
    )


@dataclass(frozen=True)
class EngageLimits:
    """How often one reader may submit or edit takes (each starts a model-backed moderation run)
    and send reading pings for one item. 0 turns a limit off."""

    submits_per_hour: int = 10
    pings_per_minute: int = 30
    reactions_per_minute: int = 20


def engage_limits(env: Mapping[str, str] | None = None) -> EngageLimits:
    """``ENGAGE_SUBMITS_PER_HOUR`` (default 10) and ``ENGAGE_PINGS_PER_MINUTE`` (default 30, the
    reader components ping every 15 seconds); ``0`` turns one off."""
    e = os.environ if env is None else env
    base = EngageLimits()
    return EngageLimits(
        submits_per_hour=max(0, int(e.get("ENGAGE_SUBMITS_PER_HOUR", base.submits_per_hour))),
        pings_per_minute=max(0, int(e.get("ENGAGE_PINGS_PER_MINUTE", base.pings_per_minute))),
        reactions_per_minute=max(
            0, int(e.get("ENGAGE_REACTIONS_PER_MINUTE", base.reactions_per_minute))
        ),
    )


Limiter = Callable[[str], Awaitable[bool]]


def engage_limiters(state: Any, limits: EngageLimits) -> tuple[Limiter | None, Limiter | None]:
    """``(allow_ping, allow_submit)`` backed by the app's cache (``state.cache``, read per request
    because the app creates it at start). Without a cache configured every request is allowed."""

    def limiter(prefix: str, limit: int, window_s: int) -> Limiter | None:
        if limit <= 0:
            return None

        async def allow(key: str) -> bool:
            cache = getattr(state, "cache", None)
            return cache is None or await cache.allow(f"{prefix}:{key}", limit, window_s)

        return allow

    return (
        limiter("engage-ping", limits.pings_per_minute, 60),
        limiter("engage-submit", limits.submits_per_hour, 3600),
    )


def reaction_limiter(state: Any, limits: EngageLimits) -> Limiter | None:
    """``allow_react`` for ``build_reactions_router``, on the app's cache like the others."""
    if limits.reactions_per_minute <= 0:
        return None

    async def allow(key: str) -> bool:
        cache = getattr(state, "cache", None)
        return cache is None or await cache.allow(
            f"engage-react:{key}", limits.reactions_per_minute, 60
        )

    return allow


def engage_thresholds(env: Mapping[str, str] | None = None) -> dict[str, tuple[float, float]]:
    """``ENGAGE_THRESHOLDS``: ``dimension=fail:flag`` pairs, comma separated, for the default
    rubrics (for example ``civility=0.5:0.7,relevance=0.3:0.5``)."""
    e = os.environ if env is None else env
    out: dict[str, tuple[float, float]] = {}
    for part in e.get("ENGAGE_THRESHOLDS", "").split(","):
        if not part.strip():
            continue
        try:
            dim, values = part.split("=", 1)
            fail, flag = (float(v) for v in values.split(":", 1))
        except ValueError:
            raise ValueError(
                f"ENGAGE_THRESHOLDS: {part.strip()!r} is not dimension=fail:flag"
            ) from None
        out[dim.strip()] = (fail, flag)
    return out


def engage_prompt_dirs(env: Mapping[str, str] | None = None) -> list[Path]:
    """``ENGAGE_PROMPT_DIRS``: folders of a product's own prompt files, comma separated."""
    e = os.environ if env is None else env
    return [Path(d.strip()) for d in e.get("ENGAGE_PROMPT_DIRS", "").split(",") if d.strip()]


async def user_email(session: AsyncSession, sub: str) -> str | None:
    """The address to tell a reader at: none for a closed or disabled account."""
    user = await session.get(User, sub)
    if user is None or user.deleted_at is not None or user.disabled_at is not None:
        return None
    return user.email


def moderation_price(env: Mapping[str, str], model: str) -> Price:
    """USD per million tokens for the moderation model: ``ENGAGE_PRICE_IN`` and ``ENGAGE_PRICE_OUT``
    when set, else the model's entry in ``AI_PROVIDER_PRICES`` (the prices the staff console uses),
    else placeholders for a small model."""
    if "ENGAGE_PRICE_IN" in env or "ENGAGE_PRICE_OUT" in env:
        return Price(
            float(env.get("ENGAGE_PRICE_IN", "1.0")), float(env.get("ENGAGE_PRICE_OUT", "5.0"))
        )
    try:
        listed = parse_prices(env.get("AI_PROVIDER_PRICES", "")).get(model)
    except ValueError:
        listed = None  # the staff console reports a malformed list; do not stop the app here
    return Price(float(listed[0]), float(listed[1])) if listed else Price(1.0, 5.0)


class EngageModeration:
    """The moderation workflow, its runner and the factory for ``Submissions``.

    A product can bring its own rubric: ``moderators`` replaces the default list (a model rubric
    with no model of its own gets ``ENGAGE_MODERATION_MODEL``), ``prompt_dirs`` are pushed after
    the kit's prompts on start so its moderators can use their own prompt keys, and ``prices``
    adds the price of any other model they call. Left out, everything is as before, with
    ``ENGAGE_THRESHOLDS`` and ``ENGAGE_PROMPT_DIRS`` read from the environment."""

    def __init__(
        self,
        cfg: EngageConfig,
        llm: Any,
        flags: Any,
        desk: Any,
        entitled: Any,
        *,
        moderators: Sequence[Moderator] | None = None,
        prompt_dirs: Sequence[str | Path] = (),
        prices: Mapping[str, Price] | None = None,
        email: Any = None,
        push: Any = None,
    ):
        env = os.environ
        model = env.get("ENGAGE_MODERATION_MODEL", MODERATION_MODEL)
        price = moderation_price(env, model)
        mods = (
            list(moderators)
            if moderators is not None
            else default_moderators(
                [w for w in env.get("ENGAGE_BLOCKLIST", "").split(",") if w.strip()],
                thresholds=engage_thresholds(env),
            )
        )
        for m in mods:
            if getattr(m, "model", "x") is None:
                m.model = model  # type: ignore[attr-defined]
        self.cfg, self.desk_factory, self.entitled = cfg, desk, entitled
        self.moderators = mods
        self.prompt_dirs = [Path(d) for d in prompt_dirs] or engage_prompt_dirs(env)
        # Each decision on a take reaches its author as an in-app notification (/me/notifications),
        # by email too with ENGAGE_EMAIL_NOTICES=1 and a notifier (``email``: Notifier.queue), and
        # by push when push is configured (``push``: tsp.notify.push_to_user) and the author has
        # registered a device.
        hooks = [inapp_notices(notify_user)]
        if email is not None and env.get("ENGAGE_EMAIL_NOTICES", "0") == "1":
            hooks.append(email_notices(email, user_email))
        if push is not None:
            hooks.append(push_notices(push))
        self.notices = hooks[0] if len(hooks) == 1 else all_notices(*hooks)
        self.workflow = build_workflow(mods, cfg, on_decided=self.notices)
        self.runner = Runner(
            None, [self.workflow], llm=llm, flags=flags, prices={model: price, **(prices or {})}
        )

    def submissions(self, session: AsyncSession) -> Submissions:
        return Submissions(
            session,
            self.cfg,
            self.runner,
            self.workflow,
            entitled=self.entitled,
            desk=self.desk_factory(session),
            on_decided=self.notices,
        )

    def lifespan(self) -> Any:
        """Give the runner the app's database and make sure the rubric prompts exist (the kit's,
        then the product's)."""

        @asynccontextmanager
        async def run(app: Any) -> AsyncIterator[None]:
            db = getattr(app.state, "db", None)
            if db is not None:
                self.runner.db = db
                async with db.session() as s:
                    await push_prompts(s, *self.prompt_dirs)
            yield

        return run


def desk_for(desk_factory: Any) -> Any:
    return desk_factory if callable(desk_factory) else ComplaintsDesk
