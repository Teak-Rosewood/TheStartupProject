from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .config import EngageConfig
from .polls import PollError, Polls
from .receipts import TooManyPings
from .service import Engage


class PingBody(BaseModel):
    org_id: str
    dwell: float = Field(ge=0, le=86400)
    scroll: float = Field(ge=0, le=1)
    reached_end: bool = False


class PollBody(BaseModel):
    item_id: str = Field(min_length=1, max_length=200)
    kind: str  # scale1d | scale2d | single | multi
    axes: dict[str, Any]
    opens_at: datetime | None = None
    closes_at: datetime | None = None


class AnswerBody(BaseModel):
    phase: str
    x: float | None = None
    y: float | None = None
    picks: list[int] | None = Field(
        default=None, description="Option numbers, on single and multiple choice polls"
    )


# -- response models (readers' routes; they name the shapes in the generated API client) ----------


class PingOut(BaseModel):
    read: bool
    points: int
    badges: list[str]
    streak_week_met: bool


class PollAnswer(BaseModel):
    x: float
    y: float | None = None
    picks: list[int] | None = None
    at: datetime


class PollAnswers(BaseModel):
    """The reader's own answers; None until given."""

    before: PollAnswer | None = None
    after: PollAnswer | None = None


class PollOut(BaseModel):
    id: str
    kind: str
    axes: dict[str, Any]
    opens_at: datetime | None
    closes_at: datetime | None
    shift: tuple[float, float | None] | None = Field(
        description="(dx, dy) from before to after, once both are answered; dy is null on one axis"
    )
    mine: PollAnswers


class AnswerOut(BaseModel):
    points: int
    shift: tuple[float, float | None] | None


class MeanShift(BaseModel):
    n: int
    dx: float
    dy: float | None


class PollAggregate(BaseModel):
    """Histograms of ``bins`` buckets per axis (a list on one axis, rows of y by columns of x on
    two). On a choice poll ``before`` and ``after`` count the picks of each option, and
    ``mean_shift.dx`` is the share of readers whose picks changed. Each part is null while fewer
    than ``min_k`` people are behind it."""

    n_before: int
    n_after: int
    before: list[int] | list[list[int]] | None
    after: list[int] | list[list[int]] | None
    mean_shift: MeanShift | None
    min_k: int


class PollSnapshotOut(BaseModel):
    at: datetime
    n_before: int
    n_after: int
    before: list[int] | list[list[int]] | None
    after: list[int] | list[list[int]] | None
    mean_shift: MeanShift | None


class PollSeries(BaseModel):
    """A poll's aggregate hour by hour, oldest first, for a chart. Each part is null while fewer
    than ``min_k`` people were behind it, exactly as in the live aggregate."""

    poll_id: str
    min_k: int
    snapshots: list[PollSnapshotOut]


class OnboardingOut(BaseModel):
    points: int
    remaining: list[str]


class EligibilityOut(BaseModel):
    ok: bool
    reasons: list[str] = Field(
        description="not_signed_in, not_subscribed, onboarding_incomplete or not_read"
    )
    onboarding_remaining: list[str]


class SubmissionRef(BaseModel):
    id: str
    status: str


class AppealRef(BaseModel):
    reference: str


class CreatedPoll(BaseModel):
    id: str
    item_id: str
    kind: str
    axes: dict[str, Any]
    opens_at: datetime | None
    closes_at: datetime | None
    frozen_at: datetime | None = Field(
        default=None, description="When the poll closed and its result was frozen"
    )


class ScheduleBody(BaseModel):
    opens_at: datetime | None = None
    closes_at: datetime | None = None


class QueuedSubmission(BaseModel):
    id: str
    item_id: str
    side: str
    body: str
    reasons: list[Any] = Field(description="Why moderation held it for review")
    scores: dict[str, Any] = Field(description="The moderation scores, by category")


class ModeratorRow(BaseModel):
    sub: str = Field(description="The reviewer's subject id")
    reviews: int
    accepted: int
    rejected: int
    appeals: int = Field(description="Appeals this person decided")
    upheld: int = Field(description="Of those, decided for the reader")


