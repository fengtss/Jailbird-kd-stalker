"""
Simple per-user rate limiter for scoreboard submissions.

Protects the host machine from OCR spam without affecting normal play.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from threading import Lock


class RateLimiter:
    """Sliding-window rate limiter keyed by user id."""

    def __init__(self, max_calls: int = 5, window_seconds: float = 60.0) -> None:
        self.max_calls = max(1, max_calls)
        self.window = max(1.0, window_seconds)
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def allow(self, key: str) -> bool:
        """Return True if the call is allowed; False if rate-limited."""
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            # Drop timestamps outside the window
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.max_calls:
                return False
            q.append(now)
            return True

    def retry_after(self, key: str) -> float:
        """Seconds until the oldest hit falls out of the window (0 if allowed)."""
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) < self.max_calls:
                return 0.0
            return max(0.0, self.window - (now - q[0]))


def _build_limiter() -> RateLimiter:
    try:
        import config
        return RateLimiter(
            max_calls=getattr(config, "SUBMISSION_RATE_LIMIT", 6),
            window_seconds=getattr(config, "SUBMISSION_RATE_WINDOW_SECONDS", 120.0),
        )
    except Exception:
        return RateLimiter(max_calls=6, window_seconds=120.0)


# Shared instance: configurable via SUBMISSION_RATE_LIMIT / WINDOW in .env
submission_limiter = _build_limiter()
