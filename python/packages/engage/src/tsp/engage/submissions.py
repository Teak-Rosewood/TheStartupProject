from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Text, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor, record
from tsp.audit.models import AuditLog
from tsp.cms import CmsError, Complaint, ComplaintsDesk
from tsp.pipeline import Runner, Workflow

from .config import EngageConfig
from .models import Submission
from .moderation import Draft, award_for_acceptance, body_hash
from .notices import Decided, tell
from .onboarding import Onboarding
from .receipts import Receipts
from .scope import adopt, scope, scope_all

APPEAL_CATEGORY = "moderation_appeal"
Entitled = Callable[
    [AsyncSession, str, str], Awaitable[bool]
]  # (session, user_id, org_id) -> subscriber?


class SubmissionError(Exception):
    """A request the submission's state or the rules do not allow."""


@dataclass
class Eligibility:
    """Why a reader can or cannot submit. ``reasons`` are machine-readable: ``not_signed_in``,
    ``not_subscribed``, ``onboarding_incomplete``, ``not_read``."""

    ok: bool
    reasons: list[str] = field(default_factory=list)
    onboarding_remaining: list[str] = field(default_factory=list)


def _now() -> datetime:
    return datetime.now(UTC)


class Submissions:
    """A reader's take on an item: pick a side, write a few sentences. No replies, no threads, no
    mentions. Moderation runs as a pipeline workflow; rejected takes can be appealed to the
    complaints desk (category ``moderation_appeal``, which the desk's categories must include)."""

    def __init__(
        self,
        session: AsyncSession,
        cfg: EngageConfig,
        runner: Runner,
        workflow: Workflow,
        *,
        entitled: Entitled | None = None,
        desk: ComplaintsDesk | None = None,
        item_title: Callable[[str, str], Awaitable[str]] | None = None,
        clock: Callable[[], datetime] = _now,
        budget_usd: float | None = 0.05,
        on_decided: Decided | None = None,
    ):
        self.s, self.cfg, self.runner, self.wf = session, cfg, runner, workflow
        self.entitled, self.desk, self._title, self.now, self.budget = (
            entitled,
            desk,
            item_title,
            clock,
            budget_usd,
        )
        self.on_decided = on_decided  # told after a staff review or an appeal decides a take
        self.onboarding = Onboarding(session, cfg)
        self.receipts = Receipts(session, clock=clock)

    # -- preconditions -----------------------------------------------------------------------------

    async def can_submit(self, user_id: str | None, org_id: str, item_id: str) -> Eligibility:
        if not user_id:
            return Eligibility(False, ["not_signed_in"])
        reasons: list[str] = []
        if self.cfg.require_subscription and not (
            self.entitled and await self.entitled(self.s, user_id, org_id)
        ):
            reasons.append("not_subscribed")
        remaining = await self.onboarding.remaining(user_id, org_id)
        if remaining:
            reasons.append("onboarding_incomplete")
        if not await self.receipts.is_read(user_id, item_id, self.cfg.read_policy, org_id=org_id):
            reasons.append("not_read")
        return Eligibility(not reasons, reasons, remaining)

    # -- writing -----------------------------------------------------------------------------------

    async def submit(
        self,
        user_id: str,
        org_id: str,
        item_id: str,
        side: str,
        body: str,
        *,
        author_name: str = "",
    ) -> Submission:
        """Create the take, or edit it while it is not accepted yet; either way it is moderated again."""
        side, body = side.strip(), body.strip()
        if not side or len(side) > 40:
            raise SubmissionError("pick a side (up to 40 characters)")
        if not body:
            raise SubmissionError("write something")
        elig = await self.can_submit(user_id, org_id, item_id)
        if not elig.ok:
            raise SubmissionError("not allowed yet: " + ", ".join(elig.reasons))
        await scope(self.s, org_id)
        sub = (
            await self.s.execute(
                select(Submission)
                .where(
                    Submission.item_id == item_id,
                    Submission.user_id == user_id,
                    Submission.side == side,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if sub is None:
            sub = Submission(
                org_id=org_id,
                item_id=item_id,
                user_id=user_id,
                side=side,
                body=body,
                author_name=author_name[:80],
            )
            try:
                async with self.s.begin_nested():
                    self.s.add(sub)
            except IntegrityError as e:  # the same take, sent a moment ago and saved first
                raise SubmissionError("this take was just sent; reload to see it") from e
        elif sub.status in ("accepted", "appealed"):
            raise SubmissionError(f"this take is {sub.status} and can no longer be edited")
        else:
            sub.body, sub.status, sub.reasons, sub.scores, sub.needs_review = (
                body,
                "pending",
                [],
                {},
                False,
            )
            sub.author_name = author_name[:80] or sub.author_name
        await self.s.flush()
        title = await self._title(org_id, item_id) if self._title else ""
        draft = Draft(str(sub.id), org_id, item_id, user_id, side, body, title)
        sub.run_id = await self.runner.start(
            org_id,
            self.wf,
            {"draft": draft.__dict__, "body_hash": body_hash(body)},
            self.budget,
            session=self.s,
        )
        return sub

    async def get(self, submission_id: uuid.UUID) -> Submission:
        """The take, with the transaction scoped to its organization."""
        sub = await adopt(self.s, Submission, submission_id)
        if sub is None:
            raise LookupError("no such submission")
        return sub

    async def _locked(self, submission_id: uuid.UUID) -> Submission:
        """:meth:`get`, holding the row: a second decision waits and then sees the first."""
        sub = await self.get(submission_id)
        await self.s.refresh(sub, with_for_update=True)
        return sub

    # -- human review of flagged takes -----------------------------------------------------------------

    async def review_queue(self, org_id: str, limit: int = 100) -> list[Submission]:
        await scope(self.s, org_id)
        rows = await self.s.execute(
            select(Submission)
            .where(
                Submission.org_id == org_id,
                Submission.status == "pending",
                Submission.needs_review.is_(True),
            )
            .order_by(Submission.created_at)
            .limit(limit)
        )
        return list(rows.scalars())

    async def review(
        self, org_id: str, submission_id: uuid.UUID, actor: Actor, accept: bool, note: str = ""
    ) -> Submission:
        sub = await self._locked(submission_id)
        if sub.org_id != org_id or sub.status != "pending" or not sub.needs_review:
            raise SubmissionError("this take is not waiting for review")
        if not accept and not note.strip():
            raise SubmissionError("say why it is rejected: the author will read it")
        sub.needs_review, sub.decided_at = False, self.now()
        if accept:
            sub.status, sub.reasons = "accepted", []
            sub.points_awarded = await award_for_acceptance(self.s, sub, self.cfg)
        else:
            sub.status, sub.reasons = "rejected", [note.strip()]
        await record(
            self.s,
            "engage.submission.review",
            actor=actor,
            target=("en_submission", str(sub.id)),
            accepted=accept,
        )
        await tell(self.on_decided, self.s, sub, "review")
        return sub

    # -- appeals ---------------------------------------------------------------------------------------

    async def appeal(
        self, user_id: str, submission_id: uuid.UUID, *, name: str, email: str, message: str
    ) -> Any:
        """Open a complaint about a rejection. One appeal per take."""
        if self.desk is None:
            raise SubmissionError("appeals are not configured")
        sub = await self._locked(submission_id)
        if sub.user_id != user_id:
            raise LookupError("no such submission")
        if sub.status != "rejected":
            raise SubmissionError("only a rejected take can be appealed")
        if sub.appeal_complaint_id is not None:
            raise SubmissionError("this take was already appealed")
        reasons = "; ".join(map(str, sub.reasons)) or "no reason recorded"
        text = f"Appeal of submission {sub.id} on item {sub.item_id}.\nModeration said: {reasons}\nReader says: {message.strip()}"
        try:
            c = await self.desk.intake(sub.org_id, name, email, APPEAL_CATEGORY, text)
        except CmsError as e:
            raise SubmissionError(str(e)) from e
        sub.status, sub.appeal_complaint_id = "appealed", c.id
        return c

    async def open_appeals(
        self, org_id: str, limit: int = 100
    ) -> list[tuple[Submission, Complaint]]:
        """Appealed takes waiting for a decision, oldest appeal first, each with its complaint."""
        await scope(self.s, org_id)
        rows = await self.s.execute(
            select(Submission, Complaint)
            .join(Complaint, Complaint.id == Submission.appeal_complaint_id)
            .where(Submission.org_id == org_id, Submission.status == "appealed")
            .order_by(Complaint.received_at)
            .limit(limit)
        )
        return [(sub, c) for sub, c in rows.tuples()]

    async def resolve_appeal(
        self, org_id: str, submission_id: uuid.UUID, actor: Actor, *, upheld: bool, resolution: str
    ) -> Submission:
        """Decide an appeal: ``upheld`` accepts the take (and pays its points), otherwise it stays rejected.
        The linked complaint is closed with the same resolution text, unless the complaints desk
        already closed it."""
        sub = await self._locked(submission_id)
        if (
            sub.org_id != org_id
            or sub.status != "appealed"
            or sub.appeal_complaint_id is None
            or self.desk is None
        ):
            raise SubmissionError("this take has no open appeal")
        if not resolution.strip():
            raise SubmissionError("say what was decided")
        try:
            complaint = await self.desk.get(org_id, sub.appeal_complaint_id)
            if complaint.closed_at is None:
                await self.desk.resolve(org_id, complaint.id, actor, resolution)
        except (CmsError, LookupError) as e:
            raise SubmissionError(str(e)) from e
        sub.decided_at = self.now()
        if upheld:
            sub.status, sub.reasons = "accepted", []
            sub.points_awarded = await award_for_acceptance(self.s, sub, self.cfg)
        else:
            sub.status = "rejected"
        await record(
            self.s,
            "engage.submission.appeal",
            actor=actor,
            target=("en_submission", str(sub.id)),
            upheld=upheld,
        )
        await tell(self.on_decided, self.s, sub, "appeal")
        return sub

    # -- moderator stats ---------------------------------------------------------------------------------

    async def moderator_stats(self, org_id: str, since: datetime | None = None) -> dict[str, Any]:
        """How the human review is going: what is waiting, and what each reviewer decided.

        The counts come from the audit log, joined to this organization's takes so another
        publisher's staff never show up. ``since`` limits them to decisions from that time on.
        ``upheld`` counts appeals decided in the reader's favour (the earlier rejection was
        overturned); ``median_seconds_to_decide`` is take-created to review-decided."""
        await scope(self.s, org_id)
        waiting = await self.s.execute(
            select(func.count(), func.min(Submission.created_at)).where(
                Submission.org_id == org_id,
                Submission.status == "pending",
                Submission.needs_review.is_(True),
            )
        )
        n_wait, oldest = waiting.one()
        n_appeals = await self.s.scalar(
            select(func.count()).where(Submission.org_id == org_id, Submission.status == "appealed")
        )
        q = (
            select(AuditLog.actor_sub, AuditLog.action, AuditLog.meta, Submission)
            .join(Submission, func.cast(Submission.id, Text) == AuditLog.target_id)
            .where(
                Submission.org_id == org_id,
                AuditLog.target_type == "en_submission",
                AuditLog.action.in_(("engage.submission.review", "engage.submission.appeal")),
            )
        )
        if since is not None:
            q = q.where(AuditLog.ts >= since)
        people: dict[str, dict[str, int]] = {}
        waits: list[float] = []
        for sub_id, action, meta, sub in (await self.s.execute(q)).tuples():
            row = people.setdefault(
                sub_id or "unknown",
                {"reviews": 0, "accepted": 0, "rejected": 0, "appeals": 0, "upheld": 0},
            )
            if action == "engage.submission.review":
                row["reviews"] += 1
                row["accepted" if meta.get("accepted") else "rejected"] += 1
                if sub.decided_at is not None:
                    waits.append((sub.decided_at - sub.created_at).total_seconds())
            else:
                row["appeals"] += 1
                row["upheld"] += 1 if meta.get("upheld") else 0
        waits.sort()
        median = (
            waits[len(waits) // 2]
            if len(waits) % 2
            else ((waits[len(waits) // 2 - 1] + waits[len(waits) // 2]) / 2 if waits else None)
        )
        appeals = sum(p["appeals"] for p in people.values())
        upheld = sum(p["upheld"] for p in people.values())
        return {
            "waiting": n_wait,
            "oldest_waiting_seconds": (
                max(0.0, (self.now() - oldest).total_seconds()) if oldest else None
            ),
            "open_appeals": n_appeals or 0,
            "decided_reviews": sum(p["reviews"] for p in people.values()),
            "median_seconds_to_decide": median,
            "appeals_decided": appeals,
            "overturn_rate": (upheld / appeals) if appeals else None,
            "moderators": [
                {"sub": k, **v} for k, v in sorted(people.items(), key=lambda kv: kv[0])
            ],
        }

    # -- reading ----------------------------------------------------------------------------------------

    async def public(
        self,
        org_id: str,
        item_id: str,
        side: str | None = None,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Accepted takes, newest first, with the author's display name. Nothing else about the author."""
        await scope(self.s, org_id)
        q = select(Submission).where(
            Submission.org_id == org_id,
            Submission.item_id == item_id,
            Submission.status == "accepted",
        )
        if side:
            q = q.where(Submission.side == side)
        total = (await self.s.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
        rows = (
            await self.s.execute(
                q.order_by(Submission.decided_at.desc(), Submission.id)
                .limit(max(1, min(limit, 100)))
                .offset(max(0, offset))
            )
        ).scalars()
        return {
            "total": total,
            "items": [
                {
                    "id": str(r.id),
                    "side": r.side,
                    "body": r.body,
                    "author": r.author_name or "Reader",
                    "points": r.points_awarded,
                    "at": r.decided_at,
                }
                for r in rows
            ],
        }

    async def mine(self, user_id: str) -> list[dict[str, Any]]:
        """The reader's own takes with every publisher."""
        await scope_all(self.s)
        rows = (
            await self.s.execute(
                select(Submission)
                .where(Submission.user_id == user_id)
                .order_by(Submission.created_at.desc())
            )
        ).scalars()
        return [
            {
                "id": str(r.id),
                "item_id": r.item_id,
                "side": r.side,
                "body": r.body,
                "status": r.status,
                "reasons": r.reasons,
                "needs_review": r.needs_review,
                "points": r.points_awarded,
                "appeal": str(r.appeal_complaint_id) if r.appeal_complaint_id else None,
            }
            for r in rows
        ]
