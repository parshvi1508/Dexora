"""Integration: trace ingest → query → detail → spans round-trip."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from httpx import AsyncClient


def _make_trace(agent: str = "integ_agent") -> dict:
    tid = str(uuid4())
    sid = str(uuid4())
    now = datetime.now(UTC).isoformat()
    return {
        "id": tid,
        "agent_name": agent,
        "status": "completed",
        "started_at": now,
        "ended_at": now,
        "metadata": {"integration_test": True},
        "total_tokens": 200,
        "total_cost_usd": 0.004,
        "model_used": "gpt-4",
        "spans": [
            {
                "id": sid,
                "name": "llm_call",
                "span_type": "llm_call",
                "started_at": now,
                "ended_at": now,
                "input_data": {"prompt": "test"},
                "output_data": {"response": "test"},
                "tokens_used": 200,
                "model": "gpt-4",
                "metadata": {},
            }
        ],
    }


class TestTraceIngest:
    @pytest.mark.asyncio
    async def test_ingest_single_trace(self, client: AsyncClient) -> None:
        payload = _make_trace()
        resp = await client.post("/api/v1/traces/ingest", json=payload)
        assert resp.status_code == 201
        body = resp.json()
        assert body["trace_id"] == payload["id"]
        assert body["spans_ingested"] == 1

    @pytest.mark.asyncio
    async def test_ingest_no_spans(self, client: AsyncClient) -> None:
        payload = _make_trace()
        payload["spans"] = []
        resp = await client.post("/api/v1/traces/ingest", json=payload)
        assert resp.status_code == 201
        assert resp.json()["spans_ingested"] == 0

    @pytest.mark.asyncio
    async def test_ingest_idempotent(self, client: AsyncClient) -> None:
        payload = _make_trace()
        resp1 = await client.post("/api/v1/traces/ingest", json=payload)
        resp2 = await client.post("/api/v1/traces/ingest", json=payload)
        assert resp1.status_code == 201
        assert resp2.status_code == 201

    @pytest.mark.asyncio
    async def test_ingest_unicode_agent_name(self, client: AsyncClient) -> None:
        payload = _make_trace(agent="agënt_ünïcödë_日本語")
        resp = await client.post("/api/v1/traces/ingest", json=payload)
        assert resp.status_code == 201

    @pytest.mark.asyncio
    async def test_ingest_multiple_spans(self, client: AsyncClient) -> None:
        payload = _make_trace()
        now = datetime.now(UTC).isoformat()
        payload["spans"].append(
            {
                "id": str(uuid4()),
                "name": "tool_call",
                "span_type": "tool_call",
                "started_at": now,
                "ended_at": now,
                "input_data": {"tool": "search"},
                "output_data": {"result": "found"},
                "tokens_used": 50,
                "model": "gpt-4",
                "metadata": {},
            }
        )
        resp = await client.post("/api/v1/traces/ingest", json=payload)
        assert resp.status_code == 201
        assert resp.json()["spans_ingested"] == 2


class TestTraceQuery:
    @pytest.mark.asyncio
    async def test_list_traces(self, client: AsyncClient) -> None:
        await client.post("/api/v1/traces/ingest", json=_make_trace("list_agent"))
        resp = await client.get("/api/v1/traces?limit=10")
        assert resp.status_code == 200
        body = resp.json()
        assert "traces" in body
        assert "total" in body
        assert isinstance(body["traces"], list)

    @pytest.mark.asyncio
    async def test_list_filter_by_agent(self, client: AsyncClient) -> None:
        unique = f"filter_agent_{uuid4().hex[:6]}"
        await client.post("/api/v1/traces/ingest", json=_make_trace(unique))
        resp = await client.get(f"/api/v1/traces?agent_name={unique}&limit=10")
        body = resp.json()
        for t in body["traces"]:
            assert t["agent_name"] == unique

    @pytest.mark.asyncio
    async def test_list_filter_by_status(self, client: AsyncClient) -> None:
        resp = await client.get("/api/v1/traces?status=completed&limit=5")
        assert resp.status_code == 200
        for t in resp.json()["traces"]:
            assert t["status"] == "completed"

    @pytest.mark.asyncio
    async def test_list_pagination(self, client: AsyncClient) -> None:
        agent = f"page_agent_{uuid4().hex[:6]}"
        for _ in range(5):
            await client.post("/api/v1/traces/ingest", json=_make_trace(agent))

        resp1 = await client.get(f"/api/v1/traces?agent_name={agent}&limit=2")
        body1 = resp1.json()
        assert len(body1["traces"]) == 2
        assert body1["next_cursor"] is not None

        resp2 = await client.get(
            f"/api/v1/traces?agent_name={agent}&limit=2&cursor={body1['next_cursor']}"
        )
        body2 = resp2.json()
        assert len(body2["traces"]) == 2
        ids1 = {t["id"] for t in body1["traces"]}
        ids2 = {t["id"] for t in body2["traces"]}
        assert ids1.isdisjoint(ids2)


class TestTraceDetail:
    @pytest.mark.asyncio
    async def test_get_trace_detail(self, client: AsyncClient) -> None:
        payload = _make_trace()
        await client.post("/api/v1/traces/ingest", json=payload)
        resp = await client.get(f"/api/v1/traces/{payload['id']}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["id"] == payload["id"]
        assert len(body["spans"]) == 1

    @pytest.mark.asyncio
    async def test_get_trace_not_found(self, client: AsyncClient) -> None:
        resp = await client.get(f"/api/v1/traces/{uuid4()}")
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_get_trace_etag(self, client: AsyncClient) -> None:
        payload = _make_trace()
        await client.post("/api/v1/traces/ingest", json=payload)

        resp1 = await client.get(f"/api/v1/traces/{payload['id']}")
        etag = resp1.headers.get("etag")
        assert etag

        resp2 = await client.get(
            f"/api/v1/traces/{payload['id']}",
            headers={"if-none-match": etag},
        )
        assert resp2.status_code == 304

    @pytest.mark.asyncio
    async def test_list_spans(self, client: AsyncClient) -> None:
        payload = _make_trace()
        await client.post("/api/v1/traces/ingest", json=payload)
        resp = await client.get(f"/api/v1/traces/{payload['id']}/spans")
        assert resp.status_code == 200
        spans = resp.json()
        assert len(spans) == 1
        assert spans[0]["span_type"] == "llm_call"

    @pytest.mark.asyncio
    async def test_list_spans_not_found(self, client: AsyncClient) -> None:
        resp = await client.get(f"/api/v1/traces/{uuid4()}/spans")
        assert resp.status_code == 404
