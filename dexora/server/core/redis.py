"""Redis wrapper: cache, pub/sub, dead-letter. Uses orjson for speed."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import orjson
import redis.asyncio as aioredis

from dexora.server.core.config import Settings

log = logging.getLogger(__name__)


class RedisUnavailable(Exception):
    """Raised when Redis client not connected and operation attempted."""


class RedisClient:
    __slots__ = ("_settings", "_client")

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: aioredis.Redis | None = None

    @property
    def enabled(self) -> bool:
        """False when REDIS_URL is empty: running without Redis is then the intended setup."""
        return bool(self._settings.redis_url)

    @property
    def available(self) -> bool:
        return self._client is not None

    @property
    def client(self) -> aioredis.Redis:
        if self._client is None:
            raise RedisUnavailable("Redis not connected")
        return self._client

    async def connect(self, retries: int = 3, backoff: float = 1.0) -> bool:
        if not self.enabled:
            return False
        for attempt in range(retries + 1):
            client = aioredis.from_url(self._settings.redis_url, decode_responses=True)
            try:
                await client.ping()
                self._client = client  # only now: `available` must mean it answered
                log.info("redis connected")
                return True
            except Exception as exc:
                await client.aclose()
                if attempt < retries:
                    wait = backoff * (2**attempt)
                    log.warning(
                        "redis connect attempt %d/%d failed: %s (retry in %.1fs)",
                        attempt + 1,
                        retries + 1,
                        exc,
                        wait,
                    )
                    await asyncio.sleep(wait)
                else:
                    log.error("redis connect failed after %d attempts: %s", retries + 1, exc)
        return False

    async def disconnect(self) -> None:
        if self._client:
            log.info("redis disconnecting")
            await self._client.aclose()
            self._client = None

    async def health_check(self) -> bool:
        if not self.available:
            return False
        try:
            return await self.client.ping()
        except Exception:
            return False

    async def get(self, key: str) -> Any | None:
        if not self.available:
            return None
        try:
            raw = await self.client.get(key)
            return orjson.loads(raw) if raw else None
        except Exception:
            log.debug("redis get failed for key %s", key)
            return None

    async def set(self, key: str, value: Any, ttl: int = 60) -> None:
        if not self.available:
            return
        try:
            await self.client.setex(key, ttl, orjson.dumps(value, default=str).decode())
        except Exception:
            log.debug("redis set failed for key %s", key)

    async def delete(self, key: str) -> None:
        if not self.available:
            return
        try:
            await self.client.delete(key)
        except Exception:
            log.debug("redis delete failed for key %s", key)

    async def publish(self, channel: str, data: dict) -> int:
        if not self.available:
            return 0
        return await self.client.publish(channel, orjson.dumps(data, default=str).decode())

    def subscriber(self) -> aioredis.client.PubSub | None:
        if not self.available:
            return None
        return self.client.pubsub()

    async def push_dlq(self, queue: str, data: dict) -> None:
        if not self.available:
            return
        try:
            await self.client.rpush(queue, orjson.dumps(data, default=str).decode())
        except Exception:
            log.debug("redis push_dlq failed for queue %s", queue)

    async def pop_dlq(self, queue: str) -> dict | None:
        if not self.available:
            return None
        try:
            raw = await self.client.lpop(queue)
            return orjson.loads(raw) if isinstance(raw, (str, bytes)) else None
        except Exception:
            log.debug("redis pop_dlq failed for queue %s", queue)
            return None
