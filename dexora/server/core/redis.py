"""Redis wrapper: cache, pub/sub, dead-letter. Uses orjson for speed."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import orjson
import redis.asyncio as aioredis

from dexora.server.core.config import Settings

log = logging.getLogger(__name__)

# Longer than the longest blocking read: redis-py 8 otherwise gives up on it after 5 seconds.
SOCKET_TIMEOUT = 35.0
STREAM_MAX_LENGTH = 10_000  # old entries are trimmed, so the free tier cannot fill up


def attribution_key(tenant_id: str, span_id: object) -> str:
    return f"attribution:{tenant_id}:{span_id}"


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
        options: dict[str, Any] = {"decode_responses": True, "socket_timeout": SOCKET_TIMEOUT}
        for attempt in range(retries + 1):
            client = aioredis.from_url(self._settings.redis_url, **options)
            try:
                try:
                    await client.ping()
                except aioredis.RedisError as exc:
                    # Upstash shows the address and the password apart, so they arrive apart.
                    password = self._settings.redis_password
                    if not password or "authentication required" not in str(exc).lower():
                        raise
                    await client.aclose()
                    options["password"] = password
                    client = aioredis.from_url(self._settings.redis_url, **options)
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

    # --- streams: a durable queue with acknowledgement (ADR-063) ---

    async def xadd(self, stream: str, data: dict) -> str:
        """Append to a stream. Raises, so the caller can use another route."""
        fields: dict[Any, Any] = {"data": orjson.dumps(data, default=str).decode()}
        return str(
            await self.client.xadd(stream, fields, maxlen=STREAM_MAX_LENGTH, approximate=True)
        )

    async def ensure_group(self, stream: str, group: str) -> None:
        try:
            await self.client.xgroup_create(stream, group, id="0", mkstream=True)
        except aioredis.ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    async def xreadgroup(
        self, stream: str, group: str, consumer: str, count: int = 10, block_ms: int = 5000
    ) -> list[tuple[str, dict]]:
        resp: Any = await self.client.xreadgroup(
            group, consumer, {stream: ">"}, count=count, block=block_ms
        )
        return [entry for _, messages in resp or [] for entry in messages]

    async def xack(self, stream: str, group: str, entry_id: str) -> None:
        await self.client.xack(stream, group, entry_id)

    async def xautoclaim(
        self, stream: str, group: str, consumer: str, min_idle_ms: int, count: int = 10
    ) -> list[tuple[str, dict]]:
        """Take over entries another consumer read but did not finish."""
        reply: Any = await self.client.xautoclaim(
            stream, group, consumer, min_idle_time=min_idle_ms, count=count
        )
        return [(entry_id, fields) for entry_id, fields in reply[1] if fields]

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
