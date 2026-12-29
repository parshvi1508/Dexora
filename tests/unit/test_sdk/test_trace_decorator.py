"""Tests for @trace decorator: captures input, output, timing, span_id."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from dexora.sdk.core import DexoraClient, trace
from dexora.sdk.emitter import HttpEmitter


def _make_spy(captured_list, key="dict"):
    """Create a spy for DexoraClient._add_span that works with __slots__."""
    orig = DexoraClient._add_span

    def spy(self, tid, span):
        if key == "dict":
            captured_list.append(span.to_dict())
        elif key == "id":
            captured_list.append(span.span_id)
        orig(self, tid, span)

    return spy


class TestTraceDecoratorAsync:
    @pytest.mark.asyncio
    async def test_captures_return_value(self) -> None:
        emitter = AsyncMock(spec=HttpEmitter)
        emitter.emit_batch.return_value = 1
        emitter.close.return_value = None
        client = DexoraClient(
            emitter=emitter, agent_name="test", flush_threshold=100, scrub_pii=False
        )

        @trace(name="add", span_type="chain")
        async def add(a: int, b: int) -> int:
            return a + b

        with patch("dexora.sdk.core._default_client", client):
            result = await add(3, 4)

        assert result == 7
        await client.close()

    @pytest.mark.asyncio
    async def test_captures_input_data(self) -> None:
        emitter = AsyncMock(spec=HttpEmitter)
        emitter.emit_batch.return_value = 1
        emitter.close.return_value = None
        client = DexoraClient(
            emitter=emitter, agent_name="test", flush_threshold=100, scrub_pii=False
        )
        captured_spans: list[dict] = []

        @trace(name="greet", span_type="llm_call", capture_input=True)
        async def greet(name: str) -> str:
            return f"hello {name}"

        with (
            patch("dexora.sdk.core._default_client", client),
            patch.object(DexoraClient, "_add_span", _make_spy(captured_spans)),
        ):
            await greet("world")

        assert len(captured_spans) == 1
        assert captured_spans[0]["input_data"] is not None
        assert captured_spans[0]["name"] == "greet"
        assert captured_spans[0]["span_type"] == "llm_call"
        await client.close()

    @pytest.mark.asyncio
    async def test_captures_output_data(self) -> None:
        emitter = AsyncMock(spec=HttpEmitter)
        emitter.emit_batch.return_value = 1
        emitter.close.return_value = None
        client = DexoraClient(
            emitter=emitter, agent_name="test", flush_threshold=100, scrub_pii=False
        )
        captured: list[dict] = []

        @trace(name="compute", span_type="chain", capture_output=True)
        async def compute() -> dict:
            return {"answer": 42}

        with (
            patch("dexora.sdk.core._default_client", client),
            patch.object(DexoraClient, "_add_span", _make_spy(captured)),
        ):
            await compute()

        assert captured[0]["output_data"] is not None
        await client.close()

    @pytest.mark.asyncio
    async def test_span_has_timing(self) -> None:
        emitter = AsyncMock(spec=HttpEmitter)
        emitter.emit_batch.return_value = 1
        emitter.close.return_value = None
        client = DexoraClient(
            emitter=emitter, agent_name="test", flush_threshold=100, scrub_pii=False
        )
        captured: list[dict] = []

        @trace(name="slow", span_type="chain")
        async def slow() -> None:
            await asyncio.sleep(0.05)

        with (
            patch("dexora.sdk.core._default_client", client),
            patch.object(DexoraClient, "_add_span", _make_spy(captured)),
        ):
            await slow()

        span = captured[0]
        assert span["started_at"] is not None
        assert span["ended_at"] is not None
        assert span["metadata"]["duration_ms"] >= 40
        await client.close()

    @pytest.mark.asyncio
    async def test_span_has_unique_id(self) -> None:
        emitter = AsyncMock(spec=HttpEmitter)
        emitter.emit_batch.return_value = 1
        emitter.close.return_value = None
        client = DexoraClient(
            emitter=emitter, agent_name="test", flush_threshold=100, scrub_pii=False
        )
        ids: list[str] = []

        @trace(name="op", span_type="chain")
        async def op() -> None:
            pass

        with (
            patch("dexora.sdk.core._default_client", client),
            patch.object(DexoraClient, "_add_span", _make_spy(ids, key="id")),
        ):
            await op()
            await op()

        assert len(ids) == 2
        assert ids[0] != ids[1]
        await client.close()

    @pytest.mark.asyncio
    async def test_error_propagated(self) -> None:
        emitter = AsyncMock(spec=HttpEmitter)
        emitter.emit_batch.return_value = 1
        emitter.close.return_value = None
        client = DexoraClient(
            emitter=emitter, agent_name="test", flush_threshold=100, scrub_pii=False
        )

        @trace(name="boom", span_type="tool_call")
        async def boom() -> None:
            raise ValueError("kaboom")

        with patch("dexora.sdk.core._default_client", client):
            with pytest.raises(ValueError, match="kaboom"):
                await boom()
        await client.close()

    @pytest.mark.asyncio
    async def test_no_capture_input(self) -> None:
        emitter = AsyncMock(spec=HttpEmitter)
        emitter.emit_batch.return_value = 1
        emitter.close.return_value = None
        client = DexoraClient(
            emitter=emitter, agent_name="test", flush_threshold=100, scrub_pii=False
        )
        captured: list[dict] = []

        @trace(name="quiet", span_type="chain", capture_input=False)
        async def quiet(secret: str) -> str:
            return "ok"

        with (
            patch("dexora.sdk.core._default_client", client),
            patch.object(DexoraClient, "_add_span", _make_spy(captured)),
        ):
            await quiet("password123")

        assert captured[0]["input_data"] is None
        await client.close()


class TestTraceDecoratorSync:
    def test_sync_function_traced(self) -> None:
        emitter = AsyncMock(spec=HttpEmitter)
        client = DexoraClient(
            emitter=emitter, agent_name="test", flush_threshold=100, scrub_pii=False
        )

        @trace(name="sync_add", span_type="chain")
        def sync_add(a: int, b: int) -> int:
            return a + b

        with patch("dexora.sdk.core._default_client", client):
            result = sync_add(2, 3)

        assert result == 5
