"""Retry policy and circuit breaker.

Both take an injectable clock / random source so tests run instantly and deterministically.
"""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from enum import StrEnum

Clock = Callable[[], float]


@dataclass(frozen=True)
class RetryPolicy:
    """Exponential backoff with full jitter, capped.

    attempt 0 is the first retry. delay = uniform(0, min(cap, base * 2**attempt)).
    """

    max_attempts: int = 4
    base_delay: float = 0.5
    max_delay: float = 8.0
    max_retry_after: float = 30.0

    def backoff(self, attempt: int, rand: Callable[[], float] = random.random) -> float:
        ceiling = min(self.max_delay, self.base_delay * (2**attempt))
        return round(ceiling * rand(), 4)

    def retry_after(self, header: str | None, now: float | None = None) -> float | None:
        """Parse a Retry-After header (seconds or HTTP date). Returns capped seconds."""
        if not header:
            return None
        header = header.strip()
        try:
            seconds = float(header)
        except ValueError:
            try:
                when = parsedate_to_datetime(header)
            except (TypeError, ValueError):
                return None
            current = time.time() if now is None else now
            seconds = when.timestamp() - current
        return max(0.0, min(seconds, self.max_retry_after))


class BreakerState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitOpenError(RuntimeError):
    """Raised instead of calling a dependency that has been failing."""

    def __init__(self, retry_in: float) -> None:
        super().__init__(f"Circuit open; next attempt allowed in {retry_in:.0f}s")
        self.retry_in = retry_in


class CircuitBreaker:
    """Classic three-state breaker.

    CLOSED: calls go through; consecutive failures are counted.
    OPEN: after `failure_threshold` failures, calls are refused for `reset_timeout` seconds.
    HALF_OPEN: after the timeout one trial call is allowed. Success closes the breaker,
    failure opens it again.
    """

    def __init__(
        self,
        failure_threshold: int = 3,
        reset_timeout: float = 60.0,
        clock: Clock = time.monotonic,
    ) -> None:
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be >= 1")
        self.failure_threshold = failure_threshold
        self.reset_timeout = reset_timeout
        self._clock = clock
        self._lock = threading.Lock()
        self._failures = 0
        self._opened_at: float | None = None
        self._trial_in_flight = False

    @property
    def state(self) -> BreakerState:
        with self._lock:
            return self._state_unlocked()

    def _state_unlocked(self) -> BreakerState:
        if self._opened_at is None:
            return BreakerState.CLOSED
        if self._clock() - self._opened_at >= self.reset_timeout:
            return BreakerState.HALF_OPEN
        return BreakerState.OPEN

    def before_call(self) -> None:
        """Raise CircuitOpenError if the call should not be attempted."""
        with self._lock:
            state = self._state_unlocked()
            if state is BreakerState.CLOSED:
                return
            if state is BreakerState.HALF_OPEN and not self._trial_in_flight:
                self._trial_in_flight = True
                return
            assert self._opened_at is not None
            remaining = max(0.0, self.reset_timeout - (self._clock() - self._opened_at))
            raise CircuitOpenError(remaining)

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            self._opened_at = None
            self._trial_in_flight = False

    def record_failure(self) -> None:
        with self._lock:
            self._trial_in_flight = False
            if self._opened_at is not None:
                # Failed trial in HALF_OPEN (or a late failure while OPEN): re-open.
                self._opened_at = self._clock()
                return
            self._failures += 1
            if self._failures >= self.failure_threshold:
                self._opened_at = self._clock()
