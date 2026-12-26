from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .models import CandidateRow, TopicChange
from .service import TrendsError, TrendsService


class Decision(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class MergeBody(BaseModel):
    sources: list[str] = Field(min_length=1, max_length=20, description="Topic keys to fold in")
    into: str = Field(min_length=1, max_length=80, description="The topic that keeps them")
    label: str | None = Field(default=None, max_length=200, description="Name, if `into` is new")


class SplitPart(BaseModel):
    label: str = Field(min_length=1, max_length=200)
    keywords: list[str] = Field(min_length=1, max_length=50)


class SplitBody(BaseModel):
    parts: dict[str, SplitPart] = Field(description="New topic key to its label and keywords")
    keep_original: bool = False


class TopicChangeOut(BaseModel):
    id: str
    at: datetime | None
    kind: str = Field(description="merge or split")
    source_keys: list[str]
    target_keys: list[str]
    actor: str | None
    moved_signals: int
    moved_candidates: int
    details: dict[str, Any]


def _change(c: TopicChange) -> TopicChangeOut:
    return TopicChangeOut(
        id=c.id, at=c.at, kind=c.kind, source_keys=list(c.source_keys),
        target_keys=list(c.target_keys), actor=c.actor, moved_signals=c.moved_signals,
        moved_candidates=c.moved_candidates, details=c.details,
    )  # fmt: skip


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

    admin = org_member("admin")

    @r.post("/topics/merge")
    async def merge(
        org_id: str, body: MergeBody, u: Any = Depends(account), _: Any = Depends(admin),
        s: AsyncSession = Depends(session),
    ) -> TopicChangeOut:  # fmt: skip
        """Fold topics into one, keeping their signals and candidates (owners and admins)."""
        try:
            return _change(
                await svc.merge_topics(s, org_id, body.sources, body.into, u.sub, label=body.label)
            )
        except TrendsError as e:
            raise HTTPException(e.status, detail={"type": e.type, "message": str(e)}) from e

    @r.post("/topics/{key}/split")
    async def split(
        org_id: str, key: str, body: SplitBody, u: Any = Depends(account),
        _: Any = Depends(admin), s: AsyncSession = Depends(session),
    ) -> TopicChangeOut:  # fmt: skip
        try:
            parts = {k: (p.label, p.keywords) for k, p in body.parts.items()}
            return _change(
                await svc.split_topic(
                    s, org_id, key, parts, u.sub, keep_original=body.keep_original
                )
            )
        except TrendsError as e:
            raise HTTPException(e.status, detail={"type": e.type, "message": str(e)}) from e

    @r.get("/topic-changes")
    async def topic_changes(
        org_id: str, _: Any = Depends(member), s: AsyncSession = Depends(session)
    ) -> list[TopicChangeOut]:
        return [_change(c) for c in await svc.topic_changes(s, org_id)]

    return r
