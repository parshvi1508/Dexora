"""Fixtures for suites that use a real Postgres, and Redis when REDIS_URL is set."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Awaitable, Callable

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from dexora.server.core.auth import create_api_key
from dexora.server.core.blob import BlobStore, R2Config
from dexora.server.core.config import Settings
from dexora.server.core.db import DatabasePool
from dexora.server.core.redis import RedisClient
from dexora.server.core.tasks import TaskRunner
from tests.dbsafety import migrate_and_clean, test_database_url


@pytest_asyncio.fixture
async def app() -> AsyncIterator:
    url = test_database_url()
    await migrate_and_clean(url)
    from dexora.server.main import create_app

    app = create_app()
    redis_url = os.getenv("REDIS_URL", "")
    conf = Settings(
        database_url=url, redis_url=redis_url or "redis://unused", db_pool_min=1, db_pool_max=8
    )
    db, redis = DatabasePool(conf), RedisClient(conf)
    assert await db.connect(retries=2, backoff=0.5)
    if redis_url:
        assert await redis.connect(retries=2, backoff=0.5)
    app.state.db, app.state.redis = db, redis
    app.state.blob = BlobStore(R2Config("", "", "", ""))
    app.state.task_runner = TaskRunner()
    yield app
    await app.state.task_runner.shutdown()
    await redis.disconnect()
    await db.disconnect()


@pytest_asyncio.fixture
async def client(app) -> AsyncIterator[AsyncClient]:
    """Client using an admin key."""
    key = await create_api_key(app.state.db, "admin", "tests")
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", headers={"X-API-Key": key}
    ) as ac:
        yield ac


@pytest.fixture
def make_api_key(app) -> Callable[..., Awaitable[str]]:
    async def make(scope: str = "admin", tenant_id: str = "default") -> str:
        return await create_api_key(
            app.state.db, scope, f"{tenant_id}-{scope}", tenant_id=tenant_id
        )

    return make


@pytest.fixture
def needs_redis() -> None:
    if not os.getenv("REDIS_URL"):
        pytest.skip("set REDIS_URL to run")
