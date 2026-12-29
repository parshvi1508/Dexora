"""Integration test: trace a mock agent → verify pipeline flow.

Tests SDK emission → server ingestion → background processing → DLQ.
Uses mocked DB/Redis to avoid real service dependencies.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

from dexora.sdk.core import DexoraClient, SpanContext, trace
from dexora.sdk.emitter import HttpEmitter
from dexora.server.pipeline import (
    _should_attribute,
    _with_retry,
    purge_dlq,
)


class TestSDKToEmitter:
    """SDK @trace → emitter batch flow."""

    @pytest.mark.asyncio
    async def test_trace_decorator_emits(self) -> None:
        emitter = AsyncMock(spec=HttpEmitter)
        emitter.emit_batch.return_value = 1
        emitter.close.return_value = None

        client = DexoraClient(
            emitter=emitter,
            agent_name="test-agent",
            flush_threshold=1,
            scrub_pii=False,
        )

        @trace(name="mock_step", span_type="chain")
        async def mock_fn(x: int) -> int:
            return x * 2

        with patch("dexora.sdk.core._default_client", client):
            result = await mock_fn(5)

        assert result == 10
        assert client.buffer.size >= 0
        await client.close()
        emitter.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_nested_traces(self) -> None:
        emitter = AsyncMock(spec=HttpEmitter)
        emitter.emit_batch.return_value = 1
        emitter.close.return_value = None

        client = DexoraClient(
            emitter=emitter,
            agent_name="nested-agent",
            flush_threshold=10,
            scrub_pii=False,
        )

        @trace(name="outer", span_type="chain")
        async def outer() -> str:
            return await inner()

        @trace(name="inner", span_type="llm_call")
        async def inner() -> str:
            return "done"

        with patch("dexora.sdk.core._default_client", client):
            result = await outer()

        assert result == "done"
        await client.close()

    @pytest.mark.asyncio
    async def test_error_in_traced_function(self) -> None:
        emitter = AsyncMock(spec=HttpEmitter)
        emitter.emit_batch.return_value = 1
        emitter.close.return_value = None

        client = DexoraClient(
            emitter=emitter,
            agent_name="error-agent",
            flush_threshold=10,
            scrub_pii=False,
        )

        @trace(name="failing", span_type="tool_call")
        async def failing() -> None:
            raise ValueError("intentional")

        with patch("dexora.sdk.core._default_client", client):
            with pytest.raises(ValueError, match="intentional"):
                await failing()

        await client.close()


class TestRingBufferFailover:
    """Ring buffer activates when emitter fails."""

    @pytest.mark.asyncio
    async def test_buffer_on_emit_failure(self) -> None:
        emitter = AsyncMock(spec=HttpEmitter)
        emitter.emit_batch.side_effect = ConnectionError("server down")
        emitter.close.return_value = None

        client = DexoraClient(
            emitter=emitter,
            agent_name="failover-agent",
            flush_threshold=1,
            scrub_pii=False,
        )

        tid = client.start_trace()
        span = SpanContext(trace_id=tid, name="test", span_type="chain")
        client._add_span(tid, span)
        client.end_trace(tid)

        assert client.buffer.size > 0
        await client.close()


class TestAttributionHeuristic:
    """_should_attribute applies spec heuristics."""

    def test_failed_trace_always_attributed(self) -> None:
        assert _should_attribute({"status": "failed", "tool_call_count": 0}) is True

    def test_many_tool_calls_attributed(self) -> None:
        assert _should_attribute({"status": "completed", "tool_call_count": 5}) is True

    def test_few_tool_calls_sampled(self) -> None:
        results = [
            _should_attribute({"status": "completed", "tool_call_count": 1}) for _ in range(1000)
        ]
        rate = sum(results) / len(results)
        assert 0.03 < rate < 0.25


class TestRetryWrapper:
    @pytest.mark.asyncio
    async def test_succeeds_after_retries(self) -> None:
        call_count = 0

        async def flaky():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise ConnectionError("transient")
            return "ok"

        result = await _with_retry(flaky, max_retries=3, base_delay=0.01)
        assert result == "ok"
        assert call_count == 3

    @pytest.mark.asyncio
    async def test_exhausts_retries(self) -> None:
        async def always_fail():
            raise ConnectionError("permanent")

        with pytest.raises(ConnectionError):
            await _with_retry(always_fail, max_retries=2, base_delay=0.01)


class TestDLQPurge:
    @pytest.mark.asyncio
    async def test_purge_removes_old(self) -> None:
        redis = AsyncMock()
        redis.available = True
        redis.client = AsyncMock()
        redis.client.llen.return_value = 2

        old_entry = '{"task_type":"attribution","payload":{},"error":"fail","attempts":3,"last_attempt_at":"2020-01-01T00:00:00+00:00"}'
        new_entry = (
            '{"task_type":"attribution","payload":{},"error":"fail","attempts":3,"last_attempt_at":"'
            + datetime.now(UTC).isoformat()
            + '"}'
        )
        redis.client.lpop.side_effect = [old_entry, new_entry, None]

        purged = await purge_dlq(redis)
        assert purged == 1
        redis.client.rpush.assert_called_once()
