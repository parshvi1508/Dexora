"""Integration tests for the Redis Streams trace-dispatch transport (ADR-063).

Uses a real Redis instance (REDIS_URL) since XREADGROUP/XAUTOCLAIM/XACK semantics
are not worth faking with mocks. Each test uses its own randomly-named stream so
tests don't interfere with each other or with the app's own `trace:new` stream.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from unittest.mock import patch

import pytest
import pytest_asyncio

from dexora.server.core.config import Settings
from dexora.server.core.redis import RedisClient
from dexora.server.pipeline import subscribe_and_process

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
GROUP = "trace-processors-test"


@pytest_asyncio.fixture
async def redis_client(needs_redis) -> AsyncIterator[RedisClient]:
    settings = Settings(redis_url=REDIS_URL)
    client = RedisClient(settings)
    await client.connect(retries=2, backoff=0.3)
    yield client
    await client.disconnect()


def _stream_name() -> str:
    return f"test:stream:{uuid.uuid4().hex[:8]}"


class TestDurabilityAcrossCrash:
    """A message read but not acked before a worker 'crash' must not be lost."""

    @pytest.mark.asyncio
    async def test_crash_before_ack_is_reprocessed_by_fresh_consumer(
        self, redis_client: RedisClient
    ) -> None:
        stream = _stream_name()
        trace_id = str(uuid.uuid4())

        await redis_client.ensure_group(stream, GROUP)
        entry_id = await redis_client.xadd(stream, {"trace_id": trace_id})
        assert entry_id

        # worker-1 reads the message (now pending/unacked) and then "crashes" —
        # it never calls _process_trace and never acks.
        entries = await redis_client.xreadgroup(stream, GROUP, "worker-1", count=10, block_ms=100)
        assert [e[0] for e in entries] == [entry_id]

        processed_ids: list[str] = []

        async def fake_process_trace(db, redis, tid, blob=None):
            processed_ids.append(tid)

        with patch("dexora.server.pipeline._process_trace", fake_process_trace):
            task = asyncio.create_task(
                subscribe_and_process(
                    None,
                    redis_client,
                    stream=stream,
                    group=GROUP,
                    consumer="worker-2",
                    claim_idle_ms=0,
                )
            )
            try:
                await asyncio.wait_for(_until(lambda: processed_ids), timeout=5)
                await asyncio.sleep(0.2)  # time to acknowledge, or to wrongly start it again
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        assert processed_ids == [trace_id]

        pending = await redis_client.client.xpending(stream, GROUP)
        assert pending["pending"] == 0

        await redis_client.client.delete(stream)

    @pytest.mark.asyncio
    async def test_message_not_lost_if_never_read_before_restart(
        self, redis_client: RedisClient
    ) -> None:
        """A message published while no consumer is running (pure pub/sub would
        drop this silently) is still there, unclaimed, for the next consumer."""
        stream = _stream_name()
        trace_id = str(uuid.uuid4())

        await redis_client.ensure_group(stream, GROUP)
        await redis_client.xadd(stream, {"trace_id": trace_id})

        processed_ids: list[str] = []

        async def fake_process_trace(db, redis, tid, blob=None):
            processed_ids.append(tid)

        with patch("dexora.server.pipeline._process_trace", fake_process_trace):
            task = asyncio.create_task(
                subscribe_and_process(
                    None, redis_client, stream=stream, group=GROUP, consumer="worker-1"
                )
            )
            try:
                await asyncio.wait_for(_until(lambda: processed_ids), timeout=5)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        assert processed_ids == [trace_id]
        await redis_client.client.delete(stream)


class TestBoundedConcurrency:
    @pytest.mark.asyncio
    async def test_concurrent_processing_never_exceeds_max_concurrent(
        self, redis_client: RedisClient
    ) -> None:
        stream = _stream_name()
        max_concurrent = 4
        n_messages = 20

        await redis_client.ensure_group(stream, GROUP)
        for _ in range(n_messages):
            await redis_client.xadd(stream, {"trace_id": str(uuid.uuid4())})

        current = 0
        peak = 0
        completed = 0
        lock = asyncio.Lock()

        async def fake_process_trace(db, redis, tid, blob=None):
            nonlocal current, peak, completed
            async with lock:
                current += 1
                peak = max(peak, current)
            await asyncio.sleep(0.1)
            async with lock:
                current -= 1
                completed += 1

        with patch("dexora.server.pipeline._process_trace", fake_process_trace):
            task = asyncio.create_task(
                subscribe_and_process(
                    None,
                    redis_client,
                    stream=stream,
                    group=GROUP,
                    consumer="worker-1",
                    max_concurrent=max_concurrent,
                )
            )
            try:
                await asyncio.wait_for(_until(lambda: completed >= n_messages), timeout=10)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        assert completed == n_messages
        assert peak <= max_concurrent
        assert peak > 1  # proves it's not serialized

        await redis_client.client.delete(stream)


async def _until(predicate, interval: float = 0.02) -> None:
    while not predicate():
        await asyncio.sleep(interval)
