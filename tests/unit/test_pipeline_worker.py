"""The stream worker's own logic, on an in-memory stream. Real Redis: test_pipeline_streams.py."""

from __future__ import annotations

import asyncio

import pytest

from dexora.server import pipeline
from dexora.server.core.tasks import TaskRunner


class FakeStream:
    """Just enough of a Redis stream: unread entries, and entries read but not acknowledged."""

    available = True

    def __init__(self, count: int) -> None:
        self.unread = [(str(i), {"data": f'{{"trace_id": "t{i}"}}'}) for i in range(count)]
        self.pending: dict[str, dict] = {}
        self.dlq: list[dict] = []
        self.failures = 0
        self.added: list[dict] = []

    async def ensure_group(self, stream, group) -> None:
        if self.failures:
            self.failures -= 1
            raise ConnectionError("redis is down")

    async def xreadgroup(self, stream, group, consumer, count, block_ms):
        taken, self.unread = self.unread[:count], self.unread[count:]
        self.pending.update(taken)
        await asyncio.sleep(0.001)
        return taken

    async def xautoclaim(self, stream, group, consumer, min_idle_ms, count):
        return list(self.pending.items())[:count] if min_idle_ms == 0 else []

    async def xack(self, stream, group, entry_id) -> None:
        self.pending.pop(entry_id, None)

    async def xadd(self, stream, data) -> str:
        if self.failures:
            raise ConnectionError("redis is down")
        self.added.append(data)
        return "1"

    async def push_dlq(self, queue, data) -> None:
        self.dlq.append(data)


@pytest.fixture
def seen(monkeypatch) -> list[str]:
    done: list[str] = []

    async def process(db, redis, trace_id, blob=None) -> None:
        await asyncio.sleep(0.005)
        if trace_id == "t1":
            raise ValueError("bad trace")
        done.append(trace_id)

    monkeypatch.setattr(pipeline, "_process_trace", process)
    return done


async def run_until(redis, condition, **kw) -> None:
    task = asyncio.create_task(pipeline.subscribe_and_process(None, redis, **kw))
    try:
        async with asyncio.timeout(5):
            while not condition():
                await asyncio.sleep(0.005)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_processes_all_and_sends_failures_to_the_dead_letter_queue(seen) -> None:
    redis = FakeStream(20)
    await run_until(redis, lambda: len(seen) == 19 and not redis.pending, max_concurrent=4)
    assert [e["task_type"] for e in redis.dlq] == ["trace_dispatch"]


async def test_shutdown_leaves_unfinished_entries_for_the_next_worker(monkeypatch) -> None:
    async def forever(*args) -> None:
        await asyncio.sleep(60)

    monkeypatch.setattr(pipeline, "_process_trace", forever)
    redis = FakeStream(3)
    await run_until(redis, lambda: len(redis.pending) == 3)
    assert len(redis.pending) == 3 and not redis.dlq


async def test_takes_over_entries_of_a_dead_worker(seen) -> None:
    redis = FakeStream(1)
    await redis.xreadgroup("s", "g", "dead", 1, 0)
    await run_until(redis, lambda: seen == ["t0"], claim_idle_ms=0, max_concurrent=1)
    assert not redis.unread


async def test_does_not_claim_its_own_running_jobs(seen) -> None:
    redis = FakeStream(1)
    await redis.xreadgroup("s", "g", "dead", 1, 0)
    await run_until(redis, lambda: not redis.pending, claim_idle_ms=0, max_concurrent=5)
    assert seen == ["t0"]


async def test_survives_a_redis_outage(seen, monkeypatch) -> None:
    sleep = asyncio.sleep
    monkeypatch.setattr(pipeline.asyncio, "sleep", lambda s: sleep(min(s, 0.01)))
    redis = FakeStream(1)
    redis.failures = 2
    await run_until(redis, lambda: seen == ["t0"])


async def test_dispatch_prefers_the_stream_and_falls_back_to_this_process(seen) -> None:
    runner, redis = TaskRunner(), FakeStream(0)
    event = {"trace_id": "t0", "status": "completed"}
    await pipeline.dispatch_trace(None, redis, None, runner, event | {"status": "running"})
    assert redis.added == [] and runner.active_count == 0
    await pipeline.dispatch_trace(None, redis, None, runner, event)
    assert redis.added == [{"trace_id": "t0"}] and runner.active_count == 0
    redis.failures = 1
    await pipeline.dispatch_trace(None, redis, None, runner, event)
    await runner.shutdown()
    assert seen == ["t0"]
