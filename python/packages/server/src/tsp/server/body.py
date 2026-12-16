"""A cap on request body size.

Neither uvicorn nor FastAPI limits a body, and CloudFront forwards large ones, so without a cap
one request to any route that reads JSON can make a task hold all of it in memory. A declared
``Content-Length`` over the cap is answered 413 before the app runs; a body without one (chunked)
is counted as it arrives and stopped with 413 as soon as it passes the cap.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException


def _detail(limit: int) -> dict[str, str]:
    return {"type": "payload_too_large", "message": f"the request body is over {limit} bytes"}


class BodyLimitMiddleware:
    def __init__(self, app: Any, max_bytes: int):
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http" or self.max_bytes <= 0:
            await self.app(scope, receive, send)
            return
        limit = self.max_bytes
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = -1
                if declared > limit or declared < 0:
                    await self._reject(send, 413 if declared > limit else 400, limit)
                    return
        seen = 0

        async def counted() -> Any:
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    # Raised inside the app, so its own error handlers answer with the usual body.
                    raise HTTPException(413, detail=_detail(limit))
            return message

        await self.app(scope, counted, send)

    @staticmethod
    async def _reject(send: Any, status: int, limit: int) -> None:
        detail = (
            _detail(limit)
            if status == 413
            else {"type": "invalid_request", "message": "Content-Length is not a number"}
        )
        body = json.dumps({"error": detail}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"connection", b"close"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
