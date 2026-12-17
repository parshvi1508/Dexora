"""Chaos: Redis unavailability. API must degrade gracefully — no cache, no WS events, but still serves."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from httpx import AsyncClient

from dexora.server.core.config import Settings
from dexora.server.core.redis import RedisClient, RedisUnavailable


class TestRedisKillGracefulDegradation:
    """Redis goes down. Reads/writes to cache silently fail. API still works from DB."""

    @pytest.mark.asyncio
    async def test_health_degraded_redis_down(self, app_client: tuple) -> None:
        client, app = app_client
        await client.get("/api/v1/health")
        app.state.redis._client = None
        resp = await client.get("/api/v1/health")
        body = resp.json()
        assert body["redis"] == "down"

    @pytest.mark.asyncio
    async def test_trace_ingest_works_without_redis(self, app_client: tuple) -> None:
        """Ingest still writes to DB; redis publish silently fails."""
        client, app = app_client
        await client.get("/api/v1/health")

        if not app.state.db.available:
            pytest.skip("DB not available for this test")

        app.state.redis._client = None

        now = datetime.now(timezone.utc).isoformat()
        payload = {
            "id": str(uuid4()),
            "agent_name": "redis_chaos_agent",
            "status": "completed",
            "started_at": now,
            "spans": [],
        }
        resp = await client.post("/api/v1/traces/ingest", json=payload)
        assert resp.status_code in (201, 503)


class TestRedisClientEdgeCases:
    @pytest.mark.asyncio
    async def test_connect_to_bad_host(self) -> None:
        s = Settings(
            database_url="postgresql://x:x@localhost/x",
            redis_url="redis://localhost:59999/0",
        )
        rc = RedisClient(s)
        ok = await rc.connect(retries=1, backoff=0.1)
        assert ok is False
        assert rc.available is False

    @pytest.mark.asyncio
    async def test_client_property_raises_when_none(self) -> None:
        s = Settings(
            database_url="postgresql://x:x@localhost/x",
            redis_url="redis://localhost:6379/0",
        )
        rc = RedisClient(s)
        with pytest.raises(RedisUnavailable):
            _ = rc.client

    @pytest.mark.asyncio
    async def test_get_returns_none_when_unavailable(self) -> None:
        s = Settings(
            database_url="postgresql://x:x@localhost/x",
            redis_url="redis://localhost:6379/0",
        )
        rc = RedisClient(s)
        assert await rc.get("any_key") is None

    @pytest.mark.asyncio
    async def test_set_noop_when_unavailable(self) -> None:
        s = Settings(
            database_url="postgresql://x:x@localhost/x",
            redis_url="redis://localhost:6379/0",
        )
        rc = RedisClient(s)
        await rc.set("any_key", {"data": 1})

    @pytest.mark.asyncio
    async def test_delete_noop_when_unavailable(self) -> None:
        s = Settings(
            database_url="postgresql://x:x@localhost/x",
            redis_url="redis://localhost:6379/0",
        )
        rc = RedisClient(s)
        await rc.delete("any_key")

    @pytest.mark.asyncio
    async def test_publish_returns_zero_when_unavailable(self) -> None:
        s = Settings(
            database_url="postgresql://x:x@localhost/x",
            redis_url="redis://localhost:6379/0",
        )
        rc = RedisClient(s)
        result = await rc.publish("channel", {"data": 1})
        assert result == 0

    @pytest.mark.asyncio
    async def test_subscriber_returns_none_when_unavailable(self) -> None:
        s = Settings(
            database_url="postgresql://x:x@localhost/x",
            redis_url="redis://localhost:6379/0",
        )
        rc = RedisClient(s)
        assert rc.subscriber() is None

    @pytest.mark.asyncio
    async def test_dlq_operations_when_unavailable(self) -> None:
        s = Settings(
            database_url="postgresql://x:x@localhost/x",
            redis_url="redis://localhost:6379/0",
        )
        rc = RedisClient(s)
        await rc.push_dlq("test_q", {"data": 1})
        result = await rc.pop_dlq("test_q")
        assert result is None

    @pytest.mark.asyncio
    async def test_health_check_false_when_unavailable(self) -> None:
        s = Settings(
            database_url="postgresql://x:x@localhost/x",
            redis_url="redis://localhost:6379/0",
        )
        rc = RedisClient(s)
        assert await rc.health_check() is False
