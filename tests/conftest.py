"""Shared test fixtures."""

from __future__ import annotations

import asyncio
import os

# Tests must not spend the quota of the keys in a developer's .env, or send anything out.
# Set before the settings are read, and an empty variable wins over .env.
for _name in ("XAI_LLM_API_KEY", "JUDGE_API_KEY", "GROQ_API_KEY", "ALERT_WEBHOOK_URL"):
    os.environ[_name] = ""

from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from dexora.server.core.config import Settings
from dexora.server.core.db import DatabasePool
from dexora.server.core.redis import RedisClient
from dexora.server.core.tasks import TaskRunner


@pytest.fixture
def settings() -> Settings:
    return Settings(
        database_url="postgresql://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/1",
        debug=True,
    )


@pytest.fixture
def mock_db() -> AsyncMock:
    db = AsyncMock(spec=DatabasePool)
    db.health_check.return_value = True
    db.fetch.return_value = []
    db.fetchrow.return_value = None
    db.fetchval.return_value = None
    db.execute.return_value = "INSERT 0 1"
    db.executemany.return_value = None
    return db


@pytest.fixture
def mock_redis() -> AsyncMock:
    redis = AsyncMock(spec=RedisClient)
    redis.health_check.return_value = True
    redis.get.return_value = None
    redis.set.return_value = None
    redis.publish.return_value = 1
    return redis


@pytest.fixture
def task_runner() -> TaskRunner:
    return TaskRunner()


@pytest.fixture
def sample_trace_payload() -> dict:
    now = datetime.now(UTC).isoformat()
    return {
        "id": str(uuid4()),
        "agent_name": "test_agent",
        "status": "completed",
        "started_at": now,
        "ended_at": now,
        "metadata": {"test": True},
        "total_tokens": 150,
        "total_cost_usd": 0.003,
        "model_used": "gpt-4",
        "spans": [
            {
                "id": str(uuid4()),
                "name": "llm_call_1",
                "span_type": "llm_call",
                "started_at": now,
                "ended_at": now,
                "input_data": {"prompt": "test input"},
                "output_data": {"response": "test output"},
                "tokens_used": 150,
                "model": "gpt-4",
                "metadata": {},
            }
        ],
    }


@pytest.fixture(autouse=True)
def fresh_model_slots(monkeypatch):
    """A semaphore belongs to the event loop where it first waited, and every test has its own."""
    from dexora.server.core.config import settings
    from dexora.server.engines import why

    monkeypatch.setattr(why, "_slots", asyncio.Semaphore(settings.xai_max_concurrent))
