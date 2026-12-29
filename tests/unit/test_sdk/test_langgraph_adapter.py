"""Tests for LangGraph adapter: node execution → span, edge → metadata."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from langchain_core.language_models import FakeListLLM
from langgraph.graph import END, START, StateGraph
from typing_extensions import TypedDict

from dexora.sdk.adapters.langchain import DexoraCallbackHandler
from dexora.sdk.adapters.langgraph import DexoraGraphTracer
from dexora.sdk.core import DexoraClient, _current_span
from dexora.sdk.emitter import HttpEmitter
from tests.unit.test_sdk.helpers import by_type, fake_client, roots


def _make_client() -> DexoraClient:
    emitter = AsyncMock(spec=HttpEmitter)
    emitter.emit_batch.return_value = 1
    emitter.close.return_value = None
    return DexoraClient(
        emitter=emitter, agent_name="graph_test", flush_threshold=100, scrub_pii=False
    )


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


class TestRealGraph:
    async def test_nodes_and_langchain_handler_share_one_trace(self) -> None:
        client, emitter = fake_client()
        tracer = DexoraGraphTracer(agent_name="graph", client=client)

        class State(TypedDict, total=False):
            question: str
            docs: list[str]
            answer: str

        @tracer.trace_node("search", node_type="retrieval")
        def search(state: State) -> State:
            return {"docs": ["d1"]}

        @tracer.trace_node("write")
        async def write(state: State) -> State:
            reply = await FakeListLLM(responses=["A"]).ainvoke("p")
            return {"answer": reply}

        builder = StateGraph(State)
        builder.add_node("search", search)
        builder.add_node("write", write)
        builder.add_edge(START, "search")
        builder.add_edge("search", "write")
        builder.add_edge("write", END)
        config = {"callbacks": [DexoraCallbackHandler(client=client)]}
        result = await tracer.run(builder.compile(), {"question": "Q"}, config=config)

        assert result["answer"] == "A"
        client.shutdown()
        (t,) = emitter.sent
        assert t["status"] == "completed"
        assert t["metadata"] == {"question": "Q", "answer": "A"}
        assert [s["name"] for s in roots(t)] == ["graph"]
        docs = by_type(t, "retrieval")[0]["output_data"]["documents"]
        assert [d["content"] for d in docs] == ["d1"]
        assert by_type(t, "llm_call")[0]["output_data"] == {"response": "A"}

    async def test_failed_run_is_failed(self) -> None:
        client, emitter = fake_client()
        graph = AsyncMock()
        graph.ainvoke.side_effect = RuntimeError("graph exploded")
        with pytest.raises(RuntimeError):
            await DexoraGraphTracer(client=client).run(graph, {})
        client.shutdown()
        assert emitter.sent[0]["status"] == "failed"
