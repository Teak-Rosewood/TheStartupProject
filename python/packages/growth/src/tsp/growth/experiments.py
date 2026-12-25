"""A/B experiments over first-party events: stable variant assignment, exposure logging and a
conversion readout.

Assignment is a hash of the experiment key and the visitor, so a visitor sees the same variant on
every visit and in every process, with no table to keep in step. An exposure is an ordinary event
(``experiment_exposed``, with ``experiment`` and ``variant`` properties); a conversion is any other
event by the same visitor after their first exposure.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from . import events

EXPOSURE = "experiment_exposed"
MIN_PER_VARIANT = 100  # fewer exposed visitors than this in any variant: no verdict yet


@dataclass(frozen=True)
class Experiment:
    """``variants`` maps a name to a weight, in the order given; the first is the control."""

    key: str
    variants: Mapping[str, float]

    def __post_init__(self) -> None:
        if not events.NAME.match(self.key):
            raise ValueError("experiment key must be lowercase snake_case")
        if len(self.variants) < 2:
            raise ValueError("an experiment needs at least two variants")
        if any(not isinstance(w, int | float) or w <= 0 for w in self.variants.values()):
            raise ValueError("variant weights must be above 0")

    @property
    def control(self) -> str:
        return next(iter(self.variants))

    def assign(self, who: str) -> str:
        """The visitor's variant. Stable for the same key, visitor and weights."""
        total = sum(self.variants.values())
        digest = hashlib.sha256(f"experiment:{self.key}:{who}".encode()).digest()
        point = int.from_bytes(digest[:8], "big") / 2**64 * total
        running = 0.0
        for name, weight in self.variants.items():
            running += weight
            if point < running:
                return name
        return self.control  # float rounding at the very top edge


def exposure_event(exp: Experiment, anonymous_id: str) -> dict[str, Any]:
    """The event to store when the visitor is shown the experiment (``events.store``)."""
    return {
        "name": EXPOSURE,
        "anonymous_id": anonymous_id,
        "properties": {"experiment": exp.key, "variant": exp.assign(anonymous_id)},
    }


def _z_test(c_a: int, n_a: int, c_b: int, n_b: int) -> tuple[float, float] | None:
    """Two-sided two-proportion z-test: (z, p). None when it can't be computed."""
    if n_a == 0 or n_b == 0:
        return None
    pooled = (c_a + c_b) / (n_a + n_b)
    se = math.sqrt(pooled * (1 - pooled) * (1 / n_a + 1 / n_b))
    if se == 0:
        return None
    z = (c_b / n_b - c_a / n_a) / se
    return z, math.erfc(abs(z) / math.sqrt(2))


async def readout(
    session: AsyncSession,
    exp: Experiment,
    goal: str,
    *,
    since: datetime | None = None,
    alpha: float = 0.05,
) -> dict[str, Any]:
    """Per variant: visitors exposed (first exposure counts), visitors who then did ``goal``,
    the conversion rate, and the lift and p-value against the control. ``verdict`` is ``"waiting"``
    until every variant has ``MIN_PER_VARIANT`` visitors, then ``"winner"`` (a variant beats the
    control with p < ``alpha``), ``"loser"`` (one is worse) or ``"no difference"``."""
    if not events.NAME.match(goal):
        raise ValueError("goal must be an event name")
    rows = (
        await session.execute(
            text(
                "WITH first AS ("
                "  SELECT anonymous_id, min(ts) AS ts, "
                "         (array_agg(properties->>'variant' ORDER BY ts, id))[1] AS variant "
                "  FROM events WHERE name = :exposure AND properties->>'experiment' = :key "
                "    AND (CAST(:since AS timestamptz) IS NULL OR ts >= :since) "
                "  GROUP BY anonymous_id) "
                "SELECT f.variant, count(*), "
                "  count(*) FILTER (WHERE EXISTS (SELECT 1 FROM events e WHERE e.name = :goal "
                "     AND e.anonymous_id = f.anonymous_id AND e.ts >= f.ts)) "
                "FROM first f GROUP BY f.variant"
            ),
            {"exposure": EXPOSURE, "key": exp.key, "goal": goal, "since": since},
        )
    ).all()
    seen = {v: (int(n), int(c)) for v, n, c in rows}
    base_n, base_c = seen.get(exp.control, (0, 0))
    out: list[dict[str, Any]] = []
    for name in exp.variants:
        n, c = seen.get(name, (0, 0))
        item: dict[str, Any] = {
            "variant": name,
            "visitors": n,
            "conversions": c,
            "rate": round(c / n, 4) if n else 0.0,
            "lift": None,
            "p_value": None,
        }
        if name != exp.control and n and base_n and base_c:
            item["lift"] = round((c / n) / (base_c / base_n) - 1, 4)
        if name != exp.control and (t := _z_test(base_c, base_n, c, n)):
            item["p_value"] = round(t[1], 4)
        out.append(item)
    ready = all(v["visitors"] >= MIN_PER_VARIANT for v in out)
    verdict = "waiting"
    if ready:
        verdict = "no difference"
        for v in out[1:]:
            if v["p_value"] is not None and v["p_value"] < alpha:
                verdict = "winner" if v["rate"] > out[0]["rate"] else "loser"
                break
    return {
        "experiment": exp.key,
        "goal": goal,
        "control": exp.control,
        "variants": out,
        "verdict": verdict,
    }


def parse(key: str, variants: Sequence[str] | Mapping[str, float]) -> Experiment:
    """Experiment from a list of names (equal weights) or a name-to-weight mapping."""
    if isinstance(variants, Mapping):
        return Experiment(key, dict(variants))
    return Experiment(key, dict.fromkeys(variants, 1.0))
