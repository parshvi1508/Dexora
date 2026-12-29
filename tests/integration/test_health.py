"""Integration: health endpoint + degraded mode."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


class TestHealthEndpoint:
    @pytest.mark.asyncio
    async def test_healthy_all_services_up(self, client: AsyncClient, needs_redis: None) -> None:
        resp = await client.get("/api/v1/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "healthy"
        assert body["database"] == "up"
        assert body["redis"] == "up"

    @pytest.mark.asyncio
    async def test_healthy_enough_without_redis(self, client: AsyncClient, app) -> None:
        app.state.redis._client = None
        resp = await client.get("/api/v1/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "degraded"

    @pytest.mark.asyncio
    async def test_health_returns_active_tasks(self, client: AsyncClient) -> None:
        resp = await client.get("/api/v1/health")
        body = resp.json()
        assert "active_tasks" in body
        assert isinstance(body["active_tasks"], int)

    @pytest.mark.asyncio
    async def test_health_has_request_id(self, client: AsyncClient) -> None:
        resp = await client.get("/api/v1/health")
        assert "x-request-id" in resp.headers

    @pytest.mark.asyncio
    async def test_health_custom_request_id(self, client: AsyncClient) -> None:
        resp = await client.get("/api/v1/health", headers={"x-request-id": "test-123"})
        assert resp.headers["x-request-id"] == "test-123"
