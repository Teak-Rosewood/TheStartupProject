"""Wire reader engagement into the app: polls, receipts, streaks, points (always) and submissions with
model moderation (when an AI provider is configured)."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from tsp.cms import ComplaintsDesk
from tsp.engage import (
    EngageConfig,
    Moderator,
    Submissions,
    build_workflow,
    default_moderators,
    push_prompts,
)
from tsp.pipeline import Price, Runner

from .subscribers import subscriber_check

__all__ = [
    "EngageModeration",
    "engage_config",
    "engage_prompt_dirs",
    "engage_thresholds",
    "subscriber_check",
]

MODERATION_MODEL = "claude-haiku-5-5"


def engage_config(env: Mapping[str, str] | None = None) -> EngageConfig:
    """Settings from the environment; everything has a default.

    ``ENGAGE_TIMEZONE`` (weeks start Monday there), ``ENGAGE_WEEKLY_GOAL``, ``ENGAGE_ONBOARDING_STEPS``
    (comma separated), ``ENGAGE_REQUIRE_SUBSCRIPTION`` (``0`` lets any onboarded reader submit)."""
    e = os.environ if env is None else env
    base = EngageConfig()
    steps = tuple(s.strip() for s in e.get("ENGAGE_ONBOARDING_STEPS", "").split(",") if s.strip())
    return EngageConfig(
        timezone=e.get("ENGAGE_TIMEZONE", base.timezone),
        weekly_goal=int(e.get("ENGAGE_WEEKLY_GOAL", base.weekly_goal)),
        require_subscription=e.get("ENGAGE_REQUIRE_SUBSCRIPTION", "1") != "0",
        required_onboarding=steps or base.required_onboarding,
    )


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
    ):
        env = os.environ
        model = env.get("ENGAGE_MODERATION_MODEL", MODERATION_MODEL)
        # USD per million tokens. Defaults are placeholders for a small model: set the real prices.
        price = Price(
            float(env.get("ENGAGE_PRICE_IN", "1.0")), float(env.get("ENGAGE_PRICE_OUT", "5.0"))
        )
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
        self.workflow = build_workflow(mods, cfg)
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
