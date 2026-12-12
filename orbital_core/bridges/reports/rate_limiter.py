"""The progress rate per task (R2 section 6.6): a token bucket in memory."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable


class RateLimiter:
    """``rate`` tokens per minute per key, at most ``burst`` held; one token per milestone.

    In memory only: after an executor restart a task starts with a full bucket, which can
    admit at most ``burst`` more milestones than the rate, never more than the task's quota.
    """

    def __init__(
        self, rate_per_minute: int, burst: int, clock: Callable[[], float] = time.monotonic
    ) -> None:
        if rate_per_minute < 1 or burst < 1:
            raise ValueError("the rate and the burst must be positive")
        self._per_second = rate_per_minute / 60.0
        self._burst = float(burst)
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: dict[str, tuple[float, float]] = {}

    def take(self, key: str) -> bool:
        """Take one token for *key*; ``False`` when its bucket is empty."""
        now = self._clock()
        with self._lock:
            tokens, then = self._buckets.get(key, (self._burst, now))
            tokens = min(self._burst, tokens + (now - then) * self._per_second)
            if tokens < 1.0:
                self._buckets[key] = (tokens, now)
                return False
            self._buckets[key] = (tokens - 1.0, now)
            return True

    def forget(self, key: str) -> None:
        """Drop *key*'s bucket (its task's window closed)."""
        with self._lock:
            self._buckets.pop(key, None)
