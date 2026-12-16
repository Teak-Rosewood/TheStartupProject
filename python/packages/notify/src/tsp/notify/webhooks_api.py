"""Routes for an organization's admins to manage its webhook endpoints and see deliveries."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor

from .models import WebhookDelivery, WebhookEndpoint
from .webhooks import NoSuchDelivery, NoSuchEndpoint, WebhookError, Webhooks


class EndpointIn(BaseModel):
    url: str = Field(max_length=2000, description="https URL that receives the events")
    events: list[str] = Field(min_length=1, max_length=50, description="Event names, or ['*']")
    description: str = Field("", max_length=200)


class EndpointOut(BaseModel):
    id: str
    url: str
    events: list[str]
    description: str
    created_at: datetime
    secret_hint: str = Field(description="The last four characters of the signing secret")
    disabled_at: datetime | None = Field(None, description="When it was turned off; null: on")
    disabled_reason: str | None = None


class EndpointCreated(EndpointOut):
    secret: str = Field(description="Signing secret; shown only now")


class SecretOut(BaseModel):
    secret: str = Field(description="New signing secret; the old one also signs for 24 hours")


class DeliveryQueued(BaseModel):
    delivery_id: str


class DeliveryOut(BaseModel):
    id: str
    event_id: str = Field(description="The event's id, sent as Webhook-Id; a resend keeps it")
    endpoint_id: str
    event: str
    status: str = Field(description="pending, delivered or failed")
    attempts: int
    last_status: int | None
    last_error: str | None
    created_at: datetime
    next_attempt_at: datetime | None
    delivered_at: datetime | None


class EventsOut(BaseModel):
    events: list[str] | None = Field(description="Events endpoints may subscribe to; null: any")


def _out(ep: WebhookEndpoint) -> dict[str, Any]:
    return {
        "id": ep.id,
        "url": ep.url,
        "events": list(ep.events),
        "description": ep.description,
        "created_at": ep.created_at,
        "secret_hint": ep.secret[-4:],
        "disabled_at": ep.disabled_at,
        "disabled_reason": ep.disabled_reason,
    }


def _delivery(d: WebhookDelivery) -> DeliveryOut:
    return DeliveryOut(
        id=d.id,
        event_id=str(d.payload.get("id") or d.id),
        endpoint_id=d.endpoint_id,
        event=d.event,
        status=d.status,
        attempts=d.attempts,
        last_status=d.last_status,
        last_error=d.last_error,
        created_at=d.created_at,
        next_attempt_at=d.next_attempt_at,
        delivered_at=d.delivered_at,
    )


def _bad(e: Exception) -> HTTPException:
    if isinstance(e, NoSuchEndpoint):
        return HTTPException(404, detail={"type": "not_found", "message": "no such endpoint"})
    if isinstance(e, NoSuchDelivery):
        return HTTPException(404, detail={"type": "not_found", "message": "no such delivery"})
    return HTTPException(400, detail={"type": "invalid_webhook", "message": str(e)})


def build_webhooks_router(
    webhooks: Webhooks,
    org_member: Callable[[str], Callable[..., Any]],
    session: Callable[..., Any],
) -> APIRouter:
    """``/orgs/{org_id}/webhooks...`` for admins (``org_member("admin")``). Changes to endpoints
    are written to the audit log."""
    r = APIRouter(tags=["webhooks"])
    admin = org_member("admin")

    def actor(m: Any) -> Actor:
        return Actor(getattr(m, "user_sub", None))

    @r.get("/orgs/{org_id}/webhooks/events")
    async def events(org_id: str, _m: Any = Depends(admin)) -> EventsOut:
        return EventsOut(events=sorted(webhooks.events) if webhooks.events is not None else None)

    @r.get("/orgs/{org_id}/webhooks")
    async def list_endpoints(
        org_id: str, _m: Any = Depends(admin), s: AsyncSession = Depends(session)
    ) -> list[EndpointOut]:
        return [EndpointOut(**_out(ep)) for ep in await webhooks.list_endpoints(s, org_id)]

    @r.post("/orgs/{org_id}/webhooks", status_code=201)
    async def add_endpoint(
        org_id: str,
        body: EndpointIn,
        request: Request,
        m: Any = Depends(admin),
        s: AsyncSession = Depends(session),
    ) -> EndpointCreated:
        try:
            ep, secret = await webhooks.add_endpoint(
                s, org_id, body.url, body.events, description=body.description,
                actor=actor(m), request=request,
            )  # fmt: skip
        except (WebhookError, NoSuchEndpoint) as e:
            raise _bad(e) from e
        return EndpointCreated(**_out(ep), secret=secret)

    @r.delete("/orgs/{org_id}/webhooks/{endpoint_id}", status_code=204)
    async def remove_endpoint(
        org_id: str,
        endpoint_id: str,
        request: Request,
        m: Any = Depends(admin),
        s: AsyncSession = Depends(session),
    ) -> Response:
        try:
            await webhooks.remove_endpoint(s, org_id, endpoint_id, actor=actor(m), request=request)
        except (WebhookError, NoSuchEndpoint) as e:
            raise _bad(e) from e
        return Response(status_code=204)

    @r.post("/orgs/{org_id}/webhooks/{endpoint_id}/rotate")
    async def rotate(
        org_id: str,
        endpoint_id: str,
        request: Request,
        m: Any = Depends(admin),
        s: AsyncSession = Depends(session),
    ) -> SecretOut:
        try:
            secret = await webhooks.rotate_secret(
                s, org_id, endpoint_id, actor=actor(m), request=request
            )
        except (WebhookError, NoSuchEndpoint) as e:
            raise _bad(e) from e
        return SecretOut(secret=secret)

    async def _switch(
        org_id: str, endpoint_id: str, enabled: bool, request: Request, m: Any, s: AsyncSession
    ) -> EndpointOut:
        try:
            ep = await webhooks.set_enabled(
                s, org_id, endpoint_id, enabled, actor=actor(m), request=request
            )
        except (WebhookError, NoSuchEndpoint) as e:
            raise _bad(e) from e
        return EndpointOut(**_out(ep))

    @r.post("/orgs/{org_id}/webhooks/{endpoint_id}/enable")
    async def enable(
        org_id: str,
        endpoint_id: str,
        request: Request,
        m: Any = Depends(admin),
        s: AsyncSession = Depends(session),
    ) -> EndpointOut:
        """Turn the endpoint back on and clear its failure count."""
        return await _switch(org_id, endpoint_id, True, request, m, s)

    @r.post("/orgs/{org_id}/webhooks/{endpoint_id}/disable")
    async def disable(
        org_id: str,
        endpoint_id: str,
        request: Request,
        m: Any = Depends(admin),
        s: AsyncSession = Depends(session),
    ) -> EndpointOut:
        """Turn the endpoint off: no new events, and its waiting deliveries fail."""
        return await _switch(org_id, endpoint_id, False, request, m, s)

    @r.post("/orgs/{org_id}/webhooks/{endpoint_id}/test", status_code=202)
    async def send_test(
        org_id: str,
        endpoint_id: str,
        _m: Any = Depends(admin),
        s: AsyncSession = Depends(session),
    ) -> DeliveryQueued:
        try:
            return DeliveryQueued(delivery_id=await webhooks.send_test(s, org_id, endpoint_id))
        except (WebhookError, NoSuchEndpoint) as e:
            raise _bad(e) from e

    @r.get("/orgs/{org_id}/webhook-deliveries")
    async def deliveries(
        org_id: str,
        endpoint_id: str | None = None,
        status: str | None = Query(None, description="pending, delivered or failed"),
        event: str | None = None,
        before: str | None = Query(None, description="a delivery id: only older deliveries"),
        limit: int = Query(50, ge=1, le=200),
        _m: Any = Depends(admin),
        s: AsyncSession = Depends(session),
    ) -> list[DeliveryOut]:
        """Newest first. Page back by passing the last id you got as ``before``."""
        try:
            rows = await webhooks.list_deliveries(
                s,
                org_id,
                endpoint_id=endpoint_id,
                status=status,
                event=event,
                before=before,
                limit=limit,
            )
        except WebhookError as e:
            raise _bad(e) from e
        return [_delivery(d) for d in rows]

    @r.post("/orgs/{org_id}/webhook-deliveries/{delivery_id}/resend", status_code=202)
    async def resend(
        org_id: str,
        delivery_id: str,
        request: Request,
        m: Any = Depends(admin),
        s: AsyncSession = Depends(session),
    ) -> DeliveryQueued:
        """Send a failed delivery again, with the same event id, as a new delivery."""
        try:
            new = await webhooks.resend(s, org_id, delivery_id, actor=actor(m), request=request)
        except (WebhookError, NoSuchEndpoint, NoSuchDelivery) as e:
            raise _bad(e) from e
        return DeliveryQueued(delivery_id=new)

    return r
