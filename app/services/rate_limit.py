"""Counts recent requests in memory. Each copy of the app counts for itself; see tally.py."""

import time
from collections import deque

from app.errors import AppError


class RateLimiter:
    WINDOW_SECONDS = 60

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = {}
        self._next_cleanup = 0.0

    def check(self, key: str, limit: int) -> None:
        now = time.monotonic()
        oldest_allowed = now - self.WINDOW_SECONDS
        if now >= self._next_cleanup:
            self._forget_idle(oldest_allowed)
            self._next_cleanup = now + self.WINDOW_SECONDS
        hits = self._hits.setdefault(key, deque())
        while hits and hits[0] <= oldest_allowed:
            hits.popleft()
        if len(hits) >= limit:
            wait = int(hits[0] - oldest_allowed) + 1
            raise AppError(
                "RATE_LIMITED", f"Too many requests. Try again in {wait} seconds.", 429, wait
            )
        hits.append(now)

    def _forget_idle(self, oldest_allowed: float) -> None:
        self._hits = {k: h for k, h in self._hits.items() if h and h[-1] > oldest_allowed}
