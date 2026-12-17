"""Tests for LangGraph adapter: node execution → span, edge → metadata."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from dexora.sdk.adapters.langgraph import DexoraGraphTracer
from dexora.sdk.core import DexoraClient, _current_span
from dexora.sdk.emitter import HttpEmitter


def _make_client() -> DexoraClient:
    emitter = AsyncMock(spec=HttpEmitter)
    emitter.emit_batch.return_value = 1
    emitter.close.return_value = None
    return DexoraClient(emitter=emitter, agent_name="graph_test", flush_threshold=100, scrub_pii=False)


class TestGraphTracerRun:
    @pytest.mark.asyncio
    async def test_run_creates_trace_and_span(self) -> None:
        client = _make_client()
        tracer = DexoraGraphTracer(agent_name="test_graph", client=client)

        mock_graph = AsyncMock()
        mock_graph.ainvoke.return_value = {"answer": "42"}

        result = await tracer.run(mock_graph, {"query": "meaning of life"})
        assert result == {"answer": "42"}
        mock_graph.ainvoke.assert_called_once_with({"query": "meaning of life"})
        await client.close()

    @pytest.mark.asyncio
    async def test_run_error_ends_trace_failed(self) -> None:
        client = _make_client()
        tracer = DexoraGraphTracer(agent_name="fail_graph", client=client)

        mock_graph = AsyncMock()
        mock_graph.ainvoke.side_effect = RuntimeError("graph exploded")

        with pytest.raises(RuntimeError, match="graph exploded"):
            await tracer.run(mock_graph, {"input": "bad"})
        await client.close()

    @pytest.mark.asyncio
    async def test_context_reset_after_run(self) -> None:
        _current_span.set(None)
        client = _make_client()
        tracer = DexoraGraphTracer(agent_name="ctx_graph", client=client)

        mock_graph = AsyncMock()
        mock_graph.ainvoke.return_value = {}

        await tracer.run(mock_graph, {})
        assert _current_span.get() is None
        await client.close()


class TestTraceNode:
    @pytest.mark.asyncio
    async def test_node_wrapper_creates_span(self) -> None:
        client = _make_client()
        tracer = DexoraGraphTracer(agent_name="node_graph", client=client)
        spans: list[dict] = []
        orig = DexoraClient._add_span

        def spy(self, tid, span):
            spans.append({"name": span.name, "type": span.span_type})
            orig(self, tid, span)

        @tracer.trace_node("retriever", node_type="retrieval")
        async def retriever_node(query: str = "test") -> dict:
            return {"docs": ["doc1"]}

        mock_graph = AsyncMock()

        async def fake_invoke(data):
            await retriever_node(query="hello")
            return {"result": "done"}

        mock_graph.ainvoke = fake_invoke
        with patch.object(DexoraClient, "_add_span", spy):
            await tracer.run(mock_graph, {"query": "hello"})

        node_spans = [s for s in spans if s["name"] == "retriever"]
        assert len(node_spans) == 1
        assert node_spans[0]["type"] == "retrieval"
        await client.close()

    @pytest.mark.asyncio
    async def test_node_error_recorded(self) -> None:
        client = _make_client()
        tracer = DexoraGraphTracer(agent_name="err_graph", client=client)

        @tracer.trace_node("bad_node", node_type="chain")
        async def bad_node() -> None:
            raise ValueError("node failed")

        mock_graph = AsyncMock()

        async def fake_invoke(data):
            with pytest.raises(ValueError):
                await bad_node()
            return {}

        mock_graph.ainvoke = fake_invoke
        await tracer.run(mock_graph, {})
        await client.close()
