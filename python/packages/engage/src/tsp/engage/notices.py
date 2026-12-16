"""Telling a reader what moderation decided about their take.

``Submissions`` and the moderation workflow call an ``on_decided(session, submission, how)`` hook
each time a take is accepted or rejected: ``how`` is ``"moderation"`` (the workflow), ``"review"``
(a staff decision on a flagged take) or ``"appeal"``. A take a moderator flagged stays pending and
calls nothing until a person decides. The hook runs in a savepoint after the decision is written,
so a failing notice never undoes or blocks the decision.

``inapp_notices(notify)`` is a ready hook that writes an in-app notification through a function with
``tsp.notify.notify_user``'s signature. ``email_notices`` queues an email and ``push_notices`` sends a
push notification with the same words, and ``all_notices`` runs several hooks, each in its own
savepoint. ``take_notice`` builds the text, for a channel of your own.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from .models import Submission

log = logging.getLogger("tsp.engage")

How = Literal["moderation", "review", "appeal"]
Decided = Callable[[AsyncSession, Submission, How], Awaitable[None]]
Notify = Callable[[AsyncSession, str, str, str, str, str | None], Awaitable[object]]
ItemText = Callable[[str, str], Awaitable[str | None]]  # (org_id, item_id) -> title or url
# Notifier.queue's shape: (session, to, template, context) -> email id
QueueEmail = Callable[[AsyncSession, str, str, dict[str, Any]], Awaitable[object]]
EmailOf = Callable[[AsyncSession, str], Awaitable[str | None]]  # user id -> address
# (session, user id, title, body, data) -> anything; data has "kind" and, when known, "url"
SendPush = Callable[[AsyncSession, str, str, str, dict[str, str]], Awaitable[object]]
Deliver = Callable[[AsyncSession, Submission, "TakeNotice", str | None], Awaitable[None]]

KIND = "engage.take"
EMAIL_TEMPLATE = "engage_take"


@dataclass(frozen=True)
class TakeNotice:
    title: str
    body: str


def take_notice(
    sub: Submission, how: How, item: str | None = None, *, appealable: bool = True
) -> TakeNotice | None:
    """The words for a reader about a decision on their take, or None when there is nothing to
    say (the take is still pending). Reasons are the moderators' or reviewer's, written for the
    author; they are repeated as they are."""
    on = f"on “{item}”" if item else "on the story"
    if sub.status == "accepted":
        points = f" You earned {sub.points_awarded} points." if sub.points_awarded else ""
        if how == "appeal":
            return TakeNotice("Your appeal was upheld", f"Your take {on} is now public.{points}")
        return TakeNotice("Your take is published", f"Your take {on} is now public.{points}")
    if sub.status == "rejected":
        reasons = "; ".join(str(r) for r in sub.reasons if str(r).strip())
        end = "" if reasons.endswith((".", "!", "?")) else "."
        why = f" The reason given: {reasons}{end}" if reasons else ""
        if how == "appeal":
            return TakeNotice(
                "Your appeal was not upheld", f"Your take {on} stays unpublished.{why}"
            )
        nxt = " You can edit it and send it again"
        nxt += (
            ", or appeal the decision." if appealable and sub.appeal_complaint_id is None else "."
        )
        return TakeNotice(
            "Your take wasn't published", f"Your take {on} wasn't published.{why}{nxt}"
        )
    return None


def inapp_notices(
    notify: Notify,
    *,
    item_title: ItemText | None = None,
    item_url: ItemText | None = None,
    appealable: bool = True,
) -> Decided:
    """A hook that sends each decision as an in-app notification (kind ``engage.take``).

    ``notify`` has the signature of ``tsp.notify.notify_user``. ``item_title`` and ``item_url``
    name and link the story; ``appealable=False`` leaves out the mention of appeals when the
    product has no appeals desk."""

    async def deliver(s: AsyncSession, sub: Submission, n: TakeNotice, url: str | None) -> None:
        await notify(s, sub.user_id, KIND, n.title, n.body, url)

    return _hook(deliver, item_title, item_url, appealable)


def email_notices(
    queue: QueueEmail,
    email_of: EmailOf,
    *,
    item_title: ItemText | None = None,
    item_url: ItemText | None = None,
    appealable: bool = True,
    template: str = EMAIL_TEMPLATE,
) -> Decided:
    """A hook that emails each decision to the take's author. ``queue`` has the shape of
    ``tsp.notify.Notifier.queue`` (the email is transactional) and ``email_of`` finds the author's
    address; an author without one gets no email. The ``engage_take`` template ships in
    ``templates_dir()``: add that folder to the notifier's ``Templates``. Its context is ``title``,
    ``body`` and ``url`` (None when ``item_url`` is not given)."""

    async def deliver(s: AsyncSession, sub: Submission, n: TakeNotice, url: str | None) -> None:
        to = await email_of(s, sub.user_id)
        if to:
            await queue(s, to, template, {"title": n.title, "body": n.body, "url": url})

    return _hook(deliver, item_title, item_url, appealable)


def push_notices(
    send: SendPush,
    *,
    item_title: ItemText | None = None,
    item_url: ItemText | None = None,
    appealable: bool = True,
) -> Decided:
    """A hook that sends each decision as a push notification. ``send`` takes the session, the
    author's id, the title, the body and a data dict (``kind`` ``engage.take`` and the story's
    ``url`` when known); ``tsp.notify.push_to_user(push)`` is one."""

    async def deliver(s: AsyncSession, sub: Submission, n: TakeNotice, url: str | None) -> None:
        data = {"kind": KIND, **({"url": url} if url else {})}
        await send(s, sub.user_id, n.title, n.body, data)

    return _hook(deliver, item_title, item_url, appealable)


def all_notices(*hooks: Decided) -> Decided:
    """Run each hook in turn, each in its own savepoint, so one failing channel is logged and the
    others still run."""

    async def hook(s: AsyncSession, sub: Submission, how: How) -> None:
        for h in hooks:
            await tell(h, s, sub, how)

    return hook


def _hook(
    deliver: Deliver, item_title: ItemText | None, item_url: ItemText | None, appealable: bool
) -> Decided:
    async def hook(s: AsyncSession, sub: Submission, how: How) -> None:
        title = await item_title(sub.org_id, sub.item_id) if item_title else None
        notice = take_notice(sub, how, title, appealable=appealable)
        if notice is None:
            return
        url = await item_url(sub.org_id, sub.item_id) if item_url else None
        await deliver(s, sub, notice, url)

    return hook


async def tell(hook: Decided | None, s: AsyncSession, sub: Submission, how: How) -> None:
    """Run ``hook`` in a savepoint: a failure is logged and rolled back, the decision stays."""
    if hook is None:
        return
    try:
        async with s.begin_nested():
            await hook(s, sub, how)
    except Exception:
        log.exception("engage: the decision notice for take %s failed", sub.id)
