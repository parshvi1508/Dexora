"""Integration: ingest is atomic, owned by one key, and survives hostile input."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from httpx import AsyncClient

from dexora.server.core.auth import create_api_key

NOW = datetime.now(UTC).isoformat()


def span(parent: str | None = None, **extra) -> dict:
    base = {"id": str(uuid4()), "parent_span_id": parent, "name": "s", "span_type": "chain"}
    return base | {"started_at": NOW, "ended_at": NOW} | extra


def trace(spans: list[dict], **extra) -> dict:
    base = {"id": str(uuid4()), "agent_name": "a", "status": "completed", "started_at": NOW}
    return base | {"ended_at": NOW, "spans": spans} | extra


async def stored(client: AsyncClient, tid: str) -> dict[str, dict]:
    body = (await client.get(f"/api/v1/traces/{tid}")).json()
    return {s["id"]: s for s in body["spans"]}


@pytest.mark.parametrize("depth", [1, 3, 5, 40])
async def test_children_sent_before_parents(client: AsyncClient, depth: int) -> None:
    spans, parent = [], None
    for _ in range(depth):
        spans.append(span(parent))
        parent = spans[-1]["id"]
    payload = trace(list(reversed(spans)))
    assert (await client.post("/api/v1/traces/ingest", json=payload)).status_code == 201
    got = await stored(client, payload["id"])
    assert {i: s["parent_span_id"] for i, s in got.items()} == {
        s["id"]: s["parent_span_id"] for s in spans
    }


async def test_missing_and_cyclic_parents_keep_every_span(client: AsyncClient) -> None:
    a, b = span(), span()
    a["parent_span_id"], b["parent_span_id"] = b["id"], a["id"]
    orphan, selfish = span(str(uuid4())), span()
    selfish["parent_span_id"] = selfish["id"]
    payload = trace([a, b, orphan, selfish])
    assert (await client.post("/api/v1/traces/ingest", json=payload)).status_code == 201
    got = await stored(client, payload["id"])
    assert len(got) == 4
    assert got[orphan["id"]]["parent_span_id"] is None
    assert got[orphan["id"]]["metadata"]["missing_parent_id"] == orphan["parent_span_id"]


async def test_other_key_cannot_touch_a_trace(client: AsyncClient, app) -> None:
    first = await create_api_key(app.state.db, "ingest", "first")
    second = await create_api_key(app.state.db, "ingest", "second")
    payload = trace([span()], metadata={"v": 1})
    url = "/api/v1/traces/ingest"
    assert (await client.post(url, json=payload, headers={"X-API-Key": first})).status_code == 201

    stolen = payload | {"status": "failed", "metadata": {"v": 2}, "spans": []}
    resp = await client.post(url, json=stolen, headers={"X-API-Key": second})
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "TRACE_CONFLICT"
    # Same span id under a new trace id must not work either, and must store nothing.
    reused = trace(payload["spans"])
    resp = await client.post(url, json=reused, headers={"X-API-Key": second})
    assert resp.status_code == 409
    assert (await client.get(f"/api/v1/traces/{reused['id']}")).status_code == 404

    body = (await client.get(f"/api/v1/traces/{payload['id']}")).json()
    assert (body["status"], body["metadata"]) == ("completed", {"v": 1})
    retry = await client.post(url, json=payload, headers={"X-API-Key": first})
    assert retry.status_code == 201


async def test_awkward_values_are_stored(client: AsyncClient) -> None:
    odd = span(name="a\x00b", input_data={"k\x00": ["x\x00y", 10**30, "\\u0000"]})
    payload = trace([odd], started_at="2026-01-01T00:00:00", metadata={"n": "\x00"})
    assert (await client.post("/api/v1/traces/ingest", json=payload)).status_code == 201
    got = (await stored(client, payload["id"]))[odd["id"]]
    assert got["name"] == "ab"
    assert got["input_data"] == {"k": ["xy", str(10**30), "\\u0000"]}


async def test_out_of_range_numbers_are_rejected(client: AsyncClient) -> None:
    for extra in ({"total_tokens": 2**40}, {"total_cost_usd": 1e9}):
        resp = await client.post("/api/v1/traces/ingest", json=trace([], **extra))
        assert resp.status_code == 422


async def test_bad_cursor_is_a_client_error(client: AsyncClient) -> None:
    for path in ("traces", "checks"):
        for cursor in ("junk", "é", str(uuid4())):
            resp = await client.get(f"/api/v1/{path}", params={"cursor": cursor})
            assert resp.status_code == 400, (path, cursor)


async def test_pages_cover_everything_once(client: AsyncClient) -> None:
    ids = []
    for _ in range(5):  # identical timestamps on purpose
        ids.append((payload := trace([]))["id"])
        await client.post("/api/v1/traces/ingest", json=payload)
    seen, cursor = [], None
    for _ in range(3):
        params = {"limit": 2} | ({"cursor": cursor} if cursor else {})
        body = (await client.get("/api/v1/traces", params=params)).json()
        assert body["total"] == 5
        seen += [t["id"] for t in body["traces"]]
        cursor = body["next_cursor"]
    assert cursor is None
    assert sorted(seen) == sorted(ids)


async def test_new_trace_is_listed_at_once(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/traces")).json()["total"] == 0
    await client.post("/api/v1/traces/ingest", json=trace([]))
    assert (await client.get("/api/v1/traces")).json()["total"] == 1


async def test_delete_removes_trace_and_spans(client: AsyncClient, app) -> None:
    payload = trace([span()])
    await client.post("/api/v1/traces/ingest", json=payload)
    assert (await client.delete(f"/api/v1/traces/{payload['id']}")).status_code == 204
    assert (await client.delete(f"/api/v1/traces/{payload['id']}")).status_code == 404
    assert await app.state.db.fetchval("SELECT COUNT(*) FROM spans") == 0


async def test_scopes(client: AsyncClient, app) -> None:
    ingest = {"X-API-Key": await create_api_key(app.state.db, "ingest", "i")}
    tid = uuid4()
    for method, path in [
        ("GET", "traces"),
        ("GET", "checks"),
        ("GET", f"traces/{tid}/check"),
        ("POST", f"traces/{tid}/check"),
        ("DELETE", f"traces/{tid}"),
    ]:
        resp = await client.request(method, f"/api/v1/{path}", headers=ingest)
        assert resp.status_code == 403, path
        resp = await client.request(method, f"/api/v1/{path}", headers={"X-API-Key": "dxr_no"})
        assert resp.status_code == 401, path


async def test_length_is_required(client: AsyncClient) -> None:
    async def body():
        yield b"{}"

    assert (await client.post("/api/v1/traces/ingest", content=body())).status_code == 411
