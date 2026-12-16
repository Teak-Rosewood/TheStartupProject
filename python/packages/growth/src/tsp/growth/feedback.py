"""In-app feedback: a bug, an idea or a kind word, sent from inside the product.

Each message is stored with the person who sent it, so support can answer, and goes to a shared
inbox through ``on_feedback`` when the app sets one (the sample API mails ``FEEDBACK_EMAIL``).
It is personal data: ``register_with_compliance`` exports it and deletes it with the account.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Feedback

KINDS = ("bug", "idea", "praise", "other")
MAX_MESSAGE = 2000
MAX_PATH = 300

OnFeedback = Callable[[AsyncSession, Feedback], Awaitable[None]]


class InvalidFeedback(ValueError):
    pass


def clean_path(path: str | None) -> str | None:
    """The page the message was sent from, as a path only. A query string or fragment can hold a
    token or a search, so both are dropped."""
    if not path:
        return None
    p = urlsplit(path.strip()).path
    if not p.startswith("/"):
        return None
    return p[:MAX_PATH]


async def submit(
    session: AsyncSession,
    *,
    user_sub: str,
    kind: str,
    message: str,
    path: str | None = None,
    on_feedback: OnFeedback | None = None,
) -> Feedback:
    text = message.strip()
    if kind not in KINDS:
        raise InvalidFeedback(f"kind must be one of {', '.join(KINDS)}")
    if not text:
        raise InvalidFeedback("the message is empty")
    if len(text) > MAX_MESSAGE:
        raise InvalidFeedback(f"the message is longer than {MAX_MESSAGE} characters")
    row = Feedback(user_sub=user_sub, kind=kind, message=text, path=clean_path(path))
    session.add(row)
    await session.flush()
    if on_feedback is not None:
        await on_feedback(session, row)
    return row


async def recent(
    session: AsyncSession, *, kind: str | None = None, limit: int = 50
) -> list[Feedback]:
    q = select(Feedback).order_by(Feedback.created_at.desc(), Feedback.id.desc()).limit(limit)
    if kind is not None:
        q = q.where(Feedback.kind == kind)
    return list((await session.execute(q)).scalars())


def register_with_compliance(compliance: Any) -> None:
    """A person's feedback is theirs: it is in their export and deleted with their account."""

    async def export(session: AsyncSession, sub: str) -> dict[str, Any]:
        rows = (
            await session.execute(
                select(Feedback).where(Feedback.user_sub == sub).order_by(Feedback.created_at)
            )
        ).scalars()
        return {
            "feedback": [
                {"kind": f.kind, "message": f.message, "path": f.path, "at": f.created_at}
                for f in rows
            ]
        }

    async def erase(session: AsyncSession, sub: str) -> None:
        await session.execute(delete(Feedback).where(Feedback.user_sub == sub))

    compliance.register_exporter("feedback", export)
    compliance.register_eraser("feedback", erase)
