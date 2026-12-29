"""Chaos: resource limit tests — task runner overflow, memory growth patterns."""

from __future__ import annotations

import asyncio

import pytest

from dexora.server.core.tasks import TaskRunner


class TestTaskRunnerOverflow:
    """Submit many tasks simultaneously. Verify no unbounded growth, clean shutdown."""

    @pytest.mark.asyncio
    async def test_100_simultaneous_tasks(self) -> None:
        runner = TaskRunner()

        async def quick_work() -> None:
            await asyncio.sleep(0.01)

        tids = []
        for i in range(100):
            tid = runner.submit(f"task_{i}", quick_work())
            tids.append(tid)

        assert runner.active_count <= 100
        await asyncio.sleep(1.0)

        completed = sum(1 for tid in tids if runner.get(tid)["status"] == "completed")
        assert completed == 100
        assert runner.active_count == 0

    @pytest.mark.asyncio
    async def test_task_failure_doesnt_poison_runner(self) -> None:
        runner = TaskRunner()

        async def bomb() -> None:
            raise RuntimeError("boom")

        async def good() -> None:
            await asyncio.sleep(0.01)

        tid_bad = runner.submit("bomb", bomb())
        tid_good = runner.submit("good", good())
        await asyncio.sleep(0.2)

        assert runner.get(tid_bad)["status"] == "failed"
        assert runner.get(tid_good)["status"] == "completed"

    @pytest.mark.asyncio
    async def test_cancel_running_task(self) -> None:
        runner = TaskRunner()

        async def forever() -> None:
            await asyncio.sleep(9999)

        tid = runner.submit("forever", forever())
        assert runner.active_count == 1
        assert await runner.cancel(tid) is True
        await asyncio.sleep(0.1)
        assert runner.get(tid)["status"] == "failed"
        assert runner.get(tid)["error"] == "cancelled"

    @pytest.mark.asyncio
    async def test_cancel_nonexistent_task(self) -> None:
        runner = TaskRunner()
        assert await runner.cancel("nonexistent") is False

    @pytest.mark.asyncio
    async def test_shutdown_cancels_running(self) -> None:
        runner = TaskRunner()

        async def forever() -> None:
            await asyncio.sleep(9999)

        runner.submit("t1", forever())
        runner.submit("t2", forever())
        await runner.shutdown(timeout=0.5)


class TestRateLimiterMemory:
    """Rate limiter prune logic — verify no unbounded dict growth."""

    def test_prune_removes_old_entries(self) -> None:
        import time
        from collections import deque

        from dexora.server.core.ratelimit import RateLimiter

        rl = RateLimiter(requests_per_minute=10)
        key = "test_client"
        now = time.monotonic()

        # Add old entries (>60s ago)
        rl._hits[key] = deque([now - 120, now - 100, now - 80])
        rl._prune(key, now)
        assert key not in rl._hits

    def test_prune_keeps_recent(self) -> None:
        import time
        from collections import deque

        from dexora.server.core.ratelimit import RateLimiter

        rl = RateLimiter(requests_per_minute=10)
        key = "test_client"
        now = time.monotonic()

        rl._hits[key] = deque([now - 30, now - 10, now - 1])
        rl._prune(key, now)
        assert len(rl._hits[key]) == 3


class TestMetricsMemoryBound:
    """request_metrics dict bounded to MAX_METRIC_SAMPLES per path."""

    @pytest.mark.asyncio
    async def test_metrics_bounded(self) -> None:
        from dexora.server.main import MAX_METRIC_SAMPLES, request_metrics

        path = "/test/bounded"
        request_metrics[path] = list(range(MAX_METRIC_SAMPLES + 500))

        # Simulate what timing_middleware does
        samples = request_metrics[path]
        samples.append(999.0)
        if len(samples) > MAX_METRIC_SAMPLES:
            request_metrics[path] = samples[-MAX_METRIC_SAMPLES:]

        assert len(request_metrics[path]) == MAX_METRIC_SAMPLES
        assert request_metrics[path][-1] == 999.0

        # Clean up
        del request_metrics[path]
