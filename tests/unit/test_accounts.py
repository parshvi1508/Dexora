"""Accounts: the parts that need no database."""

from __future__ import annotations

from uuid import uuid4

import httpx
import orjson
import pytest

from dexora.server import langfuse
from dexora.server.core.auth import is_signup
from dexora.server.decision_tests import judge, with_system
from dexora.server.engines.llm_client import GroqClient
from dexora.server.engines.why import RUNS, Call, Decision, estimate, read_messages
from dexora.server.engines.why import split_parts as parts_of
from dexora.server.engines.why import tested_parts as parts_tried


@pytest.mark.parametrize(
    ("tenant", "signup"),
    [
        ("gh-12", True),
        ("guest-" + "a" * 24, True),
        ("default", False),
        ("gh-team", False),
        ("guest-list", False),
        ("gh-12\n", False),
    ],
)
def test_only_workspaces_people_made_are_limited(tenant: str, signup: bool) -> None:
    assert is_signup(tenant) is signup


async def test_a_model_that_refuses_our_temperature_is_asked_without_it() -> None:
    bodies: list[dict] = []

    def answer(request: httpx.Request) -> httpx.Response:
        bodies.append(orjson.loads(request.content))
        if "temperature" in bodies[-1]:
            message = "Unsupported value: 'temperature' does not support 0.0 with this model."
            return httpx.Response(
                400, json={"error": {"code": "unsupported_value", "message": message}}
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}]})

    client = GroqClient("https://api.openai.com/v1/chat/completions", "sk-x")
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    for _ in range(2):
        assert (await client.chat("m", [], [], {}))["content"] == "hi"
    assert ["temperature" in b for b in bodies] == [True, False, False]
    # A temperature the agent itself used is part of the call: it is never dropped.
    with pytest.raises(Exception, match="temperature"):
        await client.chat("m", [], [], {"temperature": 0.7})


def test_estimate_covers_every_call_that_explain_can_make() -> None:
    documents = [{"content": f"Document number {n} says something."} for n in range(3)]
    text = "\n".join(["Answer briefly.", *(d["content"] for d in documents), "What?"])
    call = Call("openai/gpt-oss-20b", [{"role": "user", "content": text}], Decision("x"),
                documents=documents)  # fmt: skip
    tested = len(parts_tried(parts_of(call)))
    cost = estimate(call, "https://api.groq.com/openai/v1/chat/completions")
    assert (tested, cost["calls_min"], cost["calls_max"]) == (
        5,
        RUNS + 5,
        # An unsteady model: unchanged, every part, three suspects, documents and all context.
        10 + 15 + 30 + 13 + 13,
    )
    assert 0 < cost["usd_max"] < 0.01
    assert estimate(call, "https://api.openai.com/v1/chat/completions")["usd_max"] is None


def test_judging_a_decision() -> None:
    call = Decision(
        "", ("a", "b"), [{"name": "a", "args": {"to": "Ann"}}, {"name": "b", "args": {}}]
    )
    assert judge(call, {"tools": ["b", "a"]}) is None
    assert judge(call, {"tools": []}) == "called a, b, not none"
    assert judge(call, {"must_contain": "ANN"}) is None
    assert judge(call, {"must_not_contain": "ann"}) == "contains 'ann'"
    assert judge(Decision("no"), {"must_contain": "yes"}) == "does not contain 'yes'"


def test_a_new_system_prompt_replaces_the_old_one() -> None:
    messages = [{"role": "system", "content": "old"}, {"role": "user", "content": "q"}]
    assert with_system(messages, "new") == [{"role": "system", "content": "new"}, messages[1]]


def step(**kwargs) -> dict:
    return {"id": "g", "traceId": "t", "type": "GENERATION", "name": "llm", "model": "m",
            "startTime": "2026-12-01T10:00:00Z", "endTime": "2026-12-01T10:00:01Z",
            "parentObservationId": "gone", **kwargs}  # fmt: skip


def test_langchain_runs_from_langfuse_keep_their_tools() -> None:
    tool = {"type": "function", "function": {"name": "f", "parameters": {}}}
    given = [{"role": "user", "content": "q"}, {"role": "tool", "content": tool}]
    output = {"role": "assistant", "content": "", "additional_kwargs": {
        "tool_calls": [{"function": {"name": "f", "arguments": '{"a": 1}'}}]}}  # fmt: skip
    trace = langfuse.to_trace(
        [step(input=orjson.dumps(given).decode(), output=output)], uuid4(), "t"
    )
    (span,) = trace["spans"]
    assert span["input_data"] == {"messages": given[:1], "tools": [tool]}
    assert span["output_data"]["tool_calls"] == [{"name": "f", "args": {"a": 1}}]
    assert span["parent_span_id"] is None  # its parent was not returned
    assert langfuse.explainable(trace)


def test_langfuse_retrieval_becomes_documents() -> None:
    docs = [{"page_content": "Refunds take 14 days.", "metadata": {"source": "a.md"}}]
    trace = langfuse.to_trace(
        [step(type="RETRIEVER", input='{"query": "q"}', output=docs, model=None)], uuid4(), "t"
    )
    (span,) = trace["spans"]
    assert (span["span_type"], span["input_data"]) == ("retrieval", {"query": "q"})
    assert span["output_data"]["documents"][0]["content"] == "Refunds take 14 days."


@pytest.mark.parametrize(
    "raw", [None, "", "text", 5, [], [1], {}, {"messages": []}, '{"x":', "[["]
)
def test_odd_langfuse_content_does_not_stop_an_import(raw) -> None:
    for kind in ("GENERATION", "RETRIEVER", "SPAN", None):
        trace = langfuse.to_trace(
            [step(type=kind, input=raw, output=raw, modelParameters=raw)], uuid4(), "t"
        )
        langfuse.explainable(trace)


def test_a_plain_prompt_from_langfuse_can_be_repeated() -> None:
    trace = langfuse.to_trace([step(input="Say hi", output="hi")], uuid4(), "t")
    assert read_messages(trace["spans"][0]["input_data"]) == [
        {"role": "user", "content": "Say hi"}
    ]


def test_benchmark_gives_part_credit_for_ties() -> None:
    from evals.hotpot import gold_share

    assert gold_share([0.0, 0.0], [True, True]) == 0.0  # nothing was blamed
    assert gold_share([1.0, 1.0, 0.5], [True, False, True]) == 0.5
    assert gold_share([1.0, 0.0], [False, True]) == 0.0
