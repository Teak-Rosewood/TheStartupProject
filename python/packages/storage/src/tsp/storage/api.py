from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .service import QuotaExceeded, ScanUnavailable, UploadRejected, Uploads


class UploadIn(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=3, max_length=100)
    size: int = Field(gt=0)


class PresignedPost(BaseModel):
    url: str = Field(description="Post the file here as multipart form data")
    fields: dict[str, str] = Field(description="Form fields to send before the file, unchanged")


class UploadTicket(BaseModel):
    file_id: str
    upload: PresignedPost


class UploadDone(BaseModel):
    file_id: str
    status: str
    size: int


class FileOut(BaseModel):
    id: str
    filename: str
    content_type: str
    size: int
    created_at: datetime


class FileList(BaseModel):
    files: list[FileOut] = Field(description="Ready files, newest first")
    used_bytes: int = Field(description="Bytes counted against the quota, pending uploads included")
    quota_bytes: int
    max_bytes: int = Field(description="The largest file accepted")
    allowed_types: list[str]


class TypeUse(BaseModel):
    content_type: str
    files: int
    bytes: int


class CountBytes(BaseModel):
    files: int
    bytes: int


class LargestFile(BaseModel):
    id: str
    filename: str
    size: int


class QuotaReport(BaseModel):
    used_bytes: int
    quota_bytes: int
    percent_used: float
    free_bytes: int
    pending: CountBytes
    ready: CountBytes
    by_type: list[TypeUse]
    largest: list[LargestFile] = Field(
        description="The biggest ready files, so an owner can free space"
    )


class DownloadLink(BaseModel):
    url: str = Field(description="A short-lived signed link to the file")


def build_router(
    uploads: Uploads,
    account: Callable[..., Any],
    org_member: Callable[[str], Callable[..., Any]],
    session: Callable[..., Any],
) -> APIRouter:
    """Routes under ``/orgs/{org_id}/files``. Any member may upload and list; deleting needs an admin."""
    r = APIRouter()
    member, admin = org_member("member"), org_member("admin")

    @r.post("/orgs/{org_id}/files", status_code=201)
    async def request_upload(
        org_id: str,
        body: UploadIn,
        request: Request,
        u: Any = Depends(account),
        _m: Any = Depends(member),
        s: AsyncSession = Depends(session),
    ) -> UploadTicket:
        try:
            ticket = await uploads.request_upload(
                s, org_id, u.sub, body.filename, body.content_type, body.size, request=request
            )
        except QuotaExceeded as e:
            raise HTTPException(
                402, detail={"type": "storage_quota_exceeded", "message": str(e)}
            ) from e
        except UploadRejected as e:
            raise HTTPException(422, detail={"type": "upload_rejected", "message": str(e)}) from e
        post = ticket["upload"]
        return UploadTicket(
            file_id=ticket["file_id"],
            upload=PresignedPost(
                url=post["url"], fields={k: str(v) for k, v in post["fields"].items()}
            ),
        )

    @r.get("/orgs/{org_id}/files")
    async def list_files(
        org_id: str,
        limit: int = Query(200, ge=1, le=500),
        _m: Any = Depends(member),
        s: AsyncSession = Depends(session),
    ) -> FileList:
        files = await uploads.list_files(s, org_id, limit=limit)
        p = uploads.policy
        return FileList(
            files=[
                FileOut(
                    id=f.id,
                    filename=f.filename,
                    content_type=f.content_type,
                    size=f.size,
                    created_at=f.created_at,
                )
                for f in files
            ],
            used_bytes=await uploads.used_bytes(s, org_id),
            quota_bytes=p.org_quota_bytes,
            max_bytes=p.max_bytes,
            allowed_types=sorted(p.allowed_types),
        )

    @r.post("/orgs/{org_id}/files/{file_id}/complete")
    async def complete(
        org_id: str, file_id: str, _m: Any = Depends(member), s: AsyncSession = Depends(session)
    ) -> UploadDone:
        try:
            f = await uploads.complete(s, org_id, file_id)
        except LookupError as e:
            raise HTTPException(404, "not found") from e
        except UploadRejected as e:
            # Keep the rejection (and its freed quota): raising would roll the session back and
            # leave the file pending although its object is gone.
            await s.commit()
            raise HTTPException(422, detail={"type": "upload_rejected", "message": str(e)}) from e
        except ScanUnavailable as e:
            raise HTTPException(
                503,
                detail={
                    "type": "scan_unavailable",
                    "message": "the file could not be checked yet; try again shortly",
                },
            ) from e
        return UploadDone(file_id=f.id, status=f.status, size=f.size)

    @r.get("/orgs/{org_id}/storage/quota")
    async def quota(
        org_id: str, _m: Any = Depends(member), s: AsyncSession = Depends(session)
    ) -> QuotaReport:
        return QuotaReport(**await uploads.quota_report(s, org_id))

    @r.get("/orgs/{org_id}/files/{file_id}/download")
    async def download(
        org_id: str,
        file_id: str,
        ttl: int | None = Query(
            None, ge=1, description="Seconds the link should last, at most the default"
        ),
        _m: Any = Depends(member),
        s: AsyncSession = Depends(session),
    ) -> DownloadLink:
        try:
            return DownloadLink(url=await uploads.download_url(s, org_id, file_id, ttl=ttl))
        except LookupError as e:
            raise HTTPException(404, "not found") from e

    @r.delete("/orgs/{org_id}/files/{file_id}", status_code=204)
    async def delete(
        org_id: str,
        file_id: str,
        request: Request,
        u: Any = Depends(account),
        _m: Any = Depends(admin),
        s: AsyncSession = Depends(session),
    ) -> None:
        try:
            await uploads.delete(s, org_id, file_id, u.sub, request=request)
        except LookupError as e:
            raise HTTPException(404, "not found") from e

    return r
