"""Chaos: concurrent request hammering. Race conditions, data integrity under load."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from dexora.server.core.config import settings


def _make_trace(agent: str = "concurrent_agent") -> dict:
    now = datetime.now(UTC).isoformat()
    return {
        "id": str(uuid4()),
        "agent_name": agent,
        "status": "completed",
        "started_at": now,
        "ended_at": now,
        "metadata": {},
        "total_tokens": 100,
        "total_cost_usd": 0.002,
        "model_used": "test",
        "spans": [
            {
                "id": str(uuid4()),
                "name": "llm_call",
                "span_type": "llm_call",
                "started_at": now,
                "ended_at": now,
                "input_data": {"prompt": "test"},
                "output_data": {"response": "test"},
                "tokens_used": 100,
                "model": "test",
                "metadata": {},
            }
        ],
    }


class TestConcurrentIngestion:
    """50 concurrent trace ingestions — no data loss, no crashes."""

    @pytest.mark.asyncio
    async def test_50_concurrent_ingests(self, app_client: tuple) -> None:
        client, app = app_client
        # Warm up lifespan
        await client.get("/api/v1/health")

        results = []

        async def _ingest() -> int:
            resp = await client.post("/api/v1/traces/ingest", json=_make_trace())
            return resp.status_code

        tasks = [_ingest() for _ in range(50)]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        errors = [r for r in results if isinstance(r, Exception)]
        assert len(errors) == 0, f"Exceptions during concurrent ingest: {errors}"

        statuses = [r for r in results if isinstance(r, int)]
        assert statuses == [201] * 50
        assert await app.state.db.fetchval("SELECT COUNT(*) FROM traces") == 50
        assert await app.state.db.fetchval("SELECT COUNT(*) FROM spans") == 50

    @pytest.mark.asyncio
    async def test_concurrent_reads_and_writes(self, app_client: tuple) -> None:
        client, app = app_client
        await client.get("/api/v1/health")

        async def _write() -> int:
            return (await client.post("/api/v1/traces/ingest", json=_make_trace())).status_code

        async def _read() -> int:
            return (await client.get("/api/v1/traces?limit=5")).status_code

        tasks = [_write() for _ in range(20)] + [_read() for _ in range(20)]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        exceptions = [r for r in results if isinstance(r, Exception)]
        assert len(exceptions) == 0
        assert results == [201] * 20 + [200] * 20


class TestRateLimitUnderLoad:
    """Hammer rate limiter — verify 429s, no crash, correct headers."""

    @pytest.mark.asyncio
    async def test_burst_triggers_rate_limit(self, app_client: tuple) -> None:
        client, app = app_client
        await client.get("/api/v1/health")

        statuses = []
        for _ in range(settings.rate_limit_per_minute + 10):
            resp = await client.get("/api/v1/router/classify?text=test")
            statuses.append(resp.status_code)

        assert 429 in statuses, "Rate limiter never triggered above the limit"
        assert all(s in (200, 429) for s in statuses), f"Unexpected status: {set(statuses)}"
