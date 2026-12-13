"""Helpers for the live smoke tests."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable

import httpx
import pytest

Sleep = Callable[[float], Awaitable[None]]


def need_env(*names: str) -> dict[str, str]:
    missing = [n for n in names if not os.environ.get(n)]
    if missing:
        pytest.skip(f"set {', '.join(missing)} to run this live test")
    return {n: os.environ[n] for n in names}


def backoff_delay(response: httpx.Response, attempt: int, first: float, cap: float) -> float:
    """Seconds to wait after a 429: the server's ``Retry-After`` in seconds when it sends one,
    otherwise ``first`` doubled per earlier attempt. Never more than ``cap``."""
    try:
        wait = float(response.headers.get("Retry-After", ""))
    except ValueError:
        wait = first * 2**attempt
    return max(0.0, min(wait, cap))


async def get_with_backoff(
    send: Callable[[], Awaitable[httpx.Response]],
    what: str,
    *,
    attempts: int = 4,
    first_delay: float = 5.0,
    max_delay: float = 60.0,
    sleep: Sleep = asyncio.sleep,
) -> httpx.Response:
    """Call ``send`` until it answers something other than HTTP 429, waiting between tries.

    Free public APIs (GDELT asks for one request every 5 seconds) rate limit shared CI runners, and
    a busy service is not a broken parser, so the test is skipped, not failed, when the last try is
    still limited. Any other error status raises at once."""
    for attempt in range(attempts):
        response = await send()
        if response.status_code != 429:
            response.raise_for_status()
            return response
        if attempt < attempts - 1:
            await sleep(backoff_delay(response, attempt, first_delay, max_delay))
    pytest.skip(f"{what} still rate limited (HTTP 429) after {attempts} tries")
