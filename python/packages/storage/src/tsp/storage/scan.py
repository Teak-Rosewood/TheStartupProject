"""Malware scanning for uploads with a ClamAV daemon (``clamd``), over its INSTREAM protocol."""

from __future__ import annotations

import asyncio
import logging
import struct

from .models import StoredFile
from .service import ObjectStore, ScanUnavailable

log = logging.getLogger("tsp.storage")

CHUNK = 64 * 1024


class ClamdScanner:
    """An ``Uploads.scan`` hook that streams each uploaded object to clamd and rejects it when
    ClamAV reports a finding. Plain TCP (or a Unix socket), no extra dependency.

    It fails closed: when clamd cannot be reached, times out or answers with an error, it raises
    ``ScanUnavailable``, the file stays pending with its object in place, and the client can try
    ``complete`` again. Keep clamd's ``StreamMaxLength`` at least ``UploadPolicy.max_bytes``.

    ``Uploads(store, policy, scan=ClamdScanner(store, "clamd", 3310))``
    """

    def __init__(
        self,
        store: ObjectStore,
        host: str = "127.0.0.1",
        port: int = 3310,
        *,
        unix_socket: str | None = None,
        timeout: float = 30.0,
    ):
        self._store = store
        self._host, self._port, self._unix = host, port, unix_socket
        self._timeout = timeout

    async def __call__(self, f: StoredFile) -> bool:
        data = await self._store.get(f.key)
        try:
            reply = await asyncio.wait_for(self.scan_bytes(data), self._timeout)
        except (OSError, TimeoutError) as e:
            raise ScanUnavailable(f"clamd: {e or type(e).__name__}") from e
        if reply.endswith("FOUND"):
            log.warning("upload %s rejected by ClamAV: %s", f.id, reply)
            return False
        if reply.endswith("OK"):
            return True
        raise ScanUnavailable(f"clamd: {reply}")

    async def scan_bytes(self, data: bytes) -> str:
        """Send ``data`` to clamd and return its answer without the ``stream: `` prefix, for
        example ``OK`` or ``Eicar-Test-Signature FOUND``."""
        if self._unix:
            reader, writer = await asyncio.open_unix_connection(self._unix)
        else:
            reader, writer = await asyncio.open_connection(self._host, self._port)
        try:
            writer.write(b"zINSTREAM\0")
            for i in range(0, len(data), CHUNK):
                part = data[i : i + CHUNK]
                writer.write(struct.pack(">I", len(part)) + part)
                await writer.drain()
            writer.write(struct.pack(">I", 0))
            await writer.drain()
            raw = await reader.readuntil(b"\0")
        except asyncio.IncompleteReadError as e:
            raise OSError("clamd closed the connection without an answer") from e
        finally:
            writer.close()
        answer = raw.rstrip(b"\0").decode("utf-8", "replace").strip()
        return answer.removeprefix("stream:").strip()

    async def ping(self) -> bool:
        """True when clamd answers PING, for a health check."""
        try:
            if self._unix:
                reader, writer = await asyncio.open_unix_connection(self._unix)
            else:
                reader, writer = await asyncio.open_connection(self._host, self._port)
            try:
                writer.write(b"zPING\0")
                await writer.drain()
                raw = await asyncio.wait_for(reader.readuntil(b"\0"), self._timeout)
            finally:
                writer.close()
        except (OSError, TimeoutError, asyncio.IncompleteReadError):
            return False
        return raw.rstrip(b"\0") == b"PONG"
