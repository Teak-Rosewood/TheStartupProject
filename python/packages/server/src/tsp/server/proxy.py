"""The viewer's address and scheme, taken only from what our own proxies added.

Each proxy appends the address it received the request from to ``X-Forwarded-For``. Entries to
the left of the ones our proxies appended were sent by the client and can say anything, so only
the entry ``hops`` from the right is trusted (CloudFront straight to the task: one hop). Uvicorn's
own proxy handling must stay off (``proxy_headers=False``): with ``forwarded_allow_ips="*"`` it
takes the leftmost entry, which the client chooses.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

Scope = dict[str, Any]


def trusted_entry(values: Iterable[str], hops: int) -> str | None:
    """The entry the outermost of ``hops`` trusted proxies appended, or None when there is none.

    ``values`` are the header's values in order (a header may be sent more than once). With fewer
    entries than hops, the leftmost one was still appended by one of our proxies.
    """
    if hops <= 0:
        return None
    entries = [e.strip() for v in values for e in v.split(",") if e.strip()]
    if not entries:
        return None
    return entries[-hops] if len(entries) >= hops else entries[0]


class TrustedProxyMiddleware:
    """Set the request's client address and scheme from the trusted forwarding headers."""

    def __init__(self, app: Any, hops: int = 1):
        self.app, self.hops = app, hops

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        if scope["type"] in ("http", "websocket") and self.hops > 0:
            forwarded: list[str] = []
            proto: list[str] = []
            for name, value in scope.get("headers", []):
                if name == b"x-forwarded-for":
                    forwarded.append(value.decode("latin-1"))
                elif name == b"x-forwarded-proto":
                    proto.append(value.decode("latin-1"))
            host = trusted_entry(forwarded, self.hops)
            scheme = trusted_entry(proto, self.hops)
            if host or scheme in ("http", "https"):
                scope = dict(scope)
                if host:
                    scope["client"] = (_strip_port(host), 0)
                if scheme in ("http", "https"):
                    ws = scope["type"] == "websocket"
                    scope["scheme"] = ("wss" if scheme == "https" else "ws") if ws else scheme
        await self.app(scope, receive, send)


def _strip_port(host: str) -> str:
    if host.startswith("["):  # [v6]:port
        return host[1 : host.index("]")] if "]" in host else host
    if host.count(":") == 1:  # v4:port
        return host.split(":", 1)[0]
    return host
