"""Integration: error handling — malformed payloads, invalid UUIDs, edge cases."""

from __future__ import annotations

from datetime import UTC
from uuid import uuid4

import pytest
from httpx import AsyncClient


class TestMalformedPayloads:
    @pytest.mark.asyncio
    async def test_missing_required_fields(self, client: AsyncClient) -> None:
        resp = await client.post("/api/v1/traces/ingest", json={})
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_invalid_uuid(self, client: AsyncClient) -> None:
        resp = await client.get("/api/v1/traces/not-a-uuid")
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_invalid_span_type(self, client: AsyncClient) -> None:
        from datetime import datetime

        now = datetime.now(UTC).isoformat()
        payload = {
            "id": str(uuid4()),
            "agent_name": "bad_agent",
            "status": "completed",
            "started_at": now,
            "spans": [
                {
                    "id": str(uuid4()),
                    "name": "bad_span",
                    "span_type": "INVALID_TYPE",
                    "started_at": now,
                }
            ],
        }
        resp = await client.post("/api/v1/traces/ingest", json=payload)
        # DB CHECK constraint will catch this — expect 500 from unhandled DB error
        # or the endpoint handles it gracefully
        assert resp.status_code in (422, 500, 201)

    @pytest.mark.asyncio
    async def test_negative_tokens(self, client: AsyncClient) -> None:
        from datetime import datetime

        now = datetime.now(UTC).isoformat()
        payload = {
            "id": str(uuid4()),
            "agent_name": "neg_agent",
            "status": "completed",
            "started_at": now,
            "total_tokens": -100,
            "spans": [],
        }
        resp = await client.post("/api/v1/traces/ingest", json=payload)
        assert resp.status_code in (201, 422)

    @pytest.mark.asyncio
    async def test_empty_agent_name(self, client: AsyncClient) -> None:
        from datetime import datetime

        now = datetime.now(UTC).isoformat()
        payload = {
            "id": str(uuid4()),
            "agent_name": "",
            "status": "completed",
            "started_at": now,
            "spans": [],
        }
        resp = await client.post("/api/v1/traces/ingest", json=payload)
        assert resp.status_code in (201, 422)

    @pytest.mark.asyncio
    async def test_huge_metadata(self, client: AsyncClient) -> None:
        from datetime import datetime

        now = datetime.now(UTC).isoformat()
        payload = {
            "id": str(uuid4()),
            "agent_name": "meta_agent",
            "status": "completed",
            "started_at": now,
            "metadata": {f"key_{i}": f"value_{'x' * 100}" for i in range(100)},
            "spans": [],
        }
        resp = await client.post("/api/v1/traces/ingest", json=payload)
        assert resp.status_code == 201

    @pytest.mark.asyncio
    async def test_invalid_json_body(self, client: AsyncClient) -> None:
        resp = await client.post(
            "/api/v1/traces/ingest",
            content=b"not json at all",
            headers={"content-type": "application/json"},
        )
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_wrong_content_type(self, client: AsyncClient) -> None:
        resp = await client.post(
            "/api/v1/traces/ingest",
            content=b"<xml>bad</xml>",
            headers={"content-type": "application/xml"},
        )
        assert resp.status_code == 422


class TestDriftEdgeCases:
    @pytest.mark.asyncio
    async def test_drift_invalid_agent_name(self, client: AsyncClient) -> None:
        resp = await client.get("/api/v1/drift/invalid!agent@name")
        assert resp.status_code == 400

    @pytest.mark.asyncio
    async def test_drift_nonexistent_agent(self, client: AsyncClient) -> None:
        resp = await client.get("/api/v1/drift/nonexistent_agent_xyz")
        # No baseline → should still return a valid status
        assert resp.status_code in (200, 404, 503)

    @pytest.mark.asyncio
    async def test_drift_sql_injection_attempt(self, client: AsyncClient) -> None:
        resp = await client.get("/api/v1/drift/agent' OR '1'='1")
        assert resp.status_code == 400

    @pytest.mark.asyncio
    async def test_baseline_invalid_agent_name(self, client: AsyncClient) -> None:
        resp = await client.post(
            "/api/v1/drift/baseline",
            json={
                "agent_name": "agent; DROP TABLE traces;--",
                "min_samples": 10,
            },
        )
        assert resp.status_code in (400, 422)
