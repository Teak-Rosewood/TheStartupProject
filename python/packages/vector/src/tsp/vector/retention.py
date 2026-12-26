"""Delete documents in bulk by filter, and expire old ones per collection. Both are dry runs
unless told otherwise, refuse an empty filter, cap how many documents one call may remove, and
write one audit row that lists what went."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor, record
from tsp.db import rescope_org

from .models import Document
from .service import BadRequest, VectorService

DEFAULT_MAX_DOCUMENTS = 1000
LISTED_IN_AUDIT = 50


@dataclass(frozen=True)
class Deletion:
    collection: str
    matched: int
    deleted: int  # 0 on a dry run
    document_ids: list[str] = field(default_factory=list)  # up to LISTED_IN_AUDIT
    dry_run: bool = True


async def delete_matching(
    svc: VectorService,
    session: AsyncSession,
    org_id: str,
    collection: str,
    *,
    meta: dict[str, Any] | None = None,
    older_than: datetime | None = None,
    status: str | None = None,
    actor: Actor,
    reason: str,
    dry_run: bool = True,
    max_documents: int = DEFAULT_MAX_DOCUMENTS,
    request: Any = None,
) -> Deletion:
    """Delete the collection's documents whose metadata contains ``meta``, created before
    ``older_than`` and in ``status``; all given conditions must hold. At least one is required.
    More than ``max_documents`` matches raises ``BadRequest`` without deleting anything."""
    if not meta and older_than is None and not status:
        raise BadRequest("give at least one condition: meta, older_than or status")
    if not reason.strip():
        raise BadRequest("give a reason; it goes in the audit log")
    col = await svc.collection(session, org_id, collection)
    await rescope_org(session, org_id)
    q = select(Document).where(Document.org_id == org_id, Document.collection_id == col.id)
    if meta:
        q = q.where(Document.meta.contains(meta))
    if older_than is not None:
        q = q.where(Document.created_at < older_than)
    if status:
        q = q.where(Document.status == status)
    docs = list((await session.execute(q.order_by(Document.created_at, Document.id))).scalars())
    if len(docs) > max_documents:
        raise BadRequest(
            f"{len(docs)} documents match, more than max_documents={max_documents}; narrow the "
            "filter or raise the cap"
        )
    ids = [d.id for d in docs]
    if dry_run:
        return Deletion(collection, len(docs), 0, ids[:LISTED_IN_AUDIT], True)
    for d in docs:
        d.status = "deleting"
        await svc.store.delete_document(org_id, d.id)
        await session.delete(d)
    await record(
        session,
        "vector.documents_deleted",
        actor=actor,
        target=("vector_collection", col.id),
        request=request,
        count=len(docs),
        document_ids=ids[:LISTED_IN_AUDIT],
        filter={
            "meta": meta,
            "older_than": older_than.isoformat() if older_than else None,
            "status": status,
        },
        reason=reason,
    )
    return Deletion(collection, len(docs), len(docs), ids[:LISTED_IN_AUDIT], False)


async def apply_retention(
    svc: VectorService,
    session: AsyncSession,
    org_id: str,
    collection: str,
    *,
    days: int | None = None,
    actor: Actor,
    dry_run: bool = True,
    max_documents: int = DEFAULT_MAX_DOCUMENTS,
    now: datetime | None = None,
) -> Deletion | None:
    """Delete documents older than the collection's retention. ``days`` overrides
    ``VectorConfig.retention_days[collection]``; with neither, nothing happens and ``None`` returns."""
    keep = days if days is not None else svc.config.retention_days.get(collection)
    if keep is None:
        return None
    if keep < 1:
        raise BadRequest("retention must be at least one day")
    cutoff = (now or datetime.now(UTC)) - timedelta(days=keep)
    return await delete_matching(
        svc,
        session,
        org_id,
        collection,
        older_than=cutoff,
        actor=actor,
        reason=f"retention of {keep} days",
        dry_run=dry_run,
        max_documents=max_documents,
    )
