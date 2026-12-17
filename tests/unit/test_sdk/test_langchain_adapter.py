"""Tests for LangChain adapter: callback events map to correct span types."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from dexora.sdk.adapters.langchain import DexoraCallbackHandler
from dexora.sdk.core import DexoraClient
from dexora.sdk.emitter import HttpEmitter


def _make_client() -> DexoraClient:
    emitter = AsyncMock(spec=HttpEmitter)
    emitter.emit_batch.return_value = 1
    emitter.close.return_value = None
    return DexoraClient(emitter=emitter, agent_name="langchain_test", flush_threshold=100, scrub_pii=False)


class TestChainEvents:
    def test_chain_start_creates_span(self) -> None:
        client = _make_client()
        handler = DexoraCallbackHandler(client=client)
        handler.on_chain_start({"name": "my_chain"}, {"query": "hello"})
        assert len(handler._span_stack) == 1
        assert handler._span_stack[0].span_type == "chain"
        assert handler._span_stack[0].name == "my_chain"
        assert handler._trace_id is not None

    def test_chain_end_pops_span(self) -> None:
        client = _make_client()
        handler = DexoraCallbackHandler(client=client)
        handler.on_chain_start({"name": "chain"}, {"q": "test"})
        handler.on_chain_end({"result": "done"})
        assert len(handler._span_stack) == 0
        assert handler._trace_id is None

    def test_chain_error_records_error(self) -> None:
        client = _make_client()
        handler = DexoraCallbackHandler(client=client)
        handler.on_chain_start({"name": "fail_chain"}, {})
        handler.on_chain_error(ValueError("boom"))
        assert len(handler._span_stack) == 0
        assert handler._trace_id is None


class TestLLMEvents:
    def test_llm_start_creates_llm_call_span(self) -> None:
        client = _make_client()
        handler = DexoraCallbackHandler(client=client)
        handler.on_chain_start({"name": "chain"}, {})
        handler.on_llm_start({"name": "gpt4"}, ["hello"], invocation_params={"model_name": "gpt-4"})
        assert len(handler._span_stack) == 2
        assert handler._span_stack[-1].span_type == "llm_call"
        assert handler._span_stack[-1].model == "gpt-4"

    def test_llm_end_pops_span(self) -> None:
        client = _make_client()
        handler = DexoraCallbackHandler(client=client)
        handler.on_chain_start({"name": "chain"}, {})
        handler.on_llm_start({"name": "llm"}, ["prompt"])
        handler.on_llm_end("response text")
        assert len(handler._span_stack) == 1

    def test_llm_end_on_empty_stack_safe(self) -> None:
        client = _make_client()
        handler = DexoraCallbackHandler(client=client)
        handler.on_llm_end("response")


class TestToolEvents:
    def test_tool_start_creates_tool_call_span(self) -> None:
        client = _make_client()
        handler = DexoraCallbackHandler(client=client)
        handler.on_chain_start({"name": "chain"}, {})
        handler.on_tool_start({"name": "search"}, "query text")
        assert handler._span_stack[-1].span_type == "tool_call"
        assert handler._span_stack[-1].name == "search"

    def test_tool_end_pops_span(self) -> None:
        client = _make_client()
        handler = DexoraCallbackHandler(client=client)
        handler.on_chain_start({"name": "chain"}, {})
        handler.on_tool_start({"name": "tool"}, "input")
        handler.on_tool_end("output")
        assert len(handler._span_stack) == 1

    def test_tool_end_on_empty_stack_safe(self) -> None:
        client = _make_client()
        handler = DexoraCallbackHandler(client=client)
        handler.on_tool_end("output")


class TestFullChainFlow:
    def test_chain_with_llm_and_tool(self) -> None:
        client = _make_client()
        handler = DexoraCallbackHandler(client=client)

        handler.on_chain_start({"name": "agent"}, {"input": "question"})
        handler.on_llm_start({"name": "gpt4"}, ["plan"])
        handler.on_llm_end("I'll search")
        handler.on_tool_start({"name": "web_search"}, "query")
        handler.on_tool_end("results")
        handler.on_llm_start({"name": "gpt4"}, ["summarize"])
        handler.on_llm_end("final answer")
        handler.on_chain_end({"output": "final answer"})

        assert len(handler._span_stack) == 0
        assert handler._trace_id is None

    def test_nested_chains(self) -> None:
        client = _make_client()
        handler = DexoraCallbackHandler(client=client)

        handler.on_chain_start({"name": "outer"}, {})
        handler.on_chain_start({"name": "inner"}, {})
        handler.on_chain_end({"result": "inner done"})
        assert len(handler._span_stack) == 1
        handler.on_chain_end({"result": "outer done"})
        assert len(handler._span_stack) == 0
