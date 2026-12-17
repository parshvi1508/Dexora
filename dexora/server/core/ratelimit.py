"""In-memory sliding window rate limiter. Bounded key count, deque for O(1) popleft."""

from __future__ import annotations

import logging
import time
from collections import deque

from fastapi import Request, Response
from fastapi.responses import JSONResponse

log = logging.getLogger(__name__)


class RateLimiter:
    __slots__ = ("_rpm", "_window", "_hits", "_max_keys")

    def __init__(self, requests_per_minute: int = 120, max_keys: int = 10000) -> None:
        self._rpm = requests_per_minute
        self._window = 60.0
        self._hits: dict[str, deque[float]] = {}
        self._max_keys = max_keys

    def _client_key(self, request: Request) -> str:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    def _prune(self, key: str, now: float) -> None:
        hits = self._hits.get(key)
        if not hits:
            return
        cutoff = now - self._window
        while hits and hits[0] < cutoff:
            hits.popleft()
        if not hits:
            del self._hits[key]

    def _evict_oldest(self) -> None:
        if len(self._hits) <= self._max_keys:
            return
        oldest_key = min(self._hits, key=lambda k: self._hits[k][0] if self._hits[k] else float("inf"))
        del self._hits[oldest_key]

    async def __call__(self, request: Request, call_next) -> Response:
        if request.url.path in ("/api/v1/health",):
            return await call_next(request)

        key = self._client_key(request)
        now = time.monotonic()
        self._prune(key, now)

        hits = self._hits.get(key)
        if hits and len(hits) >= self._rpm:
            retry_after = int(self._window - (now - hits[0])) + 1
            log.warning("rate limited: client=%s path=%s retry_after=%ds", key, request.url.path, retry_after)
            return JSONResponse(
                status_code=429,
                content={"error": {"code": "RATE_LIMITED", "message": "too many requests", "detail": {"retry_after": retry_after}}},
                headers={"Retry-After": str(retry_after)},
            )

        if key not in self._hits:
            self._evict_oldest()
            self._hits[key] = deque()
        self._hits[key].append(now)

        response = await call_next(request)
        remaining = self._rpm - len(self._hits.get(key, []))
        response.headers["X-RateLimit-Limit"] = str(self._rpm)
        response.headers["X-RateLimit-Remaining"] = str(max(0, remaining))
        return response
