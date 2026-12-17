"""Chaos: simulate DB unavailability. API must return 503, never crash."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from dexora.server.core.config import Settings
from dexora.server.core.db import DatabasePool, DatabaseUnavailable


class TestDBKillRecovery:
    """Simulate DB going down mid-request. API must degrade, not crash."""

    @pytest.mark.asyncio
    async def test_health_reports_degraded_when_db_down(self, app_client: tuple) -> None:
        client, app = app_client
        # First request triggers lifespan
        await client.get("/api/v1/health")
        # Now kill DB
        app.state.db._pool = None
        resp = await client.get("/api/v1/health")
        assert resp.status_code == 503
        body = resp.json()
        assert body["status"] == "degraded"
        assert body["database"] == "down"

    @pytest.mark.asyncio
    async def test_trace_ingest_503_when_db_down(self, app_client: tuple) -> None:
        client, app = app_client
        from datetime import datetime, timezone
        from uuid import uuid4

        await client.get("/api/v1/health")
        app.state.db._pool = None

        now = datetime.now(timezone.utc).isoformat()
        payload = {
            "id": str(uuid4()),
            "agent_name": "chaos_agent",
            "status": "completed",
            "started_at": now,
            "spans": [],
        }
        resp = await client.post("/api/v1/traces/ingest", json=payload)
        assert resp.status_code == 503

    @pytest.mark.asyncio
    async def test_trace_query_503_when_db_down(self, app_client: tuple) -> None:
        client, app = app_client
        await client.get("/api/v1/health")
        app.state.db._pool = None
        await app.state.redis.client.flushdb()
        resp = await client.get("/api/v1/traces?limit=10")
        assert resp.status_code == 503

    @pytest.mark.asyncio
    async def test_attribution_503_when_db_down(self, app_client: tuple) -> None:
        client, app = app_client
        from uuid import uuid4
        await client.get("/api/v1/health")
        app.state.db._pool = None
        resp = await client.get(f"/api/v1/spans/{uuid4()}/attribution")
        assert resp.status_code == 503

    @pytest.mark.asyncio
    async def test_drift_503_when_db_down(self, app_client: tuple) -> None:
        client, app = app_client
        await client.get("/api/v1/health")
        app.state.db._pool = None
        resp = await client.get("/api/v1/drift/test_agent")
        assert resp.status_code == 503


class TestDBPoolExhaustion:
    """Pool saturated → requests queue or timeout, never crash."""

    @pytest.mark.asyncio
    async def test_db_connect_retry_logic(self) -> None:
        s = Settings(
            database_url="postgresql://nope:nope@localhost:59999/nope",
            redis_url="redis://localhost:6379/0",
        )
        pool = DatabasePool(s)
        ok = await pool.connect(retries=1, backoff=0.1)
        assert ok is False
        assert pool.available is False

    @pytest.mark.asyncio
    async def test_db_pool_property_raises_when_none(self) -> None:
        s = Settings(
            database_url="postgresql://x:x@localhost/x",
            redis_url="redis://localhost:6379/0",
        )
        pool = DatabasePool(s)
        with pytest.raises(DatabaseUnavailable):
            _ = pool.pool

    @pytest.mark.asyncio
    async def test_health_check_returns_false_when_no_pool(self) -> None:
        s = Settings(
            database_url="postgresql://x:x@localhost/x",
            redis_url="redis://localhost:6379/0",
        )
        pool = DatabasePool(s)
        assert await pool.health_check() is False
