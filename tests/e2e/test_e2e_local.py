"""End-to-end local test: exercises the full user journey against a real server.

Usage:
    1. Start services:  docker compose up -d postgres redis
    2. Run migrations:  python migrations/migrate.py
    3. Start server:    uvicorn dexora.server.main:create_app --factory --port 8000
    4. Run this:        python tests/e2e/test_e2e_local.py

Or use the PowerShell runner: scripts/run_e2e.ps1
"""

from __future__ import annotations

import os
import sys
import uuid
from datetime import UTC, datetime

import httpx

BASE = os.getenv("DEXORA_BASE_URL", "http://localhost:8000")
API = f"{BASE}/api/v1"
DB_URL = os.getenv("DATABASE_URL", "postgresql://dexora:dexora@localhost:5433/dexora")


def _ts() -> str:
    return datetime.now(UTC).isoformat()


class E2ERunner:
    def __init__(self) -> None:
        self.client = httpx.Client(base_url=API, timeout=15)
        self.api_key: str = ""
        self.trace_id: str = ""
        self.span_id: str = ""
        self.passed = 0
        self.failed = 0

    def check(self, name: str, condition: bool, detail: str = "") -> None:
        if condition:
            self.passed += 1
            print(f"  [PASS] {name}")
        else:
            self.failed += 1
            print(f"  [FAIL] {name} — {detail}")

    def step_health(self) -> bool:
        print("\n=== 1. Health Check ===")
        try:
            r = self.client.get("/health")
            self.check(
                "health returns 200 or 503", r.status_code in (200, 503), f"got {r.status_code}"
            )
            body = r.json()
            self.check("health has status field", "status" in body, str(body))
            self.check("health has database field", "database" in body)
            self.check("health has redis field", "redis" in body)

            if body.get("database") != "up":
                print("  [SKIP] Database down — cannot continue")
                return False
            return True
        except httpx.ConnectError:
            print("  [FAIL] Cannot connect to server at localhost:8000")
            print("         Start it: uvicorn dexora.server.main:create_app --factory --port 8000")
            return False

    def step_create_api_key(self) -> bool:
        print("\n=== 2. Create API Key (via DB) ===")
        import asyncio

        import asyncpg

        from dexora.server.core.auth import generate_api_key, hash_api_key

        raw_key = generate_api_key()
        key_hash = hash_api_key(raw_key)

        async def _insert():
            conn = await asyncpg.connect(DB_URL)
            try:
                await conn.execute("DELETE FROM api_keys WHERE scope='admin' AND name='e2e-test'")
                await conn.execute(
                    """INSERT INTO api_keys (key_hash, scope, name)
                       VALUES ($1, 'admin', 'e2e-test')""",
                    key_hash,
                )
            finally:
                await conn.close()

        try:
            asyncio.run(_insert())
            self.api_key = raw_key
            self.check("API key created", True)
            return True
        except Exception as exc:
            self.check("API key created", False, str(exc))
            return False

    def _h(self) -> dict[str, str]:
        return {"X-API-Key": self.api_key}

    def step_auth_reject(self) -> None:
        print("\n=== 3. Auth: Reject Bad Keys ===")
        r = self.client.get("/traces")
        self.check("no key → 401", r.status_code == 401, f"got {r.status_code}")

        r = self.client.get("/traces", headers={"X-API-Key": "bad_key_123"})
        self.check("bad format → 401", r.status_code == 401, f"got {r.status_code}")

        r = self.client.get(
            "/traces", headers={"X-API-Key": "dxr_nonexistent000000000000000000000000000"}
        )
        self.check("unknown key → 401", r.status_code == 401, f"got {r.status_code}")

    def step_ingest_trace(self) -> None:
        print("\n=== 4. Ingest Trace ===")
        self.trace_id = str(uuid.uuid4())
        self.span_id = str(uuid.uuid4())
        now = _ts()

        payload = {
            "id": self.trace_id,
            "agent_name": "e2e-test-agent",
            "status": "completed",
            "started_at": now,
            "ended_at": now,
            "metadata": {"test": True, "run": "e2e"},
            "total_tokens": 150,
            "total_cost_usd": 0.001,
            "model_used": "test-model",
            "spans": [
                {
                    "id": self.span_id,
                    "name": "test-llm-call",
                    "span_type": "llm_call",
                    "started_at": now,
                    "ended_at": now,
                    "input_data": {"prompt": "Hello world"},
                    "output_data": {"response": "Hi there"},
                    "tokens_used": 150,
                    "model": "test-model",
                    "metadata": {},
                }
            ],
        }

        r = self.client.post("/traces/ingest", json=payload, headers=self._h())
        self.check("ingest → 201", r.status_code == 201, f"got {r.status_code}: {r.text[:200]}")
        if r.status_code == 201:
            body = r.json()
            self.check("trace_id returned", body.get("trace_id") == self.trace_id)
            self.check("spans_ingested=1", body.get("spans_ingested") == 1)

    def step_list_traces(self) -> None:
        print("\n=== 5. List Traces ===")
        r = self.client.get("/traces", headers=self._h())
        self.check("list → 200", r.status_code == 200, f"got {r.status_code}")
        body = r.json()
        self.check("has traces array", isinstance(body.get("traces"), list))
        self.check("total >= 1", body.get("total", 0) >= 1, f"total={body.get('total')}")

        r = self.client.get("/traces", params={"agent_name": "e2e-test-agent"}, headers=self._h())
        self.check("filter by agent → 200", r.status_code == 200)
        body = r.json()
        self.check("filtered has results", len(body.get("traces", [])) >= 1)

    def step_get_trace(self) -> None:
        print("\n=== 6. Get Single Trace ===")
        r = self.client.get(f"/traces/{self.trace_id}", headers=self._h())
        self.check("get trace → 200", r.status_code == 200, f"got {r.status_code}")
        body = r.json()
        self.check("agent_name correct", body.get("agent_name") == "e2e-test-agent")
        self.check("has spans", isinstance(body.get("spans"), list) and len(body["spans"]) == 1)
        self.check("ETag header present", "etag" in r.headers)

        etag = r.headers.get("etag", "")
        r2 = self.client.get(
            f"/traces/{self.trace_id}",
            headers={**self._h(), "If-None-Match": etag},
        )
        self.check("ETag → 304", r2.status_code == 304, f"got {r2.status_code}")

    def step_list_spans(self) -> None:
        print("\n=== 7. List Spans ===")
        r = self.client.get(f"/traces/{self.trace_id}/spans", headers=self._h())
        self.check("list spans → 200", r.status_code == 200, f"got {r.status_code}")
        spans = r.json()
        self.check("1 span returned", isinstance(spans, list) and len(spans) == 1)
        if spans:
            self.check("span_id matches", str(spans[0].get("id")) == self.span_id)

    def step_404_cases(self) -> None:
        print("\n=== 8. 404 Cases ===")
        fake = str(uuid.uuid4())
        r = self.client.get(f"/traces/{fake}", headers=self._h())
        self.check("unknown trace → 404", r.status_code == 404, f"got {r.status_code}")

        r = self.client.get(f"/spans/{fake}/attribution", headers=self._h())
        self.check("unknown attribution → 404", r.status_code == 404, f"got {r.status_code}")

    def step_drift(self) -> None:
        print("\n=== 9. Drift Status ===")
        r = self.client.get("/drift/e2e-test-agent", headers=self._h())
        self.check("drift status → 200", r.status_code == 200, f"got {r.status_code}")
        body = r.json()
        self.check("has agent_name", body.get("agent_name") == "e2e-test-agent")
        self.check("has_baseline field", "has_baseline" in body)

    def step_middleware(self) -> None:
        print("\n=== 10. Middleware Checks ===")
        r = self.client.get("/health")
        self.check("X-Response-Time-Ms header", "x-response-time-ms" in r.headers)
        self.check("X-Request-Id header", "x-request-id" in r.headers)

        r = self.client.post(
            "/traces/ingest",
            content=b"x" * 2_000_000,
            headers={**self._h(), "Content-Type": "application/json", "Content-Length": "2000000"},
        )
        self.check("oversized payload → 413", r.status_code == 413, f"got {r.status_code}")

    def step_frontend(self) -> None:
        print("\n=== 11. Frontend Served ===")
        r = httpx.get(f"{BASE}/", timeout=10)
        self.check(
            "/ returns HTML",
            r.status_code == 200 and "html" in r.headers.get("content-type", "").lower(),
            f"status={r.status_code} ct={r.headers.get('content-type')}",
        )

    def step_cleanup(self) -> None:
        print("\n=== 12. Cleanup ===")
        import asyncio

        import asyncpg

        async def _clean():
            conn = await asyncpg.connect(DB_URL)
            try:
                await conn.execute(
                    "DELETE FROM attributions WHERE span_id=$1", uuid.UUID(self.span_id)
                )
                await conn.execute("DELETE FROM spans WHERE trace_id=$1", uuid.UUID(self.trace_id))
                await conn.execute("DELETE FROM traces WHERE id=$1", uuid.UUID(self.trace_id))
                await conn.execute("DELETE FROM api_keys WHERE name='e2e-test'")
            finally:
                await conn.close()

        try:
            asyncio.run(_clean())
            self.check("test data cleaned up", True)
        except Exception as exc:
            self.check("test data cleaned up", False, str(exc))

    def run(self) -> int:
        print("=" * 60)
        print("  Dexora E2E Test — Local")
        print("=" * 60)

        if not self.step_health():
            return 1

        if not self.step_create_api_key():
            return 1

        self.step_auth_reject()
        self.step_ingest_trace()
        self.step_list_traces()
        self.step_get_trace()
        self.step_list_spans()
        self.step_404_cases()
        self.step_drift()
        self.step_middleware()
        self.step_frontend()
        self.step_cleanup()

        print("\n" + "=" * 60)
        print(f"  Results: {self.passed} passed, {self.failed} failed")
        print("=" * 60)
        return 0 if self.failed == 0 else 1


if __name__ == "__main__":
    runner = E2ERunner()
    sys.exit(runner.run())
