"""Per-provider circuit breaker.

A provider that is down answers every request slowly and then with an error. Without a breaker each
request pays for that before falling back. After ``failure_threshold`` failures in a row the breaker
opens and the router stops sending that provider traffic. After ``reset_timeout`` seconds it lets
exactly one probe request through (half-open): if the probe works the breaker closes, if it fails
the breaker opens again and waits twice as long (up to ``max_reset_timeout``).

Only failures that say the provider is unhealthy count: server errors, timeouts and connection
errors. Rate limits, bad credentials and refused requests are about one key or one request, not the
provider, and are handled by key cooldowns.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"


def counts_against_provider(error: BaseException | None) -> bool:
    """True for failures that indicate the provider, not the key or the request, is unhealthy."""
    if error is None:
        return True
    status = getattr(error, "status", None)
    return status is None or status >= 500


@dataclass
class _State:
    consecutive_failures: int = 0
    opened_at: float | None = None
    timeout: float = 0.0
    probe_started: float | None = None
    last_error: str | None = None
    trips: int = 0


@dataclass
class CircuitBreakers:
    """One breaker per platform. Thread-safe; ``clock`` is injectable for tests."""

    failure_threshold: int = 5
    reset_timeout: float = 30.0
    max_reset_timeout: float = 300.0
    probe_timeout: float = 60.0  # a probe that never reports back frees its slot after this long
    clock: Callable[[], float] = time.monotonic
    _states: dict[str, _State] = field(default_factory=dict, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __post_init__(self) -> None:
        if self.failure_threshold < 1 or self.reset_timeout <= 0:
            raise ValueError("failure_threshold must be at least 1 and reset_timeout positive")

    def _state(self, platform: str) -> _State:
        return self._states.setdefault(platform, _State())

    def _phase(self, st: _State, now: float) -> str:
        if st.opened_at is None:
            return CLOSED
        if now - st.opened_at < st.timeout:
            return OPEN
        return HALF_OPEN

    def _probe_free(self, st: _State, now: float) -> bool:
        return st.probe_started is None or now - st.probe_started >= self.probe_timeout

    def state(self, platform: str) -> str:
        with self._lock:
            return self._phase(self._state(platform), self.clock())

    def available(self, platform: str) -> bool:
        """Whether a request may be routed to ``platform`` now. Does not take the probe slot."""
        with self._lock:
            st, now = self._state(platform), self.clock()
            phase = self._phase(st, now)
            return phase == CLOSED or (phase == HALF_OPEN and self._probe_free(st, now))

    def wants_probe(self, platform: str) -> bool:
        """True while the breaker is half-open with its probe slot free."""
        with self._lock:
            st, now = self._state(platform), self.clock()
            return self._phase(st, now) == HALF_OPEN and self._probe_free(st, now)

    def begin(self, platform: str) -> None:
        """Call when a request has been routed to ``platform``: a half-open breaker's one probe."""
        with self._lock:
            st, now = self._state(platform), self.clock()
            if self._phase(st, now) == HALF_OPEN:
                st.probe_started = now

    def success(self, platform: str) -> None:
        with self._lock:
            self._states[platform] = _State(trips=self._state(platform).trips)

    def failure(self, platform: str, error: BaseException | None = None) -> None:
        if not counts_against_provider(error):
            return
        with self._lock:
            st, now = self._state(platform), self.clock()
            phase = self._phase(st, now)
            st.last_error = str(error) if error else None
            if phase == HALF_OPEN:  # the probe failed: wait longer before the next one
                st.timeout = min(max(st.timeout, self.reset_timeout) * 2, self.max_reset_timeout)
                st.opened_at, st.probe_started = now, None
                st.trips += 1
            elif phase == CLOSED:
                st.consecutive_failures += 1
                if st.consecutive_failures >= self.failure_threshold:
                    st.opened_at, st.timeout, st.probe_started = now, self.reset_timeout, None
                    st.trips += 1

    def snapshot(self) -> dict[str, dict[str, Any]]:
        """What the health route reports: state, failures in a row, seconds until the next probe."""
        with self._lock:
            now = self.clock()
            out: dict[str, dict[str, Any]] = {}
            for name, st in sorted(self._states.items()):
                phase = self._phase(st, now)
                retry = None
                if phase == OPEN and st.opened_at is not None:
                    retry = round(st.timeout - (now - st.opened_at), 1)
                out[name] = {
                    "state": phase,
                    "consecutive_failures": st.consecutive_failures,
                    "retry_in_seconds": retry,
                    "last_error": st.last_error,
                    "times_opened": st.trips,
                }
            return out
