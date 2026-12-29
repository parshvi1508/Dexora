"""Internal self-observability: ingestion meter + aggregated endpoint."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from dexora.server.core.selfmetrics import IngestionMeter


class TestIngestionMeter:
    def test_empty_meter(self) -> None:
        meter = IngestionMeter(window_seconds=60)
        snap = meter.snapshot()
        assert snap["traces_in_window"] == 0
        assert snap["spans_in_window"] == 0
        assert snap["total_traces_since_start"] == 0

    def test_records_accumulate(self) -> None:
        meter = IngestionMeter(window_seconds=60)
        meter.record(span_count=3)
        meter.record(span_count=5)
        snap = meter.snapshot()
        assert snap["traces_in_window"] == 2
        assert snap["spans_in_window"] == 8
        assert snap["total_traces_since_start"] == 2
        assert snap["total_spans_since_start"] == 8
        assert snap["traces_per_minute"] > 0

    def test_old_events_evicted_outside_window(self) -> None:
        meter = IngestionMeter(window_seconds=0.05)
        meter.record(span_count=1)
        import time

        time.sleep(0.1)
        meter.record(span_count=1)
        snap = meter.snapshot()
        # the first event aged out of the window, but the lifetime total still counts it
        assert snap["traces_in_window"] == 1
        assert snap["total_traces_since_start"] == 2


class TestObservabilityEndpoint:
    @pytest.mark.asyncio
    async def test_observability_endpoint_shape(self) -> None:
        from dexora.server.api.observability import router
        from dexora.server.core.auth import require_operator

        app = FastAPI()
        app.include_router(router, prefix="/api/v1")
        app.dependency_overrides[require_operator] = lambda: None

        db = MagicMock()
        db.available = True
        db.pool_stats.return_value = {"size": 5, "min_size": 2, "max_size": 10, "idle": 3}

        redis = AsyncMock()
        redis.available = False

        task_runner = MagicMock()
        task_runner.active_count = 0

        app.state.db = db
        app.state.redis = redis
        app.state.task_runner = task_runner

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/api/v1/observability")

        assert resp.status_code == 200
        body = resp.json()
        assert body["db_connected"] is True
        assert body["db_pool"] == {"size": 5, "min_size": 2, "max_size": 10, "idle": 3}
        assert body["redis_connected"] is False
        assert body["dlq_depth"] is None  # redis unavailable
        assert "ingestion" in body
        assert "traces_per_minute" in body["ingestion"]
        assert "request_latency" in body

    @pytest.mark.asyncio
    async def test_dlq_depth_reads_redis_when_available(self) -> None:
        from dexora.server.api.observability import router
        from dexora.server.core.auth import require_operator

        app = FastAPI()
        app.include_router(router, prefix="/api/v1")
        app.dependency_overrides[require_operator] = lambda: None

        db = MagicMock()
        db.available = False
        db.pool_stats.return_value = None

        redis = AsyncMock()
        redis.available = True
        redis.client.llen.return_value = 7

        task_runner = MagicMock()
        task_runner.active_count = 1

        app.state.db = db
        app.state.redis = redis
        app.state.task_runner = task_runner

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/api/v1/observability")

        assert resp.status_code == 200
        body = resp.json()
        assert body["dlq_depth"] == 7
        assert body["db_pool"] is None
        assert body["active_background_tasks"] == 1
