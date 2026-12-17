"""Integration: router/classify endpoint."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


class TestRouterClassify:
    @pytest.mark.asyncio
    async def test_classify_simple_text(self, client: AsyncClient) -> None:
        resp = await client.get("/api/v1/router/classify?text=hello+world")
        assert resp.status_code == 200
        body = resp.json()
        assert "complexity_score" in body
        assert "complexity_level" in body
        assert "recommended_model" in body
        assert body["text_length"] == 11

    @pytest.mark.asyncio
    async def test_classify_long_text(self, client: AsyncClient) -> None:
        text = "explain " * 500
        resp = await client.get(f"/api/v1/router/classify?text={text.strip()}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["complexity_score"] > 0

    @pytest.mark.asyncio
    async def test_classify_empty_text_rejected(self, client: AsyncClient) -> None:
        resp = await client.get("/api/v1/router/classify?text=")
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_classify_missing_text(self, client: AsyncClient) -> None:
        resp = await client.get("/api/v1/router/classify")
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_classify_has_timing_header(self, client: AsyncClient) -> None:
        resp = await client.get("/api/v1/router/classify?text=test")
        assert "x-response-time-ms" in resp.headers
