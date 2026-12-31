"""Regression tests for deploy blockers: get_trace hydration, metrics keys, key bootstrap."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient

from dexora.server.core.auth import (
    AuthContext,
    create_api_key,
    ensure_bootstrap_key,
    hash_api_key,
    require_admin,
)
from dexora.server.core.blob import BlobStore, R2Config

ADMIN = AuthContext("admin", "default", uuid.uuid4())


class FakeDB:
    def __init__(self, trace_row=None, span_rows=None) -> None:
        self.trace_row = trace_row
        self.span_rows = span_rows or []
        self.executed: list[tuple] = []

    async def fetchrow(self, query, *args):
        return self.trace_row

    async def fetch(self, query, *args):
        return self.span_rows

    async def fetchval(self, query, *args):
        return 1

    async def execute(self, query, *args):
        self.executed.append((query, args))
        return "INSERT 0 1"


class FakeRedis:
    available = True

    async def get(self, key):
        return None

    async def set(self, key, value, ttl=60):
        return None


def _app_with(db) -> object:
    from dexora.server.main import create_app, request_metrics

    request_metrics.clear()
    app = create_app()
    app.state.db = db
    app.state.redis = FakeRedis()
    app.state.blob = BlobStore(R2Config("", "", "", ""))
    app.dependency_overrides[require_admin] = lambda: ADMIN
    return app


def _trace_fixture():
    now = datetime.now(UTC)
    tid, sid = uuid.uuid4(), uuid.uuid4()
    trace_row = {
        "id": tid,
        "agent_name": "a",
        "status": "completed",
        "started_at": now,
        "ended_at": now,
        "metadata": "{}",
        "total_tokens": 0,
        "total_cost_usd": 0,
        "model_used": None,
        "created_at": now,
    }
    span_rows = [
        {
            "id": sid,
            "trace_id": tid,
            "parent_span_id": None,
            "name": "llm",
            "span_type": "llm_call",
            "started_at": now,
            "ended_at": now,
            "input_data": '{"q": "hi"}',
            "output_data": '{"a": "yo"}',
            "tokens_used": 3,
            "model": "m",
            "metadata": "{}",
            "payload_url": None,
            "payload_inline": True,
        }
    ]
    return tid, trace_row, span_rows


@pytest.mark.asyncio
async def test_get_trace_with_spans_returns_200() -> None:
    tid, trace_row, span_rows = _trace_fixture()
    app = _app_with(FakeDB(trace_row, span_rows))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get(f"/api/v1/traces/{tid}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["spans"][0]["input_data"] == {"q": "hi"}
    assert "ETag" in r.headers


@pytest.mark.asyncio
async def test_metrics_keyed_by_route_template_not_raw_path() -> None:
    from dexora.server.main import request_metrics

    _, trace_row, span_rows = _trace_fixture()
    app = _app_with(FakeDB(trace_row, span_rows))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        for _ in range(5):
            await c.get(f"/api/v1/traces/{uuid.uuid4()}")
    trace_keys = [k for k in request_metrics if "traces" in k]
    assert len(trace_keys) == 1 and trace_keys[0].endswith("/traces/{trace_id}")
    assert len(request_metrics[trace_keys[0]]) == 5


@pytest.mark.asyncio
async def test_create_api_key_stores_hash_only() -> None:
    db = FakeDB()
    raw = await create_api_key(db, "ingest", "ci")
    assert raw.startswith("dxr_")
    _, args = db.executed[0]
    assert args == (hash_api_key(raw), "ingest", "ci", "default", None)
    assert raw not in args


@pytest.mark.asyncio
async def test_create_api_key_rejects_bad_scope_and_prefix() -> None:
    with pytest.raises(ValueError):
        await create_api_key(FakeDB(), "root", "x")
    with pytest.raises(ValueError):
        await create_api_key(FakeDB(), "admin", "x", raw_key="nope")
    for tenant in ("", "Acme", "a b", "a" * 65, "a\n"):
        with pytest.raises(ValueError):
            await create_api_key(FakeDB(), "admin", "x", tenant_id=tenant)


@pytest.mark.asyncio
async def test_bootstrap_key_registers_admin_and_tolerates_failures() -> None:
    db = FakeDB()
    assert await ensure_bootstrap_key(db, "dxr_test_key") is True
    assert db.executed[0][1][1] == "admin"
    assert await ensure_bootstrap_key(db, "") is False
    assert await ensure_bootstrap_key(db, "bad_prefix") is False

    class Broken(FakeDB):
        async def execute(self, query, *args):
            raise RuntimeError("relation api_keys does not exist")

    assert await ensure_bootstrap_key(Broken(), "dxr_x") is False


@pytest.mark.asyncio
async def test_page_is_never_stale() -> None:
    """Scripts import each other without a version, so the browser asks again for every file."""
    transport = ASGITransport(app=_app_with(None))
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        page = await client.get("/")
        assert page.headers["cache-control"] == "no-cache"
        assert (await client.get("/css/views.css")).headers["cache-control"] == "no-cache"
