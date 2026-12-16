"""Does an upload's content match the type it was declared as?

The declared type is whatever the client said, and S3 only checks that the object was stored
with that header. Before a file is marked ready, its bytes are checked against the type: a file
signature for images and PDFs, valid UTF-8 without NUL bytes for text. Types with no check here
pass, so a product that allows other types decides for itself.
"""

from __future__ import annotations

from collections.abc import Callable

PNG = b"\x89PNG\r\n\x1a\n"
JPEG = b"\xff\xd8\xff"
PDF = b"%PDF-"


def _png(data: bytes) -> bool:
    return data.startswith(PNG)


def _jpeg(data: bytes) -> bool:
    return data.startswith(JPEG)


def _webp(data: bytes) -> bool:
    return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"


def _gif(data: bytes) -> bool:
    return data[:6] in (b"GIF87a", b"GIF89a")


def _pdf(data: bytes) -> bool:
    # Readers accept the header anywhere in the first 1024 bytes, so some real files have a prefix.
    return PDF in data[:1024]


def _text(data: bytes) -> bool:
    if b"\x00" in data:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


CHECKS: dict[str, Callable[[bytes], bool]] = {
    "image/png": _png,
    "image/jpeg": _jpeg,
    "image/webp": _webp,
    "image/gif": _gif,
    "application/pdf": _pdf,
    "text/plain": _text,
    "text/csv": _text,
}


def content_matches(content_type: str, data: bytes) -> bool:
    """False when ``data`` is plainly not ``content_type``; True when it is or there is no check."""
    check = CHECKS.get(content_type.split(";", 1)[0].strip().lower())
    return True if check is None else check(data)
