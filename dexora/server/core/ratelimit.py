"""In-memory sliding window rate limiter. Bounded key count, deque for O(1) popleft.

A key that was accepted before has its own budget, so that one team cannot use up the requests of
others behind the same proxy. Everything else, also an unknown key, counts against its address.
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections import deque

from fastapi import Request, Response
from fastapi.responses import JSONResponse

from dexora.server.core.auth import SESSION_COOKIE

log = logging.getLogger(__name__)


class RateLimiter:
    __slots__ = (
        "_rpm",
        "_window",
        "_hits",
        "_max_keys",
        "_ingest_rpm",
        "_trust_proxy",
        "_ip_header",
        "_known",
    )

    def __init__(
        self,
        requests_per_minute: int = 120,
        max_keys: int = 10000,
        ingest_per_minute: int | None = None,
        trust_proxy: bool = False,
        ip_header: str = "",
    ) -> None:
        self._rpm = requests_per_minute
        self._ingest_rpm = ingest_per_minute or requests_per_minute
        self._trust_proxy = trust_proxy
        self._ip_header = ip_header
        self._window = 60.0
        self._hits: dict[str, deque[float]] = {}
        self._max_keys = max_keys
        self._known: set[str] = set()  # budgets of accepted keys

    def _client_key(self, request: Request) -> str:
        if self._ip_header and (address := request.headers.get(self._ip_header)):
            return address.strip()
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded and self._trust_proxy:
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
        oldest_key = min(
            self._hits, key=lambda k: self._hits[k][0] if self._hits[k] else float("inf")
        )
        del self._hits[oldest_key]

    async def __call__(self, request: Request, call_next) -> Response:
        path = request.url.path
        if not path.startswith("/api/") or path in ("/api/v1/health", "/api/v1/live"):
            return await call_next(request)

        ingest = path == "/api/v1/traces/ingest"
        limit = self._ingest_rpm if ingest else self._rpm
        client = self._client_key(request)
        api_key = request.headers.get("x-api-key") or request.cookies.get(SESSION_COOKIE, "")
        own = f"{client}|{hashlib.sha256(api_key.encode()).hexdigest()[:16]}" if api_key else ""
        key = (own if own in self._known else client) + ("|ingest" if ingest else "")
        now = time.monotonic()
        self._prune(key, now)

        hits = self._hits.get(key)
        if hits and len(hits) >= limit:
            retry_after = int(self._window - (now - hits[0])) + 1
            log.warning(
                "rate limited: client=%s path=%s retry_after=%ds",
                key,
                request.url.path,
                retry_after,
            )
            return JSONResponse(
                status_code=429,
                content={
                    "error": {
                        "code": "RATE_LIMITED",
                        "message": "Too many requests from this network or key. "
                        f"Try again in {retry_after} seconds.",
                        "detail": {"retry_after": retry_after},
                    }
                },
                headers={"Retry-After": str(retry_after)},
            )

        if key not in self._hits:
            self._evict_oldest()
            self._hits[key] = deque()
        self._hits[key].append(now)

        response = await call_next(request)
        if own and getattr(request.state, "key_accepted", False):
            if len(self._known) >= self._max_keys:
                self._known.clear()
            self._known.add(own)
        elif response.status_code == 401:
            self._known.discard(own)
        remaining = limit - len(self._hits.get(key, []))
        response.headers["X-RateLimit-Limit"] = str(limit)
        response.headers["X-RateLimit-Remaining"] = str(max(0, remaining))
        return response
