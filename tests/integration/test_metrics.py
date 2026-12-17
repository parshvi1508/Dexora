"""Integration: metrics endpoint."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


class TestMetrics:
    @pytest.mark.asyncio
    async def test_metrics_endpoint(self, client: AsyncClient) -> None:
        await client.get("/api/v1/health")
        await client.get("/api/v1/health")

        resp = await client.get("/api/v1/metrics")
        assert resp.status_code == 200
        body = resp.json()
        assert isinstance(body, dict)

    @pytest.mark.asyncio
    async def test_metrics_structure(self, client: AsyncClient) -> None:
        await client.get("/api/v1/router/classify?text=test")

        resp = await client.get("/api/v1/metrics")
        body = resp.json()
        for path, stats in body.items():
            assert "count" in stats
            assert "p50_ms" in stats
            assert "p99_ms" in stats
            assert "avg_ms" in stats
