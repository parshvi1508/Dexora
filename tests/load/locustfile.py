"""Locust load test scripts for Dexora.

Users:
  - TraceIngestionUser: Normal agent traffic (ingest + query + health)
  - MalformedPayloadUser: Floods with invalid/evil payloads
  - BurstQueryUser: Hammers read endpoints
"""

from __future__ import annotations

import os
import random
import string
import uuid
from datetime import UTC, datetime

from locust import HttpUser as BaseUser
from locust import between, constant_pacing, task


class HttpUser(BaseUser):
    """Sends DEXORA_API_KEY (an admin key) with every request."""

    abstract = True

    def on_start(self) -> None:
        self.client.headers["X-API-Key"] = os.environ.get("DEXORA_API_KEY", "")


class TraceIngestionUser(HttpUser):
    """Simulates agents sending traces to ingestion endpoint."""

    wait_time = between(0.1, 0.5)

    def _make_trace(self) -> dict:
        trace_id = str(uuid.uuid4())
        span_id = str(uuid.uuid4())
        now = datetime.now(UTC).isoformat()
        return {
            "id": trace_id,
            "agent_name": f"load_agent_{uuid.uuid4().hex[:6]}",
            "status": "completed",
            "started_at": now,
            "ended_at": now,
            "metadata": {"load_test": True},
            "total_tokens": random.randint(10, 10000),
            "total_cost_usd": round(random.uniform(0.001, 0.5), 4),
            "model_used": random.choice(["gpt-4", "gpt-3.5", "claude-3", "llama-70b"]),
            "spans": [
                {
                    "id": span_id,
                    "name": "llm_call",
                    "span_type": "llm_call",
                    "started_at": now,
                    "ended_at": now,
                    "input_data": {"prompt": "test " * random.randint(1, 50)},
                    "output_data": {"response": "test " * random.randint(1, 50)},
                    "tokens_used": random.randint(10, 5000),
                    "model": "test-model",
                    "metadata": {},
                }
            ],
        }

    @task(3)
    def ingest_trace(self) -> None:
        self.client.post(
            "/api/v1/traces/ingest",
            json=self._make_trace(),
            name="/api/v1/traces/ingest",
        )

    @task(2)
    def list_traces(self) -> None:
        self.client.get(
            "/api/v1/traces?limit=50",
            name="/api/v1/traces",
        )

    @task(1)
    def health_check(self) -> None:
        self.client.get("/api/v1/health", name="/api/v1/health")

    @task(1)
    def classify_query(self) -> None:
        texts = [
            "explain distributed systems",
            "hello",
            "describe the architecture of a large-scale ML pipeline with real-time inference, "
            * 10,
            "simple math: 2+2",
        ]
        self.client.get(
            f"/api/v1/router/classify?text={random.choice(texts)}",
            name="/api/v1/router/classify",
        )

    @task(1)
    def get_metrics(self) -> None:
        self.client.get("/api/v1/metrics", name="/api/v1/metrics")


class MalformedPayloadUser(HttpUser):
    """Floods with invalid payloads. All must return 4xx, never 500."""

    wait_time = between(0.05, 0.2)

    @task(3)
    def empty_body(self) -> None:
        self.client.post(
            "/api/v1/traces/ingest",
            json={},
            name="/ingest/malformed/empty",
        )

    @task(2)
    def invalid_json(self) -> None:
        self.client.post(
            "/api/v1/traces/ingest",
            content=b"not json",
            headers={"content-type": "application/json"},
            name="/ingest/malformed/invalid_json",
        )

    @task(2)
    def missing_fields(self) -> None:
        self.client.post(
            "/api/v1/traces/ingest",
            json={"agent_name": "x"},
            name="/ingest/malformed/missing_fields",
        )

    @task(1)
    def sql_injection_in_query(self) -> None:
        self.client.get(
            "/api/v1/traces?agent_name='; DROP TABLE traces;--",
            name="/traces/malformed/sqli",
        )

    @task(1)
    def path_traversal_drift(self) -> None:
        self.client.get(
            "/api/v1/drift/../../../../etc/passwd",
            name="/drift/malformed/path_traversal",
        )

    @task(1)
    def oversized_metadata(self) -> None:
        now = datetime.now(UTC).isoformat()
        self.client.post(
            "/api/v1/traces/ingest",
            json={
                "id": str(uuid.uuid4()),
                "agent_name": "big_meta",
                "status": "completed",
                "started_at": now,
                "metadata": {"big": "x" * 500_000},
                "spans": [],
            },
            name="/ingest/malformed/oversized",
        )

    @task(1)
    def unicode_bomb(self) -> None:
        evil = "\u0000" * 100 + "agent" + "﻿" * 50
        now = datetime.now(UTC).isoformat()
        self.client.post(
            "/api/v1/traces/ingest",
            json={
                "id": str(uuid.uuid4()),
                "agent_name": evil,
                "status": "completed",
                "started_at": now,
                "spans": [],
            },
            name="/ingest/malformed/unicode_bomb",
        )


class BurstQueryUser(HttpUser):
    """Hammers read endpoints with minimal delay. Tests cache + DB under read load."""

    wait_time = constant_pacing(0.05)

    @task(5)
    def list_traces_fast(self) -> None:
        limit = random.choice([10, 50, 100, 200])
        self.client.get(
            f"/api/v1/traces?limit={limit}",
            name="/traces/burst",
        )

    @task(3)
    def classify_fast(self) -> None:
        text = "".join(random.choices(string.ascii_letters + " ", k=random.randint(5, 500)))
        self.client.get(
            f"/api/v1/router/classify?text={text}",
            name="/classify/burst",
        )

    @task(1)
    def get_nonexistent_trace(self) -> None:
        self.client.get(
            f"/api/v1/traces/{uuid.uuid4()}",
            name="/traces/{id}/burst_404",
        )