class ModerationStats(BaseModel):
    waiting: int = Field(description="Takes held for a person")
    oldest_waiting_seconds: float | None
    open_appeals: int
    decided_reviews: int
    median_seconds_to_decide: float | None = Field(
        description="From the take being sent to a person deciding it"
    )
    appeals_decided: int
    overturn_rate: float | None = Field(description="Share of decided appeals that were upheld")
    moderators: list[ModeratorRow]


class AppealedSubmission(BaseModel):
    id: str
    item_id: str
    side: str
    body: str
    reasons: list[Any] = Field(description="Why the take was rejected")
    complaint_id: str = Field(description="The complaints desk entry the appeal opened")
    reference: str = Field(description="The reference the reader was given")
    appeal: str = Field(description="The complaint's text, with the reader's message")
    appealed_at: datetime


class PublicTake(BaseModel):
    id: str
    side: str
    body: str
    author: str
    points: int
    at: datetime | None


class PublicTakes(BaseModel):
    total: int
    items: list[PublicTake]


class PollHistory(BaseModel):
    """One poll the reader answered, with any publisher."""

    poll_id: str
    before: PollAnswer | None = None
    after: PollAnswer | None = None
    shift: tuple[float, float | None] | None = Field(
        description="(dx, dy) from before to after, once both are answered; dy is null on one axis"
    )


class StreakOut(BaseModel):
    current: int = Field(description="consecutive weeks that met the goal")
    best: int
    week: str = Field(description="this ISO week in the organization's time zone, e.g. 2026-W41")
    progress: int = Field(description="items finished so far this week")
    goal: int
    met_this_week: bool


class OnboardingState(BaseModel):
    done: list[str]
    remaining: list[str]


class EngageMeOut(BaseModel):
    """The reader's private history with one publisher (polls cover every publisher)."""

    polls: list[PollHistory]
    streak: StreakOut
    points: int
    badges: list[str]
    onboarding: OnboardingState
    reads: int = Field(description="items finished with this publisher")


class MySubmission(BaseModel):
    """One of the reader's own takes, with any publisher, and where moderation stands."""

    id: str
    item_id: str
    side: str
    body: str
    status: str = Field(description="pending, accepted, rejected or appealed")
    reasons: list[str] = Field(description="why it was rejected, or flagged for a person")
    needs_review: bool
    points: int
    appeal: str | None = Field(description="the appeal's complaint id, once appealed")


