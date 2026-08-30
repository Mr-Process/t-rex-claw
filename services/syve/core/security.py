"""Authentication and abuse controls for the Syve API."""

from __future__ import annotations

import asyncio
import hmac
import time
from collections import defaultdict, deque
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from core.config import get_settings

bearer_scheme = HTTPBearer(auto_error=False)


class SlidingWindowRateLimiter:
    """A small dependency-free limiter for a single Syve service instance."""

    def __init__(self, requests_per_minute: int) -> None:
        self.requests_per_minute = requests_per_minute
        self._windows: dict[str, deque[float]] = defaultdict(deque)
        self._lock = asyncio.Lock()

    async def check(self, key: str) -> None:
        now = time.monotonic()
        threshold = now - 60
        async with self._lock:
            window = self._windows[key]
            while window and window[0] <= threshold:
                window.popleft()
            if len(window) >= self.requests_per_minute:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="rate limit exceeded; retry in one minute",
                    headers={"Retry-After": "60"},
                )
            window.append(now)


settings = get_settings()
rate_limiter = SlidingWindowRateLimiter(settings.rate_limit_per_minute)


def _request_key(request: Request) -> str:
    # The service is intended to be reachable through Traefik only; direct ports
    # bind to localhost in production. Consequently, the peer address is safer
    # than blindly trusting client-supplied forwarding headers.
    return request.client.host if request.client else "unknown"


async def enforce_rate_limit(request: Request) -> None:
    """Apply a predictable request budget before invoking an expensive local model."""

    await rate_limiter.check(_request_key(request))


async def require_api_key(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> None:
    """Require a bearer key whenever a key is configured or production is selected."""

    configured_key = settings.api_key
    if not configured_key and settings.environment != "production":
        return

    supplied_key = (
        credentials.credentials if credentials else request.headers.get("X-API-Key")
    )
    if not supplied_key or not hmac.compare_digest(supplied_key, configured_key or ""):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="valid API authentication is required",
            headers={"WWW-Authenticate": "Bearer"},
        )
