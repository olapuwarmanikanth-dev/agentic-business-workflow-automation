"""In-memory sliding-window rate limiter (single-instance; documented limitation)."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable

from fastapi import HTTPException, Request, status

from app.core.client_ip import client_ip
from app.core.config import get_settings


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


def rate_limit(bucket: str, limit: int | Callable[[], int], window_s: float = 60.0):  # type: ignore[no-untyped-def]
    """FastAPI dependency factory: limit requests per client IP for a bucket.

    ``limit`` may be a callable so the value is read from settings at request time.
    """

    def _dep(request: Request) -> None:
        client = client_ip(request, get_settings().trusted_proxy_hops)
        n = limit() if callable(limit) else limit
        if not limiter.check(f"{bucket}:{client}", n, window_s):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests, try again later.",
                headers={"Retry-After": str(int(window_s))},
            )

    return _dep
