"""The package entry points, and running on hosts where an idle database must stay asleep."""

from __future__ import annotations

import asyncio
import subprocess
import sys

import pytest
from httpx import ASGITransport, AsyncClient

import dexora
from dexora import cli
from dexora.server import checks
from dexora.server.core.config import Settings, settings
from dexora.server.core.dsn import asyncpg_dsn
from dexora.server.core.redis import RedisClient


def test_top_level_imports_do_not_need_the_server_extra() -> None:
    code = (
        "import sys; from dexora import init, log_rag, trace; "
        "print([m for m in ('fastapi', 'asyncpg', 'pydantic', 'redis') if m in sys.modules])"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_cli_version(monkeypatch, capsys) -> None:
    monkeypatch.setattr(sys, "argv", ["dexora", "--version"])
    assert cli.main() == 0
    assert capsys.readouterr().out.strip() == dexora.__version__


@pytest.mark.parametrize("args", [[], ["--help"]])
def test_cli_help_needs_no_extra(monkeypatch, capsys, args) -> None:
    monkeypatch.setattr(sys, "argv", ["dexora", *args])
    monkeypatch.setitem(sys.modules, "dexora.server.cli", None)
    assert cli.main() == 0
    assert "dexora[server]" in capsys.readouterr().out


def test_cli_without_server_extra_says_what_to_install(monkeypatch, capsys) -> None:
    monkeypatch.setattr(sys, "argv", ["dexora", "list-keys"])
    monkeypatch.setitem(sys.modules, "dexora.server.cli", None)
    assert cli.main() == 1
    assert "dexora[server]" in capsys.readouterr().err


class Queue:
    """Counts how often the worker looks for work."""

    def __init__(self) -> None:
        self.looks = 0
        self.jobs = 0

    async def step(self) -> bool:
        self.looks += 1
        if self.jobs:
            self.jobs -= 1
            return True
        return False


async def _until(condition, timeout: float = 5.0) -> None:
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.005)


@pytest.fixture
async def queue(monkeypatch):
    monkeypatch.setattr(settings, "check_poll_seconds", 0.01)
    monkeypatch.setattr(settings, "check_idle_poll_seconds", 3600.0)
    q = Queue()
    task = asyncio.create_task(checks.poll("test", q.step))
    yield q
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert not checks._wakeups


async def test_idle_worker_backs_off(queue: Queue) -> None:
    await asyncio.sleep(0.6)
    # Doubling from 10 ms gives about 6 looks. A fixed pause would give about 60.
    assert 3 <= queue.looks <= 10


async def test_new_work_wakes_an_idle_worker(queue: Queue) -> None:
    await asyncio.sleep(0.7)  # the next look is now far more than 100 ms away
    queue.jobs = 3
    checks.wake_workers()
    await _until(lambda: queue.jobs == 0, timeout=0.2)


async def test_work_that_arrives_during_a_look_is_not_missed(monkeypatch) -> None:
    monkeypatch.setattr(settings, "check_poll_seconds", 60.0)
    looks = 0

    async def step() -> bool:
        nonlocal looks
        looks += 1
        if looks == 1:
            checks.wake_workers()
        return False

    task = asyncio.create_task(checks.poll("test", step))
    await _until(lambda: looks == 2, timeout=1.0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


class FakeDB:
    def __init__(self, up: bool = True) -> None:
        self.up, self.queries = up, 0

    async def health_check(self) -> bool:
        self.queries += 1
        return self.up


def _app(redis_url: str, db: FakeDB):
    from dexora.server.core.tasks import TaskRunner
    from dexora.server.main import create_app

    app = create_app()
    app.state.db = db
    app.state.redis = RedisClient(Settings(redis_url=redis_url))
    app.state.task_runner = TaskRunner()
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def test_live_does_not_touch_the_database() -> None:
    db = FakeDB(up=False)
    async with _app("", db) as c:
        r = await c.get("/api/v1/live")
    assert (r.status_code, r.json()["status"], db.queries) == (200, "alive", 0)


@pytest.mark.parametrize(
    ("redis_url", "status", "redis"),
    [("", "healthy", "off"), ("redis://localhost:59999", "degraded", "down")],
)
async def test_health_without_redis(redis_url: str, status: str, redis: str) -> None:
    async with _app(redis_url, FakeDB()) as c:
        r = await c.get("/api/v1/health")
    assert (r.status_code, r.json()["status"], r.json()["redis"]) == (200, status, redis)


async def test_empty_redis_url_never_connects() -> None:
    assert await RedisClient(Settings(redis_url="")).connect(retries=3) is False


async def test_neon_pooler_urls(monkeypatch) -> None:
    import asyncpg

    from dexora.server.core.db import DatabasePool
    from migrations.migrate import run_migrations

    seen: dict = {}

    async def create_pool(url, **kw):
        seen["cache"] = kw["statement_cache_size"]

    class Stop(Exception):
        pass

    async def connect(url):
        seen["url"] = url
        raise Stop

    monkeypatch.setattr(asyncpg, "create_pool", create_pool)
    monkeypatch.setattr(asyncpg, "connect", connect)
    pooled = "postgresql://u:p@ep-x-1-pooler.ap-southeast-1.aws.neon.tech/neondb"
    await DatabasePool(Settings(database_url=pooled)).connect(retries=0)
    assert seen["cache"] == 0
    await DatabasePool(Settings(database_url=pooled.replace("-pooler", ""))).connect(retries=0)
    assert seen["cache"] == 100
    with pytest.raises(Stop):
        await run_migrations(pooled)
    assert seen["url"] == "postgresql://u:p@ep-x-1.ap-southeast-1.aws.neon.tech/neondb"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "postgresql://u:p%40s@h.neon.tech/db?sslmode=require&channel_binding=require",
            "postgresql://u:p%40s@h.neon.tech/db?sslmode=require",
        ),
        ("postgresql://u:p@h/db?channel_binding=require", "postgresql://u:p@h/db"),
        ("postgresql://u:p@h:5432/db\n", "postgresql://u:p@h:5432/db"),
    ],
)
def test_neon_url_is_made_safe_for_asyncpg(url: str, expected: str) -> None:
    assert asyncpg_dsn(url) == expected
