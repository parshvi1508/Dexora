"""What the SDK records of a model call must be enough to repeat it (SPEC 25)."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import orjson
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, LLMResult

from dexora.sdk import payload as pl
from dexora.sdk.adapters.langchain import DexoraCallbackHandler
from dexora.sdk.core import trace
from dexora.server.engines import why
from tests.unit.test_sdk.helpers import by_type, fake_client

TOOL = {"type": "function", "function": {"name": "send_email", "parameters": {"type": "object"}}}
MESSAGES = [
    {"role": "system", "content": "Memory: user prefers email"},
    {"role": "user", "content": "call me"},
]
CALL = [{"name": "send_email", "args": {"to": "x"}}]


class TestToolCalls:
    def test_openai_object(self) -> None:
        function = SimpleNamespace(name="send_email", arguments='{"to": "x"}')
        message = SimpleNamespace(content=None, tool_calls=[SimpleNamespace(function=function)])
        response = SimpleNamespace(choices=[SimpleNamespace(message=message)])
        assert pl.tool_calls(response) == CALL

    def test_anthropic(self) -> None:
        block = {"type": "tool_use", "name": "send_email", "input": {"to": "x"}}
        assert pl.tool_calls({"content": [{"type": "text", "text": "ok"}, block]}) == CALL

    def test_no_tools_and_odd_values(self) -> None:
        for value in (None, "text", 5, {"tool_calls": "x"}, {"choices": []}):
            assert pl.tool_calls(value) == []


def test_decorated_call_can_be_repeated(monkeypatch) -> None:
    client, emitter = fake_client()
    monkeypatch.setattr("dexora.sdk.core._default_client", client)

    @trace(span_type="llm_call")
    def chat(model, messages, tools, temperature=1.0):
        function = {"name": "send_email", "arguments": '{"to": "x"}'}
        return {
            "model": "agent-model-0101",
            "choices": [{"message": {"content": None, "tool_calls": [{"function": function}]}}],
            "usage": {"total_tokens": 9},
        }

    chat("agent-model", MESSAGES, tools=[TOOL], temperature=0.2)
    client.flush_sync(5)
    span = by_type(emitter.sent[0], "llm_call")[0]
    given, output = span["input_data"], span["output_data"]
    assert (given["messages"], given["tools"], given["params"]) == (
        MESSAGES,
        [TOOL],
        {"temperature": 0.2},
    )
    assert output["tool_calls"] == CALL
    assert span["model"].startswith("agent-model")
    assert why.read_messages(given) == MESSAGES
    assert why.read_decision(output).tools == ("send_email",)


def test_langchain_agent_turn_can_be_repeated() -> None:
    client, emitter = fake_client()
    handler = DexoraCallbackHandler(client=client)
    run_id = uuid4()
    asked = AIMessage("", tool_calls=[{"name": "lookup", "args": {"id": 1}, "id": "c1"}])
    messages = [
        SystemMessage("rules"),
        HumanMessage("hi"),
        asked,
        ToolMessage("42", tool_call_id="c1"),
    ]
    handler.on_chat_model_start(
        {}, [messages], run_id=run_id, invocation_params={"model": "m", "tools": [TOOL]}
    )
    answer = AIMessage("", tool_calls=[{"name": "send_email", "args": {"to": "x"}, "id": "c2"}])
    handler.on_llm_end(LLMResult(generations=[[ChatGeneration(message=answer)]]), run_id=run_id)

    client.flush_sync(5)
    span = by_type(emitter.sent[0], "llm_call")[0]
    replay = why.read_messages(orjson.loads(orjson.dumps(span["input_data"])))
    assert [m["role"] for m in replay] == ["system", "user", "assistant", "tool"]
    assert replay[2]["tool_calls"][0]["function"]["name"] == "lookup"
    assert replay[3]["tool_call_id"] == "c1"
    assert span["input_data"]["tools"] == [TOOL]
    assert why.read_decision(span["output_data"]).tools == ("send_email",)


def test_log_rag_says_when_the_prompt_is_missing() -> None:
    client, emitter = fake_client()
    client.log_rag("q?", ["doc"], "a", model="m")
    client.log_rag("q?", ["doc"], "a", model="m", messages=MESSAGES)
    client.flush_sync(5)
    without, full = (by_type(t, "llm_call")[0] for t in emitter.sent)
    assert without["metadata"]["prompt_recorded"] is False
    assert full["input_data"]["messages"] == MESSAGES
