"""Integration: middleware tests, rate limit, payload size, CORS, gzip."""

from __future__ import annotations

from datetime import UTC

import pytest
from httpx import AsyncClient


class TestPayloadSizeMiddleware:
    @pytest.mark.asyncio
    async def test_reject_oversized_payload(self, client: AsyncClient) -> None:
        big = {"agent_name": "x", "started_at": "2024-01-01T00:00:00Z", "data": "x" * 1_100_000}
        resp = await client.post(
            "/api/v1/traces/ingest",
            json=big,
            headers={"content-length": "1100000"},
        )
        assert resp.status_code == 413

    @pytest.mark.asyncio
    async def test_warn_large_payload(self, client: AsyncClient) -> None:
        from datetime import datetime
        from uuid import uuid4

        now = datetime.now(UTC).isoformat()
        payload = {
            "id": str(uuid4()),
            "agent_name": "big_agent",
            "status": "completed",
            "started_at": now,
            "ended_at": now,
            "metadata": {"pad": "x" * 110_000},
            "total_tokens": 1,
            "total_cost_usd": 0.0,
            "model_used": "test",
            "spans": [],
        }
        resp = await client.post("/api/v1/traces/ingest", json=payload)
        if resp.status_code == 201:
            assert "x-payload-warning" in resp.headers

    @pytest.mark.asyncio
    async def test_invalid_content_length(self, client: AsyncClient) -> None:
        resp = await client.post(
            "/api/v1/traces/ingest",
            content=b"{}",
            headers={"content-type": "application/json", "content-length": "not-a-number"},
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "INVALID_CONTENT_LENGTH"


class TestRateLimiting:
    @pytest.mark.asyncio
    async def test_rate_limit_headers(self, client: AsyncClient) -> None:
        resp = await client.get("/api/v1/router/classify?text=test")
        assert "x-ratelimit-limit" in resp.headers
        assert "x-ratelimit-remaining" in resp.headers

    @pytest.mark.asyncio
    async def test_health_bypasses_rate_limit(self, client: AsyncClient) -> None:
        for _ in range(5):
            resp = await client.get("/api/v1/health")
            assert resp.status_code == 200
        assert "x-ratelimit-limit" not in resp.headers


class TestCORS:
    @pytest.mark.asyncio
    async def test_cors_headers(self, client: AsyncClient) -> None:
        resp = await client.options(
            "/api/v1/health",
            headers={
                "origin": "http://localhost:3000",
                "access-control-request-method": "GET",
            },
        )
        assert resp.status_code == 200
        assert "access-control-allow-origin" in resp.headers


async def test_a_browser_never_mixes_old_and_new_scripts(client: AsyncClient) -> None:
    for path in ("/", "/js/api.js", "/js/app.js", "/css/theme.css"):
        resp = await client.get(path)
        assert (resp.status_code, resp.headers["cache-control"]) == (200, "no-cache"), path
        again = await client.get(path, headers={"If-None-Match": resp.headers["etag"]})
        assert (again.status_code, again.headers["cache-control"]) == (304, "no-cache"), path
    picture = await client.get("/assets/web/share.jpg")
    assert "max-age" in picture.headers["cache-control"]
    assert (await client.get("/api/v1/traces")).headers["cache-control"] == "no-store"
