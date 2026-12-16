"""FastAPI routes and dependencies. Dependencies for user and session are passed in, so this module
does not import tsp.server."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .service import Compliance, ConsentError

COOKIE_CATEGORIES = [
    {"id": "necessary", "required": True},
    {"id": "preferences", "required": False},
    {"id": "analytics", "required": False},
    {"id": "marketing", "required": False},
]


class AcceptBody(BaseModel):
    documents: dict[str, str]  # document id -> version the user saw


class LegalDocumentOut(BaseModel):
    id: str
    title: str
    version: str
    url: str
    requires_consent: bool


class LegalDocumentsOut(BaseModel):
    documents: list[LegalDocumentOut]


class LegalDocumentRef(BaseModel):
    title: str
    version: str
    url: str


class CookieCategory(BaseModel):
    id: str
    required: bool


class LegalConfigOut(BaseModel):
    consent_required: list[str] = Field(description="Ids of the documents a user must accept")
    documents: dict[str, LegalDocumentRef]
    cookie_categories: list[CookieCategory]


class StaleDocument(BaseModel):
    id: str
    version: str
    url: str


class ConsentStatusOut(BaseModel):
    up_to_date: bool
    required: list[StaleDocument] = Field(description="Documents to accept again, at this version")


class ConsentsAcceptedOut(BaseModel):
    accepted: dict[str, str]


class DataExportOut(BaseModel):
    id: str
    status: str = Field(description="pending, completed, failed or cancelled")
    url: str | None = Field(description="A download link once the export is ready, for an hour")


class AccountDeletionOut(BaseModel):
    id: str
    status: str
    scheduled_for: datetime | None


class AccountDeletionStatusOut(BaseModel):
    pending: bool
    scheduled_for: datetime | None


class DeletionCancelledOut(BaseModel):
    cancelled: bool


def _need_manifest(c: Compliance) -> None:
    if c.manifest is None:
        raise HTTPException(
            503,
            detail={
                "type": "legal_not_configured",
                "message": "legal documents are not configured",
            },
        )


def make_guards(
    c: Compliance, user: Callable[..., Any], session: Callable[..., Any]
) -> tuple[Callable[..., Callable[..., Any]], Callable[..., Any]]:
    """Return ``(require_consent, require_active_account)`` dependency factories bound to ``c``."""

    def require_consent(*doc_ids: str) -> Callable[..., Any]:
        async def dep(u: Any = Depends(user), s: AsyncSession = Depends(session)) -> Any:
            _need_manifest(c)
            stale = await c.stale_documents(s, u.sub, doc_ids or None)
            if stale:
                raise HTTPException(
                    403,
                    detail={
                        "type": "consent_required",
                        "message": "please accept the updated legal documents",
                        "documents": [
                            {"id": d.id, "title": d.title, "version": d.version, "url": d.url}
                            for d in stale
                        ],
                    },
                )
            return u

        return dep

    async def require_active_account(
        u: Any = Depends(user), s: AsyncSession = Depends(session)
    ) -> Any:
        pending = await c.pending_deletion(s, u.sub)
        if pending:
            raise HTTPException(
                403,
                detail={
                    "type": "account_pending_deletion",
                    "message": "this account is scheduled for deletion; cancel the request to continue",
                    "scheduled_for": pending.scheduled_for.isoformat()
                    if pending.scheduled_for
                    else None,
                },
            )
        return u

    return require_consent, require_active_account


def build_router(c: Compliance, user: Callable[..., Any], session: Callable[..., Any]) -> APIRouter:
    r = APIRouter()

    @r.get("/legal/documents", response_model=LegalDocumentsOut)
    async def documents() -> LegalDocumentsOut:
        _need_manifest(c)
        assert c.manifest is not None
        return LegalDocumentsOut(
            documents=[
                LegalDocumentOut.model_validate(d.model_dump(exclude={"sha256"}))
                for d in c.manifest.documents.values()
            ]
        )

    @r.get("/legal/config", response_model=LegalConfigOut)
    async def config() -> LegalConfigOut:
        _need_manifest(c)
        assert c.manifest is not None
        return LegalConfigOut(
            consent_required=[d.id for d in c.manifest.required()],
            documents={
                d.id: LegalDocumentRef(title=d.title, version=d.version, url=d.url)
                for d in c.manifest.documents.values()
            },
            cookie_categories=[CookieCategory.model_validate(x) for x in COOKIE_CATEGORIES],
        )

    @r.get("/me/consents", response_model=ConsentStatusOut)
    async def my_consents(
        u: Any = Depends(user), s: AsyncSession = Depends(session)
    ) -> ConsentStatusOut:
        _need_manifest(c)
        stale = await c.stale_documents(s, u.sub)
        return ConsentStatusOut(
            up_to_date=not stale,
            required=[StaleDocument(id=d.id, version=d.version, url=d.url) for d in stale],
        )

    @r.post("/me/consents", status_code=201, response_model=ConsentsAcceptedOut)
    async def accept(
        body: AcceptBody,
        request: Request,
        u: Any = Depends(user),
        s: AsyncSession = Depends(session),
    ) -> ConsentsAcceptedOut:
        _need_manifest(c)
        try:
            await c.accept(s, u.sub, body.documents, request=request)
        except ConsentError as e:
            raise HTTPException(
                409, detail={"type": "consent_version_mismatch", "message": str(e)}
            ) from e
        return ConsentsAcceptedOut(accepted=body.documents)

    @r.post("/me/export", status_code=201, response_model=DataExportOut)
    async def export(
        request: Request, u: Any = Depends(user), s: AsyncSession = Depends(session)
    ) -> DataExportOut:
        result = await c.request_export(s, u.sub, request=request)
        return DataExportOut(id=result.request.id, status=result.request.status, url=result.url)

    @r.get("/me/export/{request_id}", response_model=DataExportOut)
    async def export_status(
        request_id: str, u: Any = Depends(user), s: AsyncSession = Depends(session)
    ) -> DataExportOut:
        req = await c.get_request(s, u.sub, request_id)
        if req is None or req.kind != "export":
            raise HTTPException(404, "not found")
        return DataExportOut(id=req.id, status=req.status, url=await c.export_url(req))

    @r.post("/me/delete", status_code=202, response_model=AccountDeletionOut)
    async def delete(
        request: Request, u: Any = Depends(user), s: AsyncSession = Depends(session)
    ) -> AccountDeletionOut:
        req = await c.request_delete(s, u.sub, request=request)
        return AccountDeletionOut(id=req.id, status=req.status, scheduled_for=req.scheduled_for)

    @r.get("/me/delete", response_model=AccountDeletionStatusOut)
    async def delete_status(
        u: Any = Depends(user), s: AsyncSession = Depends(session)
    ) -> AccountDeletionStatusOut:
        req = await c.pending_deletion(s, u.sub)
        return AccountDeletionStatusOut(
            pending=req is not None, scheduled_for=req.scheduled_for if req else None
        )

    @r.post("/me/delete/cancel", response_model=DeletionCancelledOut)
    async def delete_cancel(
        request: Request, u: Any = Depends(user), s: AsyncSession = Depends(session)
    ) -> DeletionCancelledOut:
        return DeletionCancelledOut(cancelled=await c.cancel_delete(s, u.sub, request=request))

    return r
