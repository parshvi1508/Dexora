"""Tests for async task runner and retry logic."""

import asyncio

import pytest

from dexora.server.core.tasks import TaskRunner, retry


class TestTaskRunner:
    @pytest.mark.asyncio
    async def test_submit_and_complete(self) -> None:
        runner = TaskRunner()

        async def work() -> None:
            await asyncio.sleep(0.01)

        tid = runner.submit("test", work())
        assert runner.active_count == 1
        await asyncio.sleep(0.1)
        rec = runner.get(tid)
        assert rec is not None
        assert rec["status"] == "completed"

    @pytest.mark.asyncio
    async def test_submit_failure(self) -> None:
        runner = TaskRunner()

        async def failing() -> None:
            raise ValueError("boom")

        tid = runner.submit("fail", failing())
        await asyncio.sleep(0.1)
        rec = runner.get(tid)
        assert rec is not None
        assert rec["status"] == "failed"
        assert rec["error"] == "boom"

    @pytest.mark.asyncio
    async def test_cancel(self) -> None:
        runner = TaskRunner()

        async def long_task() -> None:
            await asyncio.sleep(10)

        tid = runner.submit("long", long_task())
        assert await runner.cancel(tid) is True

    @pytest.mark.asyncio
    async def test_shutdown(self) -> None:
        runner = TaskRunner()

        async def work() -> None:
            await asyncio.sleep(0.01)

        runner.submit("t1", work())
        runner.submit("t2", work())
        await runner.shutdown(timeout=1.0)

    def test_get_unknown_task(self) -> None:
        runner = TaskRunner()
        assert runner.get("nonexistent") is None


class TestRetryDecorator:
    @pytest.mark.asyncio
    async def test_succeeds_first_try(self) -> None:
        call_count = 0

        @retry(max_retries=3, backoff=0.01)
        async def good() -> str:
            nonlocal call_count
            call_count += 1
            return "ok"

        result = await good()
        assert result == "ok"
        assert call_count == 1

    @pytest.mark.asyncio
    async def test_retries_then_succeeds(self) -> None:
        call_count = 0

        @retry(max_retries=3, backoff=0.01)
        async def flaky() -> str:
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise ConnectionError("transient")
            return "ok"

        result = await flaky()
        assert result == "ok"
        assert call_count == 3

    @pytest.mark.asyncio
    async def test_exhausts_retries(self) -> None:
        @retry(max_retries=2, backoff=0.01)
        async def always_fail() -> None:
            raise ValueError("permanent")

        with pytest.raises(ValueError, match="permanent"):
            await always_fail()
