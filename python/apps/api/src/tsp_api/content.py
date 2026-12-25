"""Optional routes of the content libraries (`tsp.trends`, `tsp.graph`) in the sample API.

Off unless ``CONTENT_ROUTES=1``. The libraries come from the ``worker`` extra (the API image installs
it), so they are imported only when the routes are on, and their tables must exist: the worker's
migrations create them (docs/aws/02-compute.md). `tsp.sources` is not mounted: its routes are for a
platform operator and the sample API has no such sign-in; manage sources with the worker's CLI.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any, cast

from fastapi import Depends, FastAPI, Query
from tsp.accounts import Accounts, AccountsError
from tsp.accounts.api import to_http


def enabled() -> bool:
    return os.environ.get("CONTENT_ROUTES") == "1"


def mount_content_routes(
    app: FastAPI,
    *,
    prefix: str,
    accounts: Accounts,
    account: Callable[..., Any],
    org_member: Callable[[str], Callable[..., Any]],
    session: Callable[..., Any],
) -> None:
    """Trend candidates (``{prefix}/orgs/{org_id}/trends``: members list, pick and dismiss) and the
    read-only knowledge graph (``{prefix}/graph``, for the organization named by ``org_id``)."""
    from tsp.graph import build_router as graph_router
    from tsp.trends import TrendsService
    from tsp.trends import build_router as trends_router

    async def graph_org(
        org_id: str = Query(description="The organization whose graph to read"),
        u: Any = Depends(account),
        s: Any = Depends(session),
    ) -> str:
        try:
            await accounts.require_membership(s, org_id, u.sub)
        except AccountsError as e:
            raise to_http(e) from e
        return org_id

    # The routes only read and decide candidates: they never fetch or open a session of their own.
    svc = TrendsService(db=cast(Any, None), http=cast(Any, None), signals={})
    app.include_router(trends_router(svc, account, org_member, session), prefix=prefix)
    app.include_router(graph_router(graph_org, session), prefix=prefix)