def build_router(
    account: Callable[..., Any],
    session: Callable[..., Any],
    cfg: EngageConfig | None = None,
    *,
    allow_ping: Callable[[str], Any] | None = None,
) -> APIRouter:
    """Signed-in readers only. ``org_id`` is the publishing organization (a namespace, not a
    permission). Serving the full item calls ``Receipts.start`` on the server; the page sends pings."""
    cfg = cfg or EngageConfig()
    r = APIRouter(prefix="/engage")

    def engage(s: AsyncSession) -> Engage:
        return Engage(s, cfg, allow_ping=allow_ping)

    @r.get("/me")
    async def me(
        org_id: str, u: Any = Depends(account), s: AsyncSession = Depends(session)
    ) -> EngageMeOut:
        return EngageMeOut.model_validate(await engage(s).me(u.sub, org_id))

    @r.post("/receipts/{item_id}/ping")
    async def ping(
        item_id: str, body: PingBody, u: Any = Depends(account), s: AsyncSession = Depends(session)
    ) -> PingOut:
        e = engage(s)
        try:
            await e.receipts.ping(u.sub, item_id, body.dwell, body.scroll, body.reached_end)
        except TooManyPings as ex:
            raise HTTPException(429, "too many pings") from ex
        except LookupError as ex:
            raise HTTPException(404, str(ex)) from ex
        out = await e.record_read(u.sub, body.org_id, item_id)
        return PingOut(
            read=out.newly_read,
            points=out.points,
            badges=out.badges,
            streak_week_met=out.streak_week_met,
        )

    @r.get("/polls")
    async def polls_for_item(
        org_id: str, item_id: str, u: Any = Depends(account), s: AsyncSession = Depends(session)
    ) -> list[PollOut]:
        e = engage(s)
        out = []
        for p in await e.polls.for_item(org_id, item_id):
            out.append(
                PollOut(
                    id=str(p.id),
                    kind=p.kind,
                    axes=p.axes,
                    opens_at=p.opens_at,
                    closes_at=p.closes_at,
                    shift=await e.polls.shift(u.sub, p.id),
                    mine=PollAnswers.model_validate(await e.polls.answers(u.sub, p.id)),
                )
            )
        return out

    @r.post("/polls/{poll_id}/answers", status_code=201)
    async def answer(
        poll_id: uuid.UUID,
        body: AnswerBody,
        u: Any = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> AnswerOut:
        e = engage(s)
        try:
            paid = await e.respond_to_poll(u.sub, poll_id, body.phase, body.x, body.y, body.picks)
        except LookupError as ex:
            raise HTTPException(404, str(ex)) from ex
        except PollError as ex:
            raise HTTPException(422, detail={"type": "poll_rejected", "message": str(ex)}) from ex
        return AnswerOut(points=paid, shift=await e.polls.shift(u.sub, poll_id))

    @r.get("/polls/{poll_id}/aggregate")
    async def aggregate(
        poll_id: uuid.UUID, u: Any = Depends(account), s: AsyncSession = Depends(session)
    ) -> PollAggregate:
        e = engage(s)
        try:
            return PollAggregate.model_validate(await e.polls.aggregate(poll_id))
        except LookupError as ex:
            raise HTTPException(404, str(ex)) from ex

    @r.post("/onboarding/{step}")
    async def onboarding(
        step: str, org_id: str, u: Any = Depends(account), s: AsyncSession = Depends(session)
    ) -> OnboardingOut:
        e = engage(s)
        try:
            paid = await e.complete_onboarding(u.sub, org_id, step)
        except ValueError as ex:
            raise HTTPException(404, str(ex)) from ex
        return OnboardingOut(points=paid, remaining=await e.onboarding.remaining(u.sub, org_id))

    return r


class SubmitBody(BaseModel):
    org_id: str
    side: str = Field(min_length=1, max_length=40)
    body: str = Field(min_length=1, max_length=5000)


class AppealBody(BaseModel):
    message: str = Field(min_length=1, max_length=3000)
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)


class ReviewBody(BaseModel):
    accept: bool
    note: str = Field(default="", max_length=1000)


class AppealDecisionBody(BaseModel):
    upheld: bool
    resolution: str = Field(min_length=1, max_length=3000)


