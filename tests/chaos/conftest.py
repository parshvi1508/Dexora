"""Chaos test fixtures: app with manually-initialized state for failure simulation."""

from __future__ import annotations

import os
from typing import AsyncIterator
from unittest.mock import AsyncMock

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from dexora.server.core.config import Settings
from dexora.server.core.db import DatabasePool
from dexora.server.core.redis import RedisClient
from dexora.server.core.tasks import TaskRunner


@pytest_asyncio.fixture
async def app_client() -> AsyncIterator[tuple]:
    """Returns (client, app) with manually initialized state.

    ASGITransport doesn't run lifespan, so we set up state directly.
    This lets tests manipulate db/redis to simulate failures.
    """
    os.environ["DEBUG"] = "true"

    from dexora.server.main import create_app
    app = create_app()

    # Manually init state (lifespan won't run via ASGITransport)
    settings = Settings(
        database_url=os.getenv("DATABASE_URL", "postgresql://dexora:dexora@localhost:5432/dexora"),
        redis_url=os.getenv("REDIS_URL", "redis://localhost:6379/0"),
    )
    db = DatabasePool(settings)
    redis = RedisClient(settings)
    task_runner = TaskRunner()

    db_ok = await db.connect(retries=2, backoff=0.5)
    await redis.connect(retries=2, backoff=0.5)

    if db_ok:
        try:
            from pathlib import Path
            import asyncpg
            conn = await asyncpg.connect(settings.database_url)
            try:
                await conn.execute("""
                    CREATE TABLE IF NOT EXISTS _migrations (
                        name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ DEFAULT now()
                    )
                """)
                applied = {r["name"] for r in await conn.fetch("SELECT name FROM _migrations")}
                migrations_dir = Path(__file__).parent.parent.parent / "migrations"
                for sql_file in sorted(migrations_dir.glob("*.sql")):
                    if sql_file.name not in applied:
                        async with conn.transaction():
                            await conn.execute(sql_file.read_text(encoding="utf-8"))
                            await conn.execute("INSERT INTO _migrations (name) VALUES ($1)", sql_file.name)
            finally:
                await conn.close()
        except Exception:
            pass

    app.state.db = db
    app.state.redis = redis
    app.state.task_runner = task_runner

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, app

    await task_runner.shutdown()
    await redis.disconnect()
    await db.disconnect()
