"""An egress proxy for the render browser: every connection goes to an address ``safe_url`` checked.

The browser is pointed at this proxy (``chromium_args``), so it never resolves names itself. For
each CONNECT (HTTPS, WSS) or plain HTTP request the proxy runs ``safe_url`` on the host and port,
then connects to the address it checked. A name that answers differently the second time (DNS
rebinding) cannot reach a private address, because there is no second lookup. Loopback is sent
through the proxy too, and QUIC and WebRTC traffic outside the proxy are turned off.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from types import TracebackType
from urllib.parse import urlsplit

from .errors import UnsafeURL
from .safe_url import Resolver, safe_url

log = logging.getLogger("tsp.crawl")

Opener = Callable[[str, int], Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]]]

# Hop-by-hop headers the proxy drops from a plain HTTP request; it sends its own Host and
# Connection.
_DROP = {"proxy-connection", "proxy-authorization", "connection", "keep-alive", "host", "te"}
_HEAD_LIMIT = 64 * 1024


async def _open(ip: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    return await asyncio.wait_for(asyncio.open_connection(ip, port), 15)


class EgressProxy:
    """A small HTTP proxy on 127.0.0.1 that only connects to addresses ``safe_url`` accepts.

    ``async with EgressProxy() as proxy:`` then launch the browser with ``proxy.chromium_args()``.
    Refused requests get a 403 and are listed in ``blocked``."""

    def __init__(
        self,
        resolver: Resolver | None = None,
        allowed_ports: tuple[int, ...] = (80, 443),
        *,
        opener: Opener | None = None,
        idle_timeout: float = 60.0,
    ):
        self._resolver = resolver
        self._ports = allowed_ports
        self._open = opener or _open
        self._idle = idle_timeout
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self.port = 0
        self.blocked: list[str] = []

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def chromium_args(self) -> list[str]:
        """Chromium flags that send all of the browser's traffic through this proxy."""
        return [
            f"--proxy-server={self.url}",
            "--proxy-bypass-list=<-loopback>",  # loopback goes through the proxy, which refuses it
            "--disable-quic",
            "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
        ]

    async def start(self) -> EgressProxy:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0, limit=_HEAD_LIMIT)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            for t in list(self._tasks):
                t.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)
            await self._server.wait_closed()
            self._server = None

    async def __aenter__(self) -> EgressProxy:
        return await self.start()

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
        try:
            await self._handle(reader, writer)
        except (OSError, TimeoutError, asyncio.IncompleteReadError):
            pass
        finally:
            if task is not None:
                self._tasks.discard(task)
            writer.close()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), self._idle)
        except (asyncio.LimitOverrunError, ValueError):
            await self._answer(writer, 431, "request head too large")
            return
        lines = head.decode("latin-1").split("\r\n")
        try:
            method, target, version = lines[0].split(" ")
        except ValueError:
            await self._answer(writer, 400, "malformed request")
            return
        if method.upper() == "CONNECT":
            await self._connect(reader, writer, target)
        else:
            await self._forward(reader, writer, method, target, version, lines[1:])

    async def _check(self, url: str, shown: str) -> tuple[str, int] | None:
        try:
            r = await safe_url(url, resolver=self._resolver, allowed_ports=self._ports)
        except UnsafeURL as e:
            log.info("egress proxy refused %s: %s", shown, e)
            self.blocked.append(shown)
            return None
        return r.ip, r.port

    async def _connect(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, target: str
    ) -> None:
        host, sep, port = target.rpartition(":")
        if not sep or not port.isdigit() or not host:
            await self._answer(writer, 400, "CONNECT needs host:port")
            return
        dest = await self._check(f"https://{host}:{port}/", target)
        if dest is None:
            await self._answer(writer, 403, "blocked by egress policy")
            return
        try:
            up_r, up_w = await self._open(*dest)
        except (OSError, TimeoutError):
            await self._answer(writer, 502, "upstream unreachable")
            return
        writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        await writer.drain()
        await self._splice(reader, writer, up_r, up_w)

    async def _forward(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        method: str,
        target: str,
        version: str,
        headers: list[str],
    ) -> None:
        parts = urlsplit(target)
        if parts.scheme.lower() != "http" or not parts.hostname:
            await self._answer(writer, 400, "only absolute http:// URLs and CONNECT")
            return
        dest = await self._check(target, target)
        if dest is None:
            await self._answer(writer, 403, "blocked by egress policy")
            return
        try:
            up_r, up_w = await self._open(*dest)
        except (OSError, TimeoutError):
            await self._answer(writer, 502, "upstream unreachable")
            return
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        kept = [h for h in headers if h and h.split(":", 1)[0].strip().lower() not in _DROP]
        head = [f"{method} {path} {version}", f"Host: {parts.netloc}", *kept, "Connection: close"]
        up_w.write(("\r\n".join(head) + "\r\n\r\n").encode("latin-1"))
        await up_w.drain()
        await self._splice(reader, writer, up_r, up_w)

    async def _splice(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        up_r: asyncio.StreamReader,
        up_w: asyncio.StreamWriter,
    ) -> None:
        async def pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
            try:
                while data := await asyncio.wait_for(src.read(65536), self._idle):
                    dst.write(data)
                    await dst.drain()
            except (OSError, TimeoutError):
                pass
            finally:
                with contextlib.suppress(OSError, RuntimeError):
                    if dst.can_write_eof():
                        dst.write_eof()

        # The exchange ends when the server side is done; the client side may stay open idle.
        upstream = asyncio.ensure_future(pipe(reader, up_w))
        try:
            await pipe(up_r, writer)
        finally:
            upstream.cancel()
            await asyncio.gather(upstream, return_exceptions=True)
            up_w.close()

    @staticmethod
    async def _answer(writer: asyncio.StreamWriter, status: int, reason: str) -> None:
        body = reason.encode()
        writer.write(
            f"HTTP/1.1 {status} {reason}\r\nContent-Type: text/plain\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
            + body
        )
        with contextlib.suppress(OSError):
            await writer.drain()
