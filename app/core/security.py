"""Security helpers: pseudonymous user hashes and an in-memory token bucket."""

from __future__ import annotations

import hashlib
import threading
import time


def user_hash(user_id: str, salt: str = "getnet-agent") -> str:
    """Stable pseudonym used in logs and traces instead of the raw identifier."""
    return hashlib.sha256(f"{salt}:{user_id}".encode()).hexdigest()[:16]


class RateLimiter:
    """Token bucket per key. In-process by design; use Redis when scaling out."""

    def __init__(self, limit_per_minute: int, clock=time.monotonic) -> None:
        self._limit = max(1, limit_per_minute)
        self._capacity = float(self._limit)
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()
        self._clock = clock

    def allow(self, key: str) -> bool:
        now = self._clock()
        with self._lock:
            tokens, last = self._buckets.get(key, (self._capacity, now))
            refill = (now - last) * (self._limit / 60.0)
            tokens = min(self._capacity, tokens + refill)
            if tokens < 1.0:
                self._buckets[key] = (tokens, now)
                return False
            self._buckets[key] = (tokens - 1.0, now)
            return True

    def retry_after_seconds(self) -> int:
        return max(1, int(60 / self._limit))
