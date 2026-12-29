"""Trace emitters: HTTP and Redis. Strategy pattern, orjson for speed."""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any

import orjson

log = logging.getLogger(__name__)


@dataclass(slots=True)
class Delivery:
    """Outcome of sending one trace."""

    ok: bool
    retryable: bool = True
    retry_after: float | None = None
    status: int | None = None
    reason: str = ""


class Emitter(ABC):
    """Custom transport. The client calls it from its own thread and event loop."""

    @abstractmethod
    async def emit(self, payload: dict[str, Any]) -> bool: ...
    @abstractmethod
    async def emit_batch(self, payloads: list[dict[str, Any]]) -> int: ...
    @abstractmethod
    async def close(self) -> None: ...


class HttpEmitter(Emitter):
    __slots__ = ("_url", "_timeout", "_client", "_sync_client", "_api_key")

    def __init__(self, endpoint: str, timeout: float = 5.0, api_key: str | None = None) -> None:
        self._url = endpoint.rstrip("/") + "/api/v1/traces/ingest"
        self._timeout = timeout
        self._client: Any = None
        self._sync_client: Any = None
        self._api_key = api_key

    def _request(self, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {"content-type": "application/json"}
        if self._api_key:
            headers["X-API-Key"] = self._api_key
        return {"content": orjson.dumps(payload, default=str), "headers": headers}

    def connect(self) -> Any:
        """The blocking client. Importing httpx and loading CA certificates takes a second."""
        if self._sync_client is None:
            import httpx

            self._sync_client = httpx.Client(timeout=self._timeout)
        return self._sync_client

    def send(self, payload: dict[str, Any]) -> Delivery:
        """Blocking send, used by the client's delivery thread."""
        try:
            request = self._request(payload)
        except Exception as exc:
            return Delivery(False, retryable=False, reason=f"cannot encode trace: {exc}")
        try:
            return _classify(self.connect().post(self._url, **request))
        except Exception as exc:
            return Delivery(False, reason=f"{type(exc).__name__}: {exc}")

    async def emit(self, payload: dict[str, Any]) -> bool:
        try:
            if self._client is None:
                import httpx

                self._client = httpx.AsyncClient(timeout=self._timeout)
            r = await self._client.post(self._url, **self._request(payload))
            ok = 200 <= r.status_code < 300
            if not ok:
                log.debug("http emit failed: %d trace=%s", r.status_code, payload.get("id", "?"))
            return ok
        except Exception as exc:
            log.debug("http emit error: %s", exc)
            return False

    async def emit_batch(self, payloads: list[dict[str, Any]]) -> int:
        return sum([await self.emit(p) for p in payloads])

    async def close(self) -> None:
        sync_client, self._sync_client = self._sync_client, None
        if sync_client:
            sync_client.close()
        client, self._client = self._client, None
        if client:
            await client.aclose()


def _classify(r: Any) -> Delivery:
    code = r.status_code
    if 200 <= code < 300:
        return Delivery(True, status=code)
    if 300 <= code < 400:
        reason = f"redirected to {r.headers.get('location', '?')}, check the endpoint"
    else:
        reason = _server_message(r)
    return Delivery(
        False,
        retryable=code in (408, 429) or code >= 500,
        retry_after=_retry_after(r.headers.get("retry-after")),
        status=code,
        reason=reason,
    )


def _server_message(r: Any) -> str:
    try:
        body = r.json()
        err = body.get("error", body.get("detail", body))
        msg = err.get("message", err) if isinstance(err, dict) else err
        return str(msg)[:300]
    except Exception:
        return r.text[:300]


def _retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
    except (TypeError, ValueError):
        return None


class RedisEmitter(Emitter):
    """Publishes traces on a Redis channel for a consumer of your own.

    The Dexora server does not store them: Redis has no API key, so it cannot tell whose trace
    it is. Use HttpEmitter to see traces in Dexora.
    """

    __slots__ = ("_url", "_ch", "_client")

    def __init__(self, redis_url: str, channel: str = "trace:new") -> None:
        self._url = redis_url
        self._ch = channel
        self._client: Any = None

    async def _client_or_init(self) -> Any:
        if self._client is None:
            import redis.asyncio as aioredis

            self._client = aioredis.from_url(self._url, decode_responses=True)
        return self._client

    async def emit(self, payload: dict[str, Any]) -> bool:
        try:
            c = await self._client_or_init()
            await c.publish(self._ch, orjson.dumps(payload, default=str).decode())
            return True
        except Exception as exc:
            log.debug("redis emit error: %s", exc)
            return False

    async def emit_batch(self, payloads: list[dict[str, Any]]) -> int:
        return sum([await self.emit(p) for p in payloads])

    async def close(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None