def build_staff_router(
    principal: Callable[..., Any],
    session: Callable[..., Any],
    cfg: EngageConfig | None = None,
) -> APIRouter:
    """Staff routes: create a poll on an item. ``principal`` is the CMS staff dependency; the poll
    is created in the principal's organization and needs the ``editor`` role."""
    cfg = cfg or EngageConfig()
    r = APIRouter(prefix="/engage/staff")

    @r.post("/polls", status_code=201)
    async def create_poll(
        body: PollBody, p: Any = Depends(principal), s: AsyncSession = Depends(session)
    ) -> CreatedPoll:
        if "editor" not in p.roles:
            raise HTTPException(403, "needs the editor role")
        try:
            poll = await Engage(s, cfg).polls.create(
                p.org_id,
                body.item_id,
                body.kind,
                body.axes,
                opens_at=body.opens_at,
                closes_at=body.closes_at,
            )
        except PollError as ex:
            raise HTTPException(422, str(ex)) from ex
        return CreatedPoll(
            id=str(poll.id),
            item_id=poll.item_id,
            kind=poll.kind,
            axes=poll.axes,
            opens_at=poll.opens_at,
            closes_at=poll.closes_at,
        )

    def created(poll: Any) -> CreatedPoll:
        return CreatedPoll(
            id=str(poll.id),
            item_id=poll.item_id,
            kind=poll.kind,
            axes=poll.axes,
            opens_at=poll.opens_at,
            closes_at=poll.closes_at,
            frozen_at=poll.frozen_at,
        )

    @r.put("/polls/{poll_id}/schedule")
    async def schedule_poll(
        poll_id: uuid.UUID,
        body: ScheduleBody,
        p: Any = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> CreatedPoll:
        """Set when a poll opens and closes. Once it has opened only the closing time can change."""
        if "editor" not in p.roles:
            raise HTTPException(403, "needs the editor role")
        try:
            poll = await Engage(s, cfg).polls.reschedule(
                p.org_id, poll_id, opens_at=body.opens_at, closes_at=body.closes_at
            )
        except LookupError as ex:
            raise HTTPException(404, str(ex)) from ex
        except PollError as ex:
            raise HTTPException(422, str(ex)) from ex
        return created(poll)

    @r.post("/polls/{poll_id}/close")
    async def close_poll(
        poll_id: uuid.UUID, p: Any = Depends(principal), s: AsyncSession = Depends(session)
    ) -> CreatedPoll:
        """Close a poll now and freeze its result."""
        if "editor" not in p.roles:
            raise HTTPException(403, "needs the editor role")
        try:
            poll = await Engage(s, cfg).polls.close_now(p.org_id, poll_id)
        except LookupError as ex:
            raise HTTPException(404, str(ex)) from ex
        return created(poll)

    return r


def build_submissions_router(
    account: Callable[..., Any],
    session: Callable[..., Any],
    submissions_factory: Callable[[AsyncSession], Any],
    principal: Callable[..., Any] | None = None,
    *,
    allow_submit: Callable[[str], Awaitable[bool]] | None = None,
) -> APIRouter:
    """Readers' takes. ``account`` is the signed-in user; ``principal`` (the CMS staff dependency)
    enables the review queue and appeal decisions. Public reading needs no sign-in.

    ``allow_submit(user_sub)`` is asked before each submit or edit, because each one starts a
    moderation run that calls a model; when it says no the reader gets 429 ``rate_limited``."""
    from tsp.audit import Actor
    from tsp.cms import Principal

    from .submissions import SubmissionError

    r = APIRouter(prefix="/engage")

    def staff(p: Principal) -> Actor:
        if "reviewer" not in p.roles:
            raise HTTPException(403, "needs the reviewer role")
        return Actor(p.sub, "reviewer")

    async def guard(coro: Any) -> Any:
        try:
            return await coro
        except LookupError as ex:
            raise HTTPException(404, str(ex)) from ex
        except SubmissionError as ex:
            raise HTTPException(
                422, detail={"type": "submission_rejected", "message": str(ex)}
            ) from ex

    @r.get("/items/{item_id}/eligibility")
    async def eligibility(
        item_id: str, org_id: str, u: Any = Depends(account), s: AsyncSession = Depends(session)
    ) -> EligibilityOut:
        e = await submissions_factory(s).can_submit(u.sub, org_id, item_id)
        return EligibilityOut(
            ok=e.ok, reasons=e.reasons, onboarding_remaining=e.onboarding_remaining
        )

    @r.put("/items/{item_id}/submission")
    async def submit(
        item_id: str,
        body: SubmitBody,
        u: Any = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> SubmissionRef:
        if allow_submit is not None and not await allow_submit(u.sub):
            raise HTTPException(
                429,
                detail={
                    "type": "rate_limited",
                    "message": "too many takes submitted, try again later",
                },
            )
        sub = await guard(
            submissions_factory(s).submit(
                u.sub,
                body.org_id,
                item_id,
                body.side,
                body.body,
                author_name=getattr(u, "name", "") or "",
            )
        )
        return SubmissionRef(id=str(sub.id), status=sub.status)

    @r.get("/me/submissions")
    async def mine(
        u: Any = Depends(account), s: AsyncSession = Depends(session)
    ) -> list[MySubmission]:
        return [MySubmission.model_validate(x) for x in await submissions_factory(s).mine(u.sub)]

    @r.post("/submissions/{submission_id}/appeal", status_code=201)
    async def appeal(
        submission_id: uuid.UUID,
        body: AppealBody,
        u: Any = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> AppealRef:
        c = await guard(
            submissions_factory(s).appeal(
                u.sub, submission_id, name=body.name, email=body.email, message=body.message
            )
        )
        return AppealRef(reference=c.reference)

    @r.get("/public/items/{item_id}/submissions")
    async def public(
        item_id: str,
        org_id: str,
        side: str | None = None,
        limit: int = 20,
        offset: int = 0,
        s: AsyncSession = Depends(session),
    ) -> PublicTakes:
        return PublicTakes.model_validate(
            await submissions_factory(s).public(org_id, item_id, side, limit=limit, offset=offset)
        )

    if principal is not None:

        @r.get("/staff/review-queue")
        async def queue(
            p: Principal = Depends(principal), s: AsyncSession = Depends(session)
        ) -> list[QueuedSubmission]:
            staff(p)
            return [
                QueuedSubmission(
                    id=str(x.id),
                    item_id=x.item_id,
                    side=x.side,
                    body=x.body,
                    reasons=x.reasons,
                    scores=x.scores,
                )
                for x in await submissions_factory(s).review_queue(p.org_id)
            ]

        @r.get("/staff/moderation-stats")
        async def moderation_stats(
            days: int | None = Query(default=None, ge=1, le=3650),
            p: Principal = Depends(principal),
            s: AsyncSession = Depends(session),
        ) -> ModerationStats:
            staff(p)
            since = datetime.now(UTC) - timedelta(days=days) if days else None
            return ModerationStats(**await submissions_factory(s).moderator_stats(p.org_id, since))

        @r.get("/staff/appeals")
        async def appeals(
            p: Principal = Depends(principal), s: AsyncSession = Depends(session)
        ) -> list[AppealedSubmission]:
            staff(p)
            return [
                AppealedSubmission(
                    id=str(x.id),
                    item_id=x.item_id,
                    side=x.side,
                    body=x.body,
                    reasons=x.reasons,
                    complaint_id=str(c.id),
                    reference=c.reference,
                    appeal=c.body,
                    appealed_at=c.received_at,
                )
                for x, c in await submissions_factory(s).open_appeals(p.org_id)
            ]

        @r.post("/staff/submissions/{submission_id}/review")
        async def review(
            submission_id: uuid.UUID,
            body: ReviewBody,
            p: Principal = Depends(principal),
            s: AsyncSession = Depends(session),
        ) -> SubmissionRef:
            sub = await guard(
                submissions_factory(s).review(
                    p.org_id, submission_id, staff(p), body.accept, body.note
                )
            )
            return SubmissionRef(id=str(sub.id), status=sub.status)

        @r.post("/staff/submissions/{submission_id}/appeal")
        async def decide_appeal(
            submission_id: uuid.UUID,
            body: AppealDecisionBody,
            p: Principal = Depends(principal),
            s: AsyncSession = Depends(session),
        ) -> SubmissionRef:
            sub = await guard(
                submissions_factory(s).resolve_appeal(
                    p.org_id,
                    submission_id,
                    staff(p),
                    upheld=body.upheld,
                    resolution=body.resolution,
                )
            )
            return SubmissionRef(id=str(sub.id), status=sub.status)

    return r


def build_public_router(session: Callable[..., Any], cfg: EngageConfig | None = None) -> APIRouter:
    """Anonymous chart data under ``/public/engage``: ``GET /polls/{poll_id}/history`` returns the
    hourly snapshots of one poll (``limit`` newest, default 168 = a week). Only aggregates with at
    least ``min_k`` people behind them are ever stored with values, so nothing here identifies a
    reader. A poll id is a random UUID, but treat it as public once its story is."""
    cfg = cfg or EngageConfig()
    r = APIRouter(prefix="/public/engage")

    @r.get("/polls/{poll_id}/history")
    async def history(
        poll_id: uuid.UUID,
        response: Response,
        limit: int = Query(default=168, ge=1, le=1000),
        s: AsyncSession = Depends(session),
    ) -> PollSeries:
        try:
            rows = await Polls(s, min_k=cfg.min_k, bins=cfg.bins).snapshots(poll_id, limit)
        except LookupError as ex:
            raise HTTPException(404, "not found") from ex
        response.headers["Cache-Control"] = "public, max-age=300"
        return PollSeries(
            poll_id=str(poll_id),
            min_k=cfg.min_k,
            snapshots=[PollSnapshotOut.model_validate(x, from_attributes=True) for x in rows],
        )

    return r
