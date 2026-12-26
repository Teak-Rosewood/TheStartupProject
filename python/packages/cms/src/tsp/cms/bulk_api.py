"""``/cms/bulk``: import and export stories as Markdown with front matter, or JSON."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor

from . import bulk
from .api import Principal
from .service import CmsError, CmsService


class ImportFile(BaseModel):
    path: str = Field(
        default="", max_length=300, description="a name for messages, e.g. the file name"
    )
    content: str = Field(max_length=2_000_000)


class ImportBody(BaseModel):
    format: Literal["markdown", "json"]
    files: list[ImportFile] = Field(
        min_length=1,
        max_length=bulk.MAX_ITEMS,
        description="one Markdown file per story, or JSON files each holding items",
    )


class ImportRow(BaseModel):
    slug: str
    action: Literal["create", "update", "unchanged", "error"]
    message: str


class ImportOut(BaseModel):
    dry_run: bool
    ok: bool
    created: int
    updated: int
    unchanged: int
    errors: int
    rows: list[ImportRow]


class ExportFile(BaseModel):
    path: str
    content: str


class ExportOut(BaseModel):
    format: Literal["markdown", "json"]
    count: int
    files: list[ExportFile]


def build_bulk_router(
    principal: Callable[..., Any],
    session: Callable[..., Any],
    service_factory: Callable[[AsyncSession], CmsService] = CmsService,
) -> APIRouter:
    """``POST /cms/bulk/import`` (editor role; ``dry_run`` is on unless you turn it off) and
    ``GET /cms/bulk/export`` (editor or reviewer)."""
    r = APIRouter(prefix="/cms/bulk")

    @r.post("/import")
    async def import_(
        body: ImportBody,
        dry_run: Annotated[
            bool, Query(description="check and report without writing anything")
        ] = True,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> ImportOut:
        if "editor" not in p.roles:
            raise HTTPException(403, "needs the editor role")
        docs: list[bulk.Doc] = []
        pre: list[ImportRow] = []
        for f in body.files:
            try:
                docs += (
                    [bulk.parse_markdown(f.content)]
                    if body.format == "markdown"
                    else bulk.parse_json(f.content)
                )
            except ValueError as e:
                pre.append(ImportRow(slug=f.path or "?", action="error", message=str(e)))
        try:
            rep = await bulk.Bulk(service_factory(s)).import_docs(
                p.org_id, docs, Actor(p.sub, "editor"), dry_run=dry_run or bool(pre)
            )
        except CmsError as e:
            raise HTTPException(422, str(e)) from e
        rows = pre + [ImportRow(slug=x.slug, action=x.action, message=x.message) for x in rep.rows]
        return ImportOut(
            dry_run=dry_run or bool(pre),
            ok=not pre and rep.ok,
            created=rep.count("create"),
            updated=rep.count("update"),
            unchanged=rep.count("unchanged"),
            errors=len(pre) + rep.count("error"),
            rows=rows,
        )

    @r.get("/export")
    async def export(
        format: Literal["markdown", "json"] = "markdown",
        state: Annotated[list[str] | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=bulk.MAX_ITEMS)] = 500,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> ExportOut:
        """The organization's stories in the given states. Markdown gives one file per story
        (``<slug>.<lang>.md``); JSON gives a single ``stories.json``."""
        if not p.roles & {"editor", "reviewer"}:
            raise HTTPException(403, "needs the editor or reviewer role")
        docs = await bulk.Bulk(service_factory(s)).export_docs(
            p.org_id, states=state or ["published"], limit=limit
        )
        if format == "json":
            import json

            text = json.dumps(
                {"items": [bulk.to_json_item(d) for d in docs]}, ensure_ascii=False, indent=2
            )
            files = [ExportFile(path="stories.json", content=text)]
        else:
            files = [
                ExportFile(path=f"{d.slug}.{d.lang}.md", content=bulk.to_markdown(d)) for d in docs
            ]
        return ExportOut(format=format, count=len(docs), files=files)

    return r
