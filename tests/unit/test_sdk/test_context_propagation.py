"""Tests for ContextVar isolation between concurrent traces."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from dexora.sdk.core import DexoraClient, _current_span, trace
from dexora.sdk.emitter import HttpEmitter


class TestContextPropagation:
    @pytest.mark.asyncio
    async def test_nested_spans_linked(self) -> None:
        """Parent-child span IDs linked correctly in nested traces."""
        emitter = AsyncMock(spec=HttpEmitter)
        emitter.emit_batch.return_value = 1
        emitter.close.return_value = None
        client = DexoraClient(
            emitter=emitter, agent_name="ctx", flush_threshold=100, scrub_pii=False
        )
        spans: list[dict] = []
        orig = DexoraClient._add_span

        def spy(self, tid, span):
            spans.append({"id": span.span_id, "parent": span.parent_span_id, "name": span.name})
            orig(self, tid, span)

        @trace(name="outer", span_type="chain")
        async def outer() -> str:
            return await inner()

        @trace(name="inner", span_type="llm_call")
        async def inner() -> str:
            return "done"

        with (
            patch("dexora.sdk.core._default_client", client),
            patch.object(DexoraClient, "_add_span", spy),
        ):
            await outer()

        assert len(spans) == 2
        inner_span = next(s for s in spans if s["name"] == "inner")
        outer_span = next(s for s in spans if s["name"] == "outer")
        assert inner_span["parent"] == outer_span["id"]
        assert outer_span["parent"] is None
        await client.close()

    @pytest.mark.asyncio
    async def test_concurrent_traces_isolated(self) -> None:
        """Two concurrent traces don't leak span context."""
        emitter = AsyncMock(spec=HttpEmitter)
        emitter.emit_batch.return_value = 1
        emitter.close.return_value = None
        client = DexoraClient(
            emitter=emitter, agent_name="ctx", flush_threshold=100, scrub_pii=False
        )
        trace_ids: list[str] = []

        @trace(name="worker", span_type="chain")
        async def worker(label: str) -> str:
            await asyncio.sleep(0.01)
            span = _current_span.get()
            if span:
                trace_ids.append(span.trace_id)
            return label

        with patch("dexora.sdk.core._default_client", client):
            await asyncio.gather(worker("A"), worker("B"))

        assert len(trace_ids) == 2
        assert trace_ids[0] != trace_ids[1]
        await client.close()

    @pytest.mark.asyncio
    async def test_span_context_reset_after_trace(self) -> None:
        """After trace completes, _current_span is None."""
        emitter = AsyncMock(spec=HttpEmitter)
        emitter.emit_batch.return_value = 1
        emitter.close.return_value = None
        client = DexoraClient(
            emitter=emitter, agent_name="ctx", flush_threshold=100, scrub_pii=False
        )

        @trace(name="op", span_type="chain")
        async def op() -> None:
            pass

        with patch("dexora.sdk.core._default_client", client):
            await op()

        assert _current_span.get() is None
        await client.close()

    @pytest.mark.asyncio
    async def test_deep_nesting_three_levels(self) -> None:
        """3-level nesting: each child points to its direct parent."""
        emitter = AsyncMock(spec=HttpEmitter)
        emitter.emit_batch.return_value = 1
        emitter.close.return_value = None
        client = DexoraClient(
            emitter=emitter, agent_name="ctx", flush_threshold=100, scrub_pii=False
        )
        spans: list[dict] = []
        orig = DexoraClient._add_span

        def spy(self, tid, span):
            spans.append({"id": span.span_id, "parent": span.parent_span_id, "name": span.name})
            orig(self, tid, span)

        @trace(name="L1", span_type="chain")
        async def level1() -> str:
            return await level2()

        @trace(name="L2", span_type="chain")
        async def level2() -> str:
            return await level3()

        @trace(name="L3", span_type="llm_call")
        async def level3() -> str:
            return "deep"

        with (
            patch("dexora.sdk.core._default_client", client),
            patch.object(DexoraClient, "_add_span", spy),
        ):
            await level1()

        assert len(spans) == 3
        l1 = next(s for s in spans if s["name"] == "L1")
        l2 = next(s for s in spans if s["name"] == "L2")
        l3 = next(s for s in spans if s["name"] == "L3")
        assert l1["parent"] is None
        assert l2["parent"] == l1["id"]
        assert l3["parent"] == l2["id"]
        await client.close()
