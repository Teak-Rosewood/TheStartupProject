"""Outbound webhooks: an organization's endpoints get signed JSON for the events they subscribe to.

``Webhooks.emit`` writes one delivery per subscribed endpoint in the caller's transaction and
queues a job, so an event is sent only if the change that caused it commits. The job POSTs the
event, signed with HMAC-SHA256, and retries on ``RETRY_AFTER`` until the receiver answers 2xx or
the schedule runs out (about two days), when the delivery is marked ``failed``.

Every URL goes through ``guard``, which the app supplies (the sample API passes
``tsp.crawl.safe_url``): it must refuse private, loopback and metadata addresses and return the
address it checked, which is the one the request connects to, so a name cannot be re-resolved to a
private address between the check and the request. Redirects are not followed.

Receivers check ``Webhook-Signature: t=<unix time>,v1=<hex>`` with :func:`verify_signature`; the
signature covers ``f"{t}.{body}"``. After a rotation the old secret signs too (a second ``v1``)
for ``ROTATION_GRACE``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets as _secrets
import time
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from urllib.parse import urlsplit, urlunsplit

import httpx
from sqlalchemy import and_, delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor, record
from tsp.db import adopt_org, all_orgs_scope, org_scope, rescope_org
from tsp.jobs import JobContext, JobRegistry, enqueue

from .models import WebhookDelivery, WebhookEndpoint

log = logging.getLogger("tsp.notify.webhooks")

DELIVER_JOB = "notify.webhook_deliver"
PRUNE_JOB = "notify.webhook_prune"
TEST_EVENT = "webhook.test"
DELIVERY_STATUSES = ("pending", "delivered", "failed")
# Seconds to wait after each failed attempt: 1 min, 5 min, 30 min, 2 h, 6 h, 12 h, 24 h.
RETRY_AFTER: tuple[int, ...] = (60, 300, 1800, 7200, 21600, 43200, 86400)
ROTATION_GRACE = timedelta(hours=24)
SIGNATURE_HEADER = "Webhook-Signature"
_EVENT_CHARS = set("abcdefghijklmnopqrstuvwxyz0123456789._-")


class Target(Protocol):
    """What ``guard`` returns: the checked URL and the address to connect to."""

    url: str
    scheme: str
    host: str
    port: int
    ip: str


Guard = Callable[[str], Awaitable[Target]]


class WebhookError(ValueError):
    """A request the caller can fix: a bad URL or event name, or too many endpoints."""


class NoSuchEndpoint(LookupError):
    pass


class NoSuchDelivery(LookupError):
    pass


def new_secret() -> str:
    return "whsec_" + _secrets.token_urlsafe(32)


def sign(secret: str, timestamp: int, body: bytes) -> str:
    """Hex HMAC-SHA256 of ``f"{timestamp}.{body}"``."""
    msg = str(timestamp).encode() + b"." + body
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def signature_header(secrets: Sequence[str], timestamp: int, body: bytes) -> str:
    return ",".join([f"t={timestamp}", *(f"v1={sign(s, timestamp, body)}" for s in secrets)])


def verify_signature(
    secret: str | Sequence[str],
    header: str,
    body: bytes,
    *,
    tolerance: int = 300,
    now: float | None = None,
) -> bool:
    """True when ``header`` carries a ``v1`` signature of ``body`` by one of the secrets and its
    timestamp is within ``tolerance`` seconds of now (which stops replays of old deliveries)."""
    keys = [secret] if isinstance(secret, str) else list(secret)
    ts: int | None = None
    sigs: list[str] = []
    for part in header.split(","):
        k, _, v = part.strip().partition("=")
        if k == "t" and v.isdigit():
            ts = int(v)
        elif k == "v1" and v:
            sigs.append(v)
    if ts is None or not sigs:
        return False
    if abs((time.time() if now is None else now) - ts) > tolerance:
        return False
    expected = [sign(k, ts, body) for k in keys]
    return any(hmac.compare_digest(s, e) for s in sigs for e in expected)


def _body(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()


class Webhooks:
    """Endpoints, deliveries and the delivery job for one app.

    ``events``: the event names endpoints may subscribe to (``None`` accepts any well-formed name);
    ``webhook.test`` is always allowed. ``client``: the ``httpx.AsyncClient`` to send with (one with
    a ``timeout`` second timeout is made otherwise). ``max_endpoints``: per organization.
    ``disable_after``: failed deliveries in a row (each after all its retries) that turn an
    endpoint off; ``on_disabled(session, endpoint)`` is then called, in a savepoint.
    """

    def __init__(
        self,
        guard: Guard,
        *,
        events: Sequence[str] | None = None,
        client: httpx.AsyncClient | None = None,
        timeout: float = 10.0,
        max_endpoints: int = 10,
        retry_after: Sequence[int] = RETRY_AFTER,
        user_agent: str = "tsp-webhooks/1",
        clock: Callable[[], datetime] | None = None,
        disable_after: int = 5,
        on_disabled: Callable[[AsyncSession, WebhookEndpoint], Awaitable[None]] | None = None,
    ):
        self.guard = guard
        self.disable_after = disable_after
        self.on_disabled = on_disabled
        self.events = None if events is None else frozenset(events) | {TEST_EVENT}
        self.client = client or httpx.AsyncClient(timeout=timeout, follow_redirects=False)
        self.max_endpoints = max_endpoints
        self.retry_after = tuple(retry_after)
        self.user_agent = user_agent
        self.clock = clock or (lambda: datetime.now(UTC))

    async def aclose(self) -> None:
        await self.client.aclose()

    # -- endpoints -----------------------------------------------------------------------------

    def _check_events(self, events: Sequence[str]) -> list[str]:
        names = list(dict.fromkeys(e.strip() for e in events if e.strip()))
        if not names:
            raise WebhookError("subscribe to at least one event, or '*' for all")
        for name in names:
            if name == "*":
                continue
            if not set(name) <= _EVENT_CHARS or len(name) > 100:
                raise WebhookError(f"not an event name: {name!r}")
            if self.events is not None and name not in self.events:
                raise WebhookError(f"unknown event {name!r}")
        return names

    async def _check_url(self, url: str) -> str:
        url = url.strip()
        if urlsplit(url).scheme != "https":
            raise WebhookError("the endpoint URL must use https")
        if len(url) > 2000:
            raise WebhookError("the endpoint URL is too long")
        try:
            await self.guard(url)
        except Exception as e:
            raise WebhookError(f"the endpoint URL is not allowed: {e}") from e
        return url

    async def add_endpoint(
        self,
        session: AsyncSession,
        org_id: str,
        url: str,
        events: Sequence[str],
        *,
        description: str = "",
        actor: Actor | None = None,
        request: Any = None,
    ) -> tuple[WebhookEndpoint, str]:
        """The new endpoint and its signing secret (shown once; ``rotate_secret`` makes a new one)."""
        names = self._check_events(events)
        checked = await self._check_url(url)
        await rescope_org(session, org_id)
        count = len((await session.scalars(select(WebhookEndpoint.id).where(
            WebhookEndpoint.org_id == org_id))).all())  # fmt: skip
        if count >= self.max_endpoints:
            raise WebhookError(f"an organization can have at most {self.max_endpoints} endpoints")
        secret = new_secret()
        ep = WebhookEndpoint(
            org_id=org_id, url=checked, events=names, description=description[:200], secret=secret
        )
        session.add(ep)
        await session.flush()
        if actor is not None:
            await record(session, "webhook.added", actor=actor, target=("webhook", ep.id),
                         request=request, org_id=org_id, url=checked, events=names)  # fmt: skip
        return ep, secret

    async def list_endpoints(self, session: AsyncSession, org_id: str) -> list[WebhookEndpoint]:
        await rescope_org(session, org_id)
        rows = await session.scalars(
            select(WebhookEndpoint)
            .where(WebhookEndpoint.org_id == org_id)
            .order_by(WebhookEndpoint.created_at, WebhookEndpoint.id)
        )
        return list(rows)

    async def _endpoint(
        self, session: AsyncSession, org_id: str, endpoint_id: str
    ) -> WebhookEndpoint:
        await rescope_org(session, org_id)
        ep = await session.get(WebhookEndpoint, endpoint_id)
        if ep is None or ep.org_id != org_id:
            raise NoSuchEndpoint(endpoint_id)
        return ep

    async def remove_endpoint(
        self,
        session: AsyncSession,
        org_id: str,
        endpoint_id: str,
        *,
        actor: Actor | None = None,
        request: Any = None,
    ) -> None:
        """Deletes the endpoint and its deliveries, pending ones included."""
        ep = await self._endpoint(session, org_id, endpoint_id)
        await session.execute(delete(WebhookEndpoint).where(WebhookEndpoint.id == ep.id))
        if actor is not None:
            await record(session, "webhook.removed", actor=actor, target=("webhook", endpoint_id),
                         request=request, org_id=org_id, url=ep.url)  # fmt: skip

    async def rotate_secret(
        self,
        session: AsyncSession,
        org_id: str,
        endpoint_id: str,
        *,
        actor: Actor | None = None,
        request: Any = None,
    ) -> str:
        """A new secret; the old one keeps signing for ``ROTATION_GRACE``."""
        ep = await self._endpoint(session, org_id, endpoint_id)
        ep.previous_secret = ep.secret
        ep.previous_secret_until = self.clock() + ROTATION_GRACE
        ep.secret = new_secret()
        await session.flush()
        if actor is not None:
            await record(session, "webhook.secret_rotated", actor=actor,
                         target=("webhook", endpoint_id), request=request, org_id=org_id)  # fmt: skip
        return ep.secret

    async def set_enabled(
        self,
        session: AsyncSession,
        org_id: str,
        endpoint_id: str,
        enabled: bool,
        *,
        actor: Actor | None = None,
        request: Any = None,
    ) -> WebhookEndpoint:
        """Turn an endpoint on (clearing its failure count) or off. A turned-off endpoint gets no
        new events, and its waiting deliveries fail; a ``webhook.test`` still goes to it."""
        ep = await self._endpoint(session, org_id, endpoint_id)
        if enabled:
            ep.disabled_at, ep.disabled_reason, ep.failures = None, None, 0
        elif ep.disabled_at is None:
            ep.disabled_at, ep.disabled_reason = self.clock(), "turned off by an admin"
        await session.flush()
        if actor is not None:
            action = "webhook.enabled" if enabled else "webhook.disabled"
            await record(session, action, actor=actor, target=("webhook", endpoint_id),
                         request=request, org_id=org_id)  # fmt: skip
        return ep

    async def _failed_in_a_row(self, session: AsyncSession, ep: WebhookEndpoint) -> None:
        ep.failures += 1
        if ep.disabled_at is not None or ep.failures < self.disable_after:
            return
        ep.disabled_at = self.clock()
        ep.disabled_reason = f"{ep.failures} deliveries in a row failed"
        log.warning("webhook endpoint %s turned off: %s", ep.id, ep.disabled_reason)
        if self.on_disabled is not None:
            try:
                async with session.begin_nested():
                    await self.on_disabled(session, ep)
            except Exception:
                log.exception("on_disabled failed for webhook endpoint %s", ep.id)

    # -- events --------------------------------------------------------------------------------

    async def _queue(
        self, session: AsyncSession, ep: WebhookEndpoint, event: str, data: dict[str, Any]
    ) -> str:
        delivery = WebhookDelivery(
            org_id=ep.org_id,
            endpoint_id=ep.id,
            event=event,
            payload={},
            next_attempt_at=self.clock(),
        )
        session.add(delivery)
        await session.flush()
        delivery.payload = {
            "id": delivery.id,
            "type": event,
            "created_at": self.clock().isoformat(),
            "org_id": ep.org_id,
            "data": data,
        }
        await session.flush()
        await enqueue(session, DELIVER_JOB, {"delivery_id": delivery.id},
                      unique_key=f"webhook:{delivery.id}:0")  # fmt: skip
        return delivery.id

    async def emit(
        self, session: AsyncSession, org_id: str, event: str, data: dict[str, Any]
    ) -> list[str]:
        """Queue ``event`` for every endpoint of ``org_id`` subscribed to it, in the caller's
        transaction, which keeps the row-level security scope it had. ``data`` must be JSON.
        Returns the delivery ids (none without subscribers)."""
        if self.events is not None and event not in self.events:
            raise WebhookError(f"unknown event {event!r}")
        async with org_scope(session, org_id):  # leaves the caller's own scope as it was
            endpoints = await session.scalars(
                select(WebhookEndpoint)
                .where(WebhookEndpoint.org_id == org_id)
                .order_by(WebhookEndpoint.created_at, WebhookEndpoint.id)
            )
            return [
                await self._queue(session, ep, event, data)
                for ep in list(endpoints)
                if (event in ep.events or "*" in ep.events) and ep.disabled_at is None
            ]

    async def send_test(self, session: AsyncSession, org_id: str, endpoint_id: str) -> str:
        """Queue a ``webhook.test`` event to one endpoint, whatever it subscribes to."""
        ep = await self._endpoint(session, org_id, endpoint_id)
        return await self._queue(session, ep, TEST_EVENT, {"endpoint_id": ep.id})

    async def resend(
        self,
        session: AsyncSession,
        org_id: str,
        delivery_id: str,
        *,
        actor: Actor | None = None,
        request: Any = None,
    ) -> str:
        """Queue a failed delivery again to its endpoint, as a new delivery with the same body
        (and so the same event id). The failed one stays in the history. Returns the new id."""
        await rescope_org(session, org_id)
        old = await session.get(WebhookDelivery, delivery_id)
        if old is None or old.org_id != org_id:
            raise NoSuchDelivery(delivery_id)
        if old.status != "failed":
            raise WebhookError("only failed deliveries can be sent again")
        ep = await self._endpoint(session, org_id, old.endpoint_id)
        delivery = WebhookDelivery(
            org_id=org_id,
            endpoint_id=ep.id,
            event=old.event,
            payload=dict(old.payload),
            next_attempt_at=self.clock(),
        )
        session.add(delivery)
        await session.flush()
        await enqueue(session, DELIVER_JOB, {"delivery_id": delivery.id},
                      unique_key=f"webhook:{delivery.id}:0")  # fmt: skip
        if actor is not None:
            await record(session, "webhook.resent", actor=actor, target=("webhook", ep.id),
                         request=request, org_id=org_id, delivery=delivery_id)  # fmt: skip
        return delivery.id

    async def list_deliveries(
        self,
        session: AsyncSession,
        org_id: str,
        *,
        endpoint_id: str | None = None,
        status: str | None = None,
        event: str | None = None,
        before: str | None = None,
        limit: int = 50,
    ) -> list[WebhookDelivery]:
        """Newest first. ``status``: ``pending``, ``delivered`` or ``failed``. ``before``: a delivery
        id; only deliveries older than it are returned (none when it is not one of this
        organization's), so a list can be paged back."""
        if status is not None and status not in DELIVERY_STATUSES:
            raise WebhookError(f"status must be one of {', '.join(DELIVERY_STATUSES)}")
        await rescope_org(session, org_id)
        q = select(WebhookDelivery).where(WebhookDelivery.org_id == org_id)
        if endpoint_id is not None:
            q = q.where(WebhookDelivery.endpoint_id == endpoint_id)
        if status is not None:
            q = q.where(WebhookDelivery.status == status)
        if event is not None:
            q = q.where(WebhookDelivery.event == event)
        if before is not None:
            mark = await session.get(WebhookDelivery, before)
            if mark is None or mark.org_id != org_id:
                return []
            q = q.where(
                or_(
                    WebhookDelivery.created_at < mark.created_at,
                    and_(
                        WebhookDelivery.created_at == mark.created_at,
                        WebhookDelivery.id < mark.id,
                    ),
                )
            )
        q = q.order_by(WebhookDelivery.created_at.desc(), WebhookDelivery.id.desc()).limit(limit)
        return list(await session.scalars(q))

    # -- delivery ------------------------------------------------------------------------------

    async def _post(self, url: str, headers: dict[str, str], body: bytes) -> tuple[int, str]:
        target = await self.guard(url)
        parts = urlsplit(target.url)
        ip = f"[{target.ip}]" if ":" in target.ip else target.ip
        default_port = 443 if target.scheme == "https" else 80
        connect = urlunsplit(
            (target.scheme, f"{ip}:{target.port}", parts.path or "/", parts.query, "")
        )
        host = target.host if target.port == default_port else f"{target.host}:{target.port}"
        async with self.client.stream(
            "POST",
            connect,
            content=body,
            headers={**headers, "Host": host},
            extensions={"sni_hostname": target.host, "tsp_hide_url_path": True},
        ) as resp:
            head = b""
            async for chunk in resp.aiter_bytes():  # read a little of the answer, never all of it
                head += chunk
                if len(head) >= 500:
                    break
            return resp.status_code, head[:500].decode("utf-8", "replace")

    async def deliver(self, session: AsyncSession, delivery_id: str) -> str | None:
        """One attempt at a pending delivery. Returns its status afterwards, or None when there is
        nothing to do (delivered already, or its endpoint was removed)."""
        d = await adopt_org(session, WebhookDelivery, delivery_id)
        if d is None or d.status != "pending":
            return None
        ep = await session.get(WebhookEndpoint, d.endpoint_id)
        if ep is None:
            return None
        now = self.clock()
        if ep.disabled_at is not None and d.event != TEST_EVENT:
            d.status, d.next_attempt_at, d.last_error = "failed", None, "the endpoint is turned off"
            await session.flush()
            return d.status
        body = _body(d.payload)
        keys = [ep.secret]
        if ep.previous_secret and ep.previous_secret_until and ep.previous_secret_until > now:
            keys.append(ep.previous_secret)
        headers = {
            "Content-Type": "application/json",
            "User-Agent": self.user_agent,
            "Webhook-Id": str(d.payload.get("id") or d.id),  # the event id: a resend keeps it
            "Webhook-Event": d.event,
            SIGNATURE_HEADER: signature_header(keys, int(now.timestamp()), body),
        }
        d.attempts += 1
        try:
            status, text = await self._post(ep.url, headers, body)
            d.last_status = status
            d.last_error = None if 200 <= status < 300 else f"HTTP {status}: {text}"[:500]
        except Exception as e:
            d.last_status = None
            d.last_error = f"{type(e).__name__}: {e}"[:500]
        if d.last_error is None:
            d.status, d.delivered_at, d.next_attempt_at = "delivered", now, None
            ep.failures = 0
        elif d.attempts > len(self.retry_after):
            d.status, d.next_attempt_at = "failed", None
            if d.event != TEST_EVENT:
                await self._failed_in_a_row(session, ep)
        else:
            d.next_attempt_at = now + timedelta(seconds=self.retry_after[d.attempts - 1])
            await enqueue(session, DELIVER_JOB, {"delivery_id": d.id}, run_at=d.next_attempt_at,
                          unique_key=f"webhook:{d.id}:{d.attempts}")  # fmt: skip
        await session.flush()
        return d.status

    async def prune(self, session: AsyncSession, *, keep: timedelta = timedelta(days=30)) -> int:
        """Delete finished deliveries (delivered or failed) created more than ``keep`` ago, in
        every organization. Returns how many went."""
        async with all_orgs_scope(session):
            result = await session.execute(
                delete(WebhookDelivery).where(
                    WebhookDelivery.status != "pending",
                    WebhookDelivery.created_at < self.clock() - keep,
                )
            )
        return int(getattr(result, "rowcount", 0) or 0)

    def register_jobs(self, registry: JobRegistry, *, keep: timedelta = timedelta(days=30)) -> None:
        """``notify.webhook_deliver``: one attempt per job; the next attempt is a new job.
        ``notify.webhook_prune`` daily: finished deliveries older than ``keep`` are deleted."""

        @registry.job(DELIVER_JOB)
        async def deliver(ctx: JobContext, payload: dict[str, Any]) -> None:
            await self.deliver(ctx.session, str(payload["delivery_id"]))

        @registry.job(PRUNE_JOB)
        async def prune(ctx: JobContext, payload: dict[str, Any]) -> None:
            await self.prune(ctx.session, keep=keep)

        registry.schedule("notify-webhook-prune", "daily 03:40", PRUNE_JOB)
