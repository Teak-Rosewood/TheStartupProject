"""Read-only sqladmin views. Needs the ``admin`` extra. Add them to your admin app with
``admin.add_view(SourceView)`` and so on; source rows are changed with ``tsp-sources import``."""

from __future__ import annotations

from typing import Any

from sqladmin import ModelView

from .models import Check, Run, Source


class _ReadOnly(ModelView):
    can_create = can_edit = can_delete = can_export = False
    page_size = 50


class SourceView(_ReadOnly, model=Source):
    name, name_plural, identity, icon = "Source", "Sources", "source", "fa-solid fa-database"
    column_list = [
        Source.key,
        Source.name,
        Source.tier,
        Source.enabled,
        Source.robots_ok,
        Source.schedule,
    ]
    column_searchable_list = [Source.key, Source.name]


class RunView(_ReadOnly, model=Run):
    name, name_plural, identity, icon = (
        "Source run",
        "Source runs",
        "source-run",
        "fa-solid fa-clock",
    )
    column_list = [
        Run.id,
        Run.source_id,
        Run.stream,
        Run.strategy_used,
        Run.status,
        Run.started_at,
        Run.items_new,
        Run.errors,
        Run.cost,
    ]
    column_default_sort = [(Run.started_at, True)]


class CheckView(_ReadOnly, model=Check):
    name, name_plural, identity, icon = (
        "Source check",
        "Source checks",
        "source-check",
        "fa-solid fa-heart-pulse",
    )
    column_list = [
        Check.id,
        Check.source_id,
        Check.checked_at,
        Check.reachable,
        Check.robots_ok,
        Check.notes,
    ]
    column_default_sort = [(Check.checked_at, True)]


SOURCE_VIEWS = [SourceView, RunView, CheckView]

# sqladmin derives ``identity`` from the model class name when the class is created and ignores one
# set in the class body, so set it afterwards. The identity is also what the staff roles grant on.
for _view, _identity in zip(SOURCE_VIEWS, ("source", "source-run", "source-check"), strict=True):
    _view.identity = _identity


def make_health_page(db: Any) -> Any:
    """A staff console page, "Source health", with one row per source (see ``tsp.sources.health``).
    ``db`` is the app's ``Database``. Add it with ``admin.add_view(make_health_page(db))``. It is
    read-only and uses the identity ``source-health`` for staff roles to grant on."""
    from sqladmin import BaseView, expose
    from starlette.requests import Request
    from starlette.responses import HTMLResponse

    from .health import render_html, source_health

    class SourceHealthPage(BaseView):
        name, icon = "Source health", "fa-solid fa-heart-pulse"

        @expose("/source-health", identity="source-health")
        async def page(self, request: Request) -> HTMLResponse:
            async with db.session() as s:
                rows = await source_health(s)
            return HTMLResponse(
                "<html><body class='p-3'><h2>Source health</h2>"
                + render_html(rows)
                + "</body></html>"
            )

    return SourceHealthPage
