from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .models import CandidateRow
from .service import TrendsError, TrendsService


class Decision(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class Contributed(BaseModel):
    signal: str
    z: float = Field(description="how far above its recent baseline the signal is, in spreads")
    weight: float
    weight_source: Literal["region", "default", "fallback"] = Field(
        description="region: set for this candidate's region; default: the global weight; fallback: 1.0"
    )
    contribution: float = Field(
        description="weight times z; zero when the signal is not above baseline"
    )
    counted: bool


class ExplainOut(BaseModel):
    candidate_id: str
    label: str
    region: str
    stored_score: float = Field(description="the score the candidate was given when it was made")
    score: float = Field(description="the score from the weights in force now")
    config_changed: bool = Field(description="the weights changed since the candidate was scored")
    summary: str
    contributions: list[Contributed]


def _candidate(c: CandidateRow) -> dict[str, Any]:
    return {
        "id": c.id, "day": c.day, "label": c.label, "region": c.region, "topic_id": c.topic_id,
        "score": c.score,
        "components": c.components, "status": c.status, "picked_by": c.picked_by, "note": c.note,
    }  # fmt: skip


def build_router(
    svc: TrendsService,
    account: Callable[..., Any],
    org_member: Callable[[str], Callable[..., Any]],
    session: Callable[..., Any],
) -> APIRouter:
    """Routes under ``/orgs/{org_id}/trends``. Members read the list; editors (role ``member`` here,
    pass a stricter ``org_member`` if you need one) pick and dismiss."""
    r = APIRouter(prefix="/orgs/{org_id}/trends")
    member = org_member("member")

    @r.get("/candidates")
    async def candidates(
        org_id: str,
        day: date | None = None,
        _: Any = Depends(member),
        s: AsyncSession = Depends(session),
    ) -> list[dict[str, Any]]:
        d = day or (datetime.now(UTC) - timedelta(days=1)).date()
        return [_candidate(c) for c in await svc.candidates(s, org_id, d)]

    @r.get("/candidates/{cid}/explain")
    async def explain(
        org_id: str,
        cid: str,
        _: Any = Depends(member),
        s: AsyncSession = Depends(session),
    ) -> ExplainOut:
        """Why a candidate scored what it did: per signal, its z-score, the weight (and whether the
        region set it) and what it contributed."""
        try:
            row, ex = await svc.explain(s, org_id, cid)
        except TrendsError as e:
            raise HTTPException(e.status, detail={"type": e.type, "message": str(e)}) from e
        return ExplainOut(
            candidate_id=row.id,
            label=row.label,
            region=row.region,
            stored_score=row.score,
            score=round(ex.score, 3),
            config_changed=abs(ex.score - row.score) > 0.01,
            summary=ex.summary,
            contributions=[
                Contributed(
                    signal=c.signal, z=c.z, weight=c.weight, weight_source=c.weight_source,
                    contribution=round(c.contribution, 3), counted=c.counted,
                )
                for c in ex.contributions
            ],
        )  # fmt: skip

    async def decide(
        org_id: str, cid: str, body: Decision, u: Any, s: AsyncSession, pick: bool
    ) -> dict[str, Any]:
        try:
            fn = svc.pick if pick else svc.dismiss
            return _candidate(await fn(s, org_id, cid, u.sub, body.note))
        except TrendsError as e:
            raise HTTPException(e.status, detail={"type": e.type, "message": str(e)}) from e

    @r.post("/candidates/{cid}/pick")
    async def pick(
        org_id: str, cid: str, body: Decision | None = None, u: Any = Depends(account),
        _: Any = Depends(member), s: AsyncSession = Depends(session),
    ) -> dict[str, Any]:  # fmt: skip
        return await decide(org_id, cid, body or Decision(), u, s, True)

    @r.post("/candidates/{cid}/dismiss")
    async def dismiss(
        org_id: str, cid: str, body: Decision | None = None, u: Any = Depends(account),
        _: Any = Depends(member), s: AsyncSession = Depends(session),
    ) -> dict[str, Any]:  # fmt: skip
        return await decide(org_id, cid, body or Decision(), u, s, False)

    return r
