"""In-memory sliding-window rate limiter (single-instance; documented limitation)."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, status


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, limit: int, window_s: float) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > window_s:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()


def rate_limit(bucket: str, limit: int, window_s: float = 60.0):  # type: ignore[no-untyped-def]
    """FastAPI dependency factory: limit requests per client IP for a bucket."""

    def _dep(request: Request) -> None:
        client = request.client.host if request.client else "unknown"
        if not limiter.check(f"{bucket}:{client}", limit, window_s):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests, try again later.",
                headers={"Retry-After": str(int(window_s))},
            )

    return _dep
