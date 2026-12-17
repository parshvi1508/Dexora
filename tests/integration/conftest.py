"""Integration test fixtures: real DB + Redis, test client."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import AsyncIterator

import asyncpg
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from dexora.server.core.config import Settings
from dexora.server.core.db import DatabasePool
from dexora.server.core.redis import RedisClient
from dexora.server.core.tasks import TaskRunner

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://dexora:dexora@localhost:5432/dexora")
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture(scope="session")
async def _run_migrations():
    conn = await asyncpg.connect(DATABASE_URL)
    try:
        migrations_dir = Path(__file__).parent.parent.parent / "migrations"
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS _migrations (
                name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ DEFAULT now()
            )
        """)
        applied = {r["name"] for r in await conn.fetch("SELECT name FROM _migrations")}
        for sql_file in sorted(migrations_dir.glob("*.sql")):
            if sql_file.name not in applied:
                async with conn.transaction():
                    await conn.execute(sql_file.read_text(encoding="utf-8"))
                    await conn.execute("INSERT INTO _migrations (name) VALUES ($1)", sql_file.name)
    finally:
        await conn.close()


@pytest_asyncio.fixture(scope="session")
async def _clean_db(_run_migrations):
    conn = await asyncpg.connect(DATABASE_URL)
    try:
        await conn.execute("DELETE FROM drift_alerts")
        await conn.execute("DELETE FROM drift_baselines")
        await conn.execute("DELETE FROM attributions")
        await conn.execute("DELETE FROM spans")
        await conn.execute("DELETE FROM traces")
    finally:
        await conn.close()


@pytest_asyncio.fixture
async def client(_clean_db) -> AsyncIterator[AsyncClient]:
    os.environ["DATABASE_URL"] = DATABASE_URL
    os.environ["REDIS_URL"] = REDIS_URL
    os.environ["DEBUG"] = "true"

    from dexora.server.main import create_app
    app = create_app()

    settings = Settings(database_url=DATABASE_URL, redis_url=REDIS_URL)
    db = DatabasePool(settings)
    redis = RedisClient(settings)
    task_runner = TaskRunner()

    await db.connect(retries=3, backoff=0.5)
    await redis.connect(retries=3, backoff=0.5)

    app.state.db = db
    app.state.redis = redis
    app.state.task_runner = task_runner

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    await task_runner.shutdown()
    await redis.disconnect()
    await db.disconnect()
