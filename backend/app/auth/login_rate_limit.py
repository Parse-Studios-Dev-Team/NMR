"""In-memory sliding-window throttle for POST /api/auth/login."""

from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, status

WINDOW_SECONDS = 60
DEFAULT_MAX_ATTEMPTS = 10

_lock = threading.Lock()
_hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)


def reset_login_rate_limit() -> None:
    """Clear recorded attempts. Tests call this so suites do not leak throttle state."""
    with _lock:
        _hits.clear()


def login_rate_limit_max() -> int:
    raw = (os.environ.get("NMR_LOGIN_RATE_LIMIT_MAX") or str(DEFAULT_MAX_ATTEMPTS)).strip()
    try:
        return int(raw)
    except ValueError:
        return DEFAULT_MAX_ATTEMPTS


def _client_ip(request: Request) -> str:
    if request.client is not None and request.client.host:
        return request.client.host
    return "unknown"


def check_login_rate_limit(request: Request, username: str) -> None:
    """Record this attempt, or raise 429 when the window is already full."""
    limit = login_rate_limit_max()
    if limit <= 0:
        return
    key = (_client_ip(request), (username or "").strip().lower())
    now = time.monotonic()
    with _lock:
        bucket = _hits[key]
        cutoff = now - WINDOW_SECONDS
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            retry_after = max(1, int(WINDOW_SECONDS - (now - bucket[0])) + 1)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many login attempts",
                headers={"Retry-After": str(retry_after)},
            )
        bucket.append(now)
