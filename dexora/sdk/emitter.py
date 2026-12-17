"""Trace emitters: HTTP and Redis. Strategy pattern, orjson for speed."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Any

import orjson

log = logging.getLogger(__name__)


class Emitter(ABC):
    @abstractmethod
    async def emit(self, payload: dict[str, Any]) -> bool: ...
    @abstractmethod
    async def emit_batch(self, payloads: list[dict[str, Any]]) -> int: ...
    @abstractmethod
    async def close(self) -> None: ...


class HttpEmitter(Emitter):
    __slots__ = ("_url", "_timeout", "_client", "_api_key")

    def __init__(self, endpoint: str, timeout: float = 5.0, api_key: str | None = None) -> None:
        self._url = endpoint.rstrip("/") + "/api/v1/traces/ingest"
        self._timeout = timeout
        self._client: Any = None
        self._api_key = api_key

    async def _client_or_init(self) -> Any:
        if self._client is None:
            import httpx
            self._client = httpx.AsyncClient(timeout=self._timeout)
        return self._client

    async def emit(self, payload: dict[str, Any]) -> bool:
        try:
            c = await self._client_or_init()
            headers: dict[str, str] = {"content-type": "application/json"}
            if self._api_key:
                headers["X-API-Key"] = self._api_key
            r = await c.post(self._url, content=orjson.dumps(payload, default=str), headers=headers)
            ok = r.status_code == 201
            if not ok:
                log.debug("http emit failed: status=%d trace=%s", r.status_code, payload.get("id", "?"))
            return ok
        except Exception as exc:
            log.debug("http emit error: %s", exc)
            return False

    async def emit_batch(self, payloads: list[dict[str, Any]]) -> int:
        sent = 0
        for p in payloads:
            if await self.emit(p):
                sent += 1
        return sent

    async def close(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None


class RedisEmitter(Emitter):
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
        sent = 0
        for p in payloads:
            if await self.emit(p):
                sent += 1
        return sent

    async def close(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None
