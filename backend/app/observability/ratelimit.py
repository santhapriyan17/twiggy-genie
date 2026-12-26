"""In-process sliding-window rate limiter. Correct for the single-process deployment this app uses."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from threading import Lock

WINDOW_SECONDS = 60.0


class RateLimiter:
    def __init__(self) -> None:
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def allow(self, key: str, limit_per_minute: int) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._events[key]
            while q and now - q[0] > WINDOW_SECONDS:
                q.popleft()
            if len(q) >= limit_per_minute:
                return False
            q.append(now)
            return True


limiter = RateLimiter()
