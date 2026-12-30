"""Integration: API keys of different tenants must never see each other's traces."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from httpx import AsyncClient


def _make_trace(agent: str = "tenant_test_agent") -> dict:
    tid = str(uuid4())
    sid = str(uuid4())
    now = datetime.now(UTC).isoformat()
    return {
        "id": tid,
        "agent_name": agent,
        "status": "completed",
        "started_at": now,
        "ended_at": now,
        "metadata": {},
        "total_tokens": 10,
        "total_cost_usd": 0.001,
        "model_used": "gpt-4",
        "spans": [
            {
                "id": sid,
                "name": "llm_call",
                "span_type": "llm_call",
                "started_at": now,
                "ended_at": now,
                "input_data": {},
                "output_data": {},
                "tokens_used": 10,
                "model": "gpt-4",
                "metadata": {},
            }
        ],
    }


class TestTenantIsolation:
    @pytest.mark.asyncio
    async def test_list_traces_scoped_to_tenant(self, client: AsyncClient, make_api_key) -> None:
        key_a_ingest = await make_api_key(scope="ingest", tenant_id="tenant-a")
        key_a_admin = await make_api_key(scope="admin", tenant_id="tenant-a")
        key_b_ingest = await make_api_key(scope="ingest", tenant_id="tenant-b")
        key_b_admin = await make_api_key(scope="admin", tenant_id="tenant-b")

        trace_a = _make_trace("agent_a")
        trace_b = _make_trace("agent_b")

        resp_a = await client.post(
            "/api/v1/traces/ingest", json=trace_a, headers={"X-API-Key": key_a_ingest}
        )
        resp_b = await client.post(
            "/api/v1/traces/ingest", json=trace_b, headers={"X-API-Key": key_b_ingest}
        )
        assert resp_a.status_code == 201
        assert resp_b.status_code == 201

        list_as_a = await client.get(
            "/api/v1/traces?limit=200", headers={"X-API-Key": key_a_admin}
        )
        list_as_b = await client.get(
            "/api/v1/traces?limit=200", headers={"X-API-Key": key_b_admin}
        )
        assert list_as_a.status_code == 200
        assert list_as_b.status_code == 200

        ids_a = {t["id"] for t in list_as_a.json()["traces"]}
        ids_b = {t["id"] for t in list_as_b.json()["traces"]}
        assert trace_a["id"] in ids_a
        assert trace_a["id"] not in ids_b
        assert trace_b["id"] in ids_b
        assert trace_b["id"] not in ids_a

    @pytest.mark.asyncio
    async def test_get_trace_blocked_across_tenants(
        self, client: AsyncClient, make_api_key
    ) -> None:
        key_a_ingest = await make_api_key(scope="ingest", tenant_id="tenant-a")
        key_a_admin = await make_api_key(scope="admin", tenant_id="tenant-a")
        key_b_admin = await make_api_key(scope="admin", tenant_id="tenant-b")

        trace_a = _make_trace("agent_a_detail")
        resp = await client.post(
            "/api/v1/traces/ingest", json=trace_a, headers={"X-API-Key": key_a_ingest}
        )
        assert resp.status_code == 201

        own = await client.get(
            f"/api/v1/traces/{trace_a['id']}", headers={"X-API-Key": key_a_admin}
        )
        assert own.status_code == 200

        other = await client.get(
            f"/api/v1/traces/{trace_a['id']}", headers={"X-API-Key": key_b_admin}
        )
        assert other.status_code == 404

    @pytest.mark.asyncio
    async def test_list_spans_blocked_across_tenants(
        self, client: AsyncClient, make_api_key
    ) -> None:
        key_a_ingest = await make_api_key(scope="ingest", tenant_id="tenant-a")
        key_a_admin = await make_api_key(scope="admin", tenant_id="tenant-a")
        key_b_admin = await make_api_key(scope="admin", tenant_id="tenant-b")

        trace_a = _make_trace("agent_a_spans")
        resp = await client.post(
            "/api/v1/traces/ingest", json=trace_a, headers={"X-API-Key": key_a_ingest}
        )
        assert resp.status_code == 201

        own = await client.get(
            f"/api/v1/traces/{trace_a['id']}/spans", headers={"X-API-Key": key_a_admin}
        )
        assert own.status_code == 200
        assert len(own.json()) == 1

        other = await client.get(
            f"/api/v1/traces/{trace_a['id']}/spans", headers={"X-API-Key": key_b_admin}
        )
        assert other.status_code == 404

    @pytest.mark.asyncio
    async def test_ingested_trace_gets_ingesting_keys_tenant(
        self, client: AsyncClient, make_api_key
    ) -> None:
        key_ingest = await make_api_key(scope="ingest", tenant_id="tenant-x")
        key_admin_same = await make_api_key(scope="admin", tenant_id="tenant-x")

        trace = _make_trace("agent_x")
        resp = await client.post(
            "/api/v1/traces/ingest", json=trace, headers={"X-API-Key": key_ingest}
        )
        assert resp.status_code == 201

        detail = await client.get(
            f"/api/v1/traces/{trace['id']}", headers={"X-API-Key": key_admin_same}
        )
        assert detail.status_code == 200


class TestEveryEndpoint:
    """Tenant B knows every id of tenant A and still gets nothing."""

    @pytest.fixture
    async def keys(self, client, make_api_key):
        a = {"X-API-Key": await make_api_key("admin", "tenant-a")}
        b = {"X-API-Key": await make_api_key("admin", "tenant-b")}
        trace = _make_trace("shared_name")
        trace["spans"][0] |= {
            "span_type": "llm_call",
            "input_data": {"p": "secret question"},
            "output_data": {"response": "secret answer"},
        }
        trace["spans"].append(trace["spans"][0] | {
            "id": str(uuid4()), "span_type": "retrieval", "output_data": {"documents": ["doc"]},
        })  # fmt: skip
        assert (
            await client.post("/api/v1/traces/ingest", json=trace, headers=a)
        ).status_code == 201
        return a, b, trace["id"], trace["spans"][0]["id"]

    @pytest.fixture(autouse=True)
    def judge_on(self, monkeypatch):
        from dexora.server.core.config import settings

        monkeypatch.setattr(settings, "judge_enabled", True)
        monkeypatch.setattr(settings, "judge_api_key", "x")

    async def test_reads(self, client, keys) -> None:
        a, b, tid, sid = keys
        item = {"span_id": sid, "labels": ["x"], "scores": [1.0]}
        done = await client.post(
            "/api/v1/attributions/import", json={"attributions": [item]}, headers=a
        )
        assert done.json()["imported"] == 1
        for path in (
            f"traces/{tid}", f"traces/{tid}/spans", f"traces/{tid}/check", f"traces/{tid}/replay",
            f"traces/{tid}/otlp", f"spans/{sid}/attribution",
        ):  # fmt: skip
            own = await client.get(f"/api/v1/{path}", headers=a)
            other = await client.get(f"/api/v1/{path}", headers=b)
            assert (own.status_code, other.status_code) == (200, 404), path
            assert "secret" not in other.text
        lists = (
            ("traces", "traces"),
            ("checks", "checks"),
            ("traces/export?needs_attribution=false", "spans"),
        )
        for path, field in lists:
            for query in ("", "agent_name=shared_name"):
                url = f"/api/v1/{path}{'&' if '?' in path else '?'}{query}"
                assert len((await client.get(url, headers=a)).json()[field]) == 1, path
                other = (await client.get(url, headers=b)).json()
                assert other[field] == [] and not any(other.get("counts", {}).values()), path

    async def test_writes(self, app, client, keys) -> None:
        a, b, tid, sid = keys
        item = {"span_id": sid, "labels": ["x"], "scores": [1.0]}
        resp = await client.post(
            "/api/v1/attributions/import", json={"attributions": [item]}, headers=b
        )
        assert resp.json()["imported"] == 0
        for method, path, body in (
            ("POST", f"traces/{tid}/check", None),
            ("POST", "attribution/compute", {"span_id": sid}),
            ("POST", "attribution/counterfactual", {"span_id": sid, "remove_parts": [0]}),
            ("POST", f"spans/{sid}/try-model", {"model": "m"}),
            ("DELETE", f"traces/{tid}", None),
        ):
            resp = await client.request(method, f"/api/v1/{path}", json=body, headers=b)
            assert resp.status_code == 404, path
        overwrite = _make_trace() | {"id": tid}
        resp = await client.post("/api/v1/traces/ingest", json=overwrite, headers=b)
        assert resp.status_code == 409
        assert (await client.get(f"/api/v1/traces/{tid}", headers=a)).status_code == 200
        assert (await client.delete(f"/api/v1/traces/{tid}", headers=a)).status_code == 204
        assert await app.state.db.fetchval("SELECT COUNT(*) FROM hallucination_checks") == 0

    async def test_drift_of_the_same_agent_name(self, app, client, keys) -> None:
        from dexora.server.engines.drift import check_drift, compute_baseline

        a, b, _, _ = keys
        db = app.state.db

        async def runs(tool: str, count: int) -> None:
            for _ in range(count):
                trace = _make_trace("shared_name")
                trace["spans"] = [
                    trace["spans"][0]
                    | {"id": str(uuid4()), "span_type": "tool_call", "name": tool}
                ]
                await client.post("/api/v1/traces/ingest", json=trace, headers=a)

        await runs("search", 12)
        body = {"agent_name": "shared_name", "min_samples": 10}
        refused = await client.post("/api/v1/drift/baseline", json=body, headers=b)
        assert refused.status_code == 409
        assert (
            await client.post("/api/v1/drift/baseline", json=body, headers=a)
        ).status_code == 201
        await compute_baseline(db, "shared_name", 10, tenant_id="tenant-a")  # updates

        await runs("search", 10)
        (same,) = await check_drift(db, "shared_name", tenant_id="tenant-a")
        assert (same["drifting"], same["current_runs"]) == (False, 10)
        await runs("delete_account", 20)
        assert await check_drift(db, "shared_name", tenant_id="tenant-b") == []
        for _ in range(2):  # one alert, however often it is checked
            (changed,) = await check_drift(db, "shared_name", tenant_id="tenant-a")
            assert changed["drifting"]
        status = (await client.get("/api/v1/drift/shared_name", headers=a)).json()
        assert len(status["active_alerts"]) == 1
        agents = (await client.get("/api/v1/drift", headers=b)).json()["agents"]
        assert "shared_name" not in [x["agent_name"] for x in agents]
        status_a = (await client.get("/api/v1/drift/shared_name", headers=a)).json()
        status_b = (await client.get("/api/v1/drift/shared_name", headers=b)).json()
        assert (status_a["is_drifting"], status_b["is_drifting"]) == (True, False)
        assert (status_a["has_baseline"], status_b["has_baseline"]) == (True, False)
        await runs("search", 20)
        await check_drift(db, "shared_name", tenant_id="tenant-a")
        status = (await client.get("/api/v1/drift/shared_name", headers=a)).json()
        assert status["active_alerts"] == []  # the behaviour is back, so the alert closed

    async def test_server_wide_data_is_for_the_operator(self, client, make_api_key) -> None:
        tenant = {"X-API-Key": await make_api_key("admin", "tenant-a")}
        for path in ("metrics", "observability", "admin/dlq"):
            assert (await client.get(f"/api/v1/{path}", headers=tenant)).status_code == 403, path
            assert (await client.get(f"/api/v1/{path}")).status_code == 200, path

    async def test_auto_attribution_runs_without_redis(
        self, app, client, keys, monkeypatch
    ) -> None:
        from dexora.server.core.config import settings

        if app.state.redis.available:
            pytest.skip("covers the setup without Redis")
        monkeypatch.setattr(settings, "auto_attribution_enabled", True)
        trace = _make_trace("auto") | {"status": "failed"}  # failed traces are always attributed
        trace["spans"][0] |= {"input_data": {"p": "a"}, "output_data": {"r": "b"}}
        await client.post("/api/v1/traces/ingest", json=trace, headers=keys[0])
        await app.state.task_runner.shutdown()
        resp = await client.get(
            f"/api/v1/spans/{trace['spans'][0]['id']}/attribution", headers=keys[0]
        )
        assert resp.status_code == 200


async def test_rotating_the_admin_key_revokes_the_old_one(app, client, make_api_key) -> None:
    from dexora.server.core.auth import ensure_bootstrap_key

    async def works(key: str) -> bool:
        resp = await client.get("/api/v1/traces", headers={"X-API-Key": key})
        return resp.status_code == 200

    db, other = app.state.db, await make_api_key("admin")
    assert await ensure_bootstrap_key(db, "dxr_first") and await works("dxr_first")
    assert await ensure_bootstrap_key(db, "dxr_second")
    assert (await works("dxr_first"), await works("dxr_second"), await works(other)) == (
        False,
        True,
        True,
    )
    # Going back to a key that was replaced is refused: it may have been replaced for a leak.
    assert not await ensure_bootstrap_key(db, "dxr_first")
    assert (await works("dxr_first"), await works("dxr_second")) == (False, True)


async def test_bad_input_is_a_client_error(client) -> None:
    for path in ("traces?agent_name=%00", "checks?agent_name=a%00b", "traces?cursor=%00"):
        assert (await client.get(f"/api/v1/{path}")).status_code == 400, path
    for path in ("traces?status=bogus", "traces?limit=0", "traces?limit=-5"):
        assert (await client.get(f"/api/v1/{path}")).status_code == 422, path
    for change in ({"started_at": "0001-01-01T00:00:00+14:00"}, {"agent_name": "   "}):
        resp = await client.post("/api/v1/traces/ingest", json=_make_trace() | change)
        assert resp.status_code == 422, change
    assert (await client.get("/api/v1/drift/caf\u00e9")).status_code == 200
    assert (await client.get("/api/v1/live")).headers["x-frame-options"] == "DENY"
