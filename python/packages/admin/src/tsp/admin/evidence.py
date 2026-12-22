"""Audit evidence: what has been collected each month, "collect now" and the zip for an auditor.

Superadmins only: the export names every member and API key by id."""

from __future__ import annotations

import hmac
from datetime import UTC, datetime
from typing import Any

from sqladmin import BaseView, expose
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker
from starlette.requests import Request
from starlette.responses import Response
from tsp.audit import Actor, record
from tsp.compliance import Compliance, Period, export_zip
from tsp.compliance.evidence import control_status, periods, rows_for


def make_evidence_view(engine: AsyncEngine, compliance: Compliance) -> type[BaseView]:
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    class EvidenceView(BaseView):
        name = "Audit evidence"
        identity = "evidence"
        icon = "fa-solid fa-clipboard-check"

        @expose("/evidence", methods=["GET", "POST"], identity="evidence")
        async def page(self, request: Request) -> Response:
            staff = request.session.get("staff") or {}
            if staff.get("role") != "superadmin":
                return Response("forbidden", status_code=403)
            message, ok = "", True
            if request.method == "POST":
                form = await request.form()
                if not hmac.compare_digest(str(form.get("csrf", "")), str(staff.get("csrf", "x"))):
                    message, ok = "invalid form token; reload the page", False
                else:
                    message, ok = await self._collect(request, staff)
            try:
                period = Period.parse(
                    request.query_params.get("period") or Period.of(datetime.now(UTC)).name
                )
            except ValueError as e:
                return Response(str(e), status_code=400)
            async with sessions() as s:
                rows = await rows_for(s, period)
                months = await periods(s)
            return await self.templates.TemplateResponse(
                request,
                "evidence.html",
                {
                    "staff": staff,
                    "message": message,
                    "ok": ok,
                    "period": period.name,
                    "rows": rows,
                    "months": months,
                    "controls": control_status({r.collector for r in rows}),
                },
            )

        async def _collect(self, request: Request, staff: dict[str, Any]) -> tuple[str, bool]:
            async with sessions() as s:
                result = await compliance.collect_evidence(s, everything=True)
                await record(
                    s,
                    "admin.collected_evidence",
                    actor=Actor(staff.get("sub"), staff["role"]),
                    request=request,
                    saved=len(result.saved),
                    failed=sorted(result.failed),
                )
                await s.commit()
            if result.failed:
                names = ", ".join(f"{n} ({e})" for n, e in sorted(result.failed.items()))
                return f"collected {len(result.saved)}; failed: {names}", False
            return f"collected {len(result.saved)} records", True

        @expose("/evidence/export.zip", methods=["GET"], identity="evidence-export")
        async def export(self, request: Request) -> Response:
            staff = request.session.get("staff") or {}
            if staff.get("role") != "superadmin":
                return Response("forbidden", status_code=403)
            try:
                period = Period.parse(request.query_params.get("period", ""))
            except ValueError as e:
                return Response(str(e), status_code=400)
            async with sessions() as s:
                body = await export_zip(s, period)
                await record(
                    s,
                    "admin.exported_evidence",
                    actor=Actor(staff.get("sub"), staff["role"]),
                    request=request,
                    period=period.name,
                )
                await s.commit()
            return Response(
                body,
                media_type="application/zip",
                headers={
                    "Content-Disposition": f'attachment; filename="evidence-{period.name}.zip"',
                    "Cache-Control": "no-store",
                },
            )

    return EvidenceView
