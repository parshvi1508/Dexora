"""What ends up in a trace: status, payload shapes, limits, scrubbing, log_rag, init."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import orjson
import pytest
from langchain_core.documents import Document

import dexora.sdk as dexora
from dexora.sdk.core import DexoraClient, SpanContext, trace
from dexora.sdk.payload import MAX_PAYLOAD_BYTES, MAX_STRING, capture, to_documents
from dexora.server.models.trace import TraceIngest
from tests.unit.test_sdk.helpers import by_type, fake_client, roots

NS = SimpleNamespace


@pytest.fixture
def sdk():
    client, emitter = fake_client()

    def sent() -> list[dict]:
        assert client.flush_sync(timeout=60)  # coverage tracing makes the largest trace slow
        for t in emitter.sent:
            assert len(orjson.dumps(t)) <= MAX_PAYLOAD_BYTES
            TraceIngest.model_validate(t)  # the server accepts it
        return emitter.sent

    with patch("dexora.sdk.core._default_client", client):
        yield NS(client=client, sent=sent)
    client.shutdown()


class TestStatus:
    @pytest.mark.parametrize("error", [ValueError("boom"), KeyboardInterrupt(), SystemExit(1)])
    def test_sync_root_error(self, sdk, error) -> None:
        @trace()
        def f():
            raise error

        with pytest.raises(type(error)) as caught:
            f()
        assert caught.value is error
        (t,) = sdk.sent()
        assert t["status"] == "failed"
        assert roots(t)[0]["metadata"]["error"] == (str(error) or type(error).__name__)

    async def test_cancelled_root(self, sdk) -> None:
        @trace()
        async def f():
            await asyncio.sleep(10)

        task = asyncio.create_task(f())
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        (t,) = sdk.sent()
        assert t["status"] == "failed"
        assert t["spans"][0]["metadata"]["error"] == "CancelledError"

    def test_handled_child_error_does_not_fail_trace(self, sdk) -> None:
        @trace(span_type="tool_call")
        def child():
            raise ValueError("x")

        @trace()
        def root():
            with contextlib.suppress(ValueError):
                child()

        root()
        (t,) = sdk.sent()
        assert t["status"] == "completed"
        assert by_type(t, "tool_call")[0]["metadata"]["error"] == "x"


class TestLimits:
    def test_long_strings_and_structure_survive(self, sdk) -> None:
        @trace()
        def f(text, opts):
            return {"n": 1, "items": [True, None, 1.5], "text": text}

        f("a" * 20_000, opts={"k": [1, 2]})
        (t,) = sdk.sent()
        span = t["spans"][0]
        assert span["input_data"] == {"args": ["a" * 20_000], "kwargs": {"opts": {"k": [1, 2]}}}
        assert span["output_data"]["result"]["items"] == [True, None, 1.5]
        assert "truncated" not in span["metadata"]

    def test_string_cap_sets_truncated(self, sdk) -> None:
        trace()(lambda s: None)("a" * (MAX_STRING + 1))
        span = sdk.sent()[0]["spans"][0]
        assert len(span["input_data"]["args"][0]) == MAX_STRING
        assert span["metadata"]["truncated"] is True

    @pytest.mark.parametrize("char", ["x", "é", "漢", '"'])
    def test_huge_trace_fits_the_request_limit(self, sdk, char) -> None:
        docs = [char * 30_000 for _ in range(80)] + ["short but important"]
        tid = sdk.client.log_rag("why?", docs, "because")
        (t,) = sdk.sent()
        span = by_type(t, "retrieval")[0]
        kept = span["output_data"]["documents"]
        assert len(kept) == 81
        assert kept[-1]["content"] == "short but important"
        assert span["metadata"]["truncated"] is True
        assert t["id"] == tid
        assert t["metadata"]["answer"] == "because"

    def test_many_small_values_fit_too(self, sdk) -> None:
        @trace()
        def child(rows):
            return rows

        @trace()
        def root():
            for _ in range(100):
                child([[i * 1.123456789] * 20 for i in range(200)])

        root()
        assert len(sdk.sent()[0]["spans"]) == 101

    def test_weird_objects(self) -> None:
        class Bad:
            def __repr__(self):
                raise RuntimeError

        class Surprise:
            def __getattr__(self, name):
                raise RuntimeError

        cyclic: dict = {}
        cyclic["me"] = cyclic
        deep: list = []
        for _ in range(5000):
            deep = [deep]
        values = [
            Bad(), Surprise(), cyclic, deep, 10**10_000, float("nan"), b"\xff", {1: {2, 3}},
            "a\x00b\ud800", uuid.uuid4(), (i for i in range(3)), {"n": range(10**9)},
        ]  # fmt: skip
        data, _ = capture(values)
        encoded = orjson.dumps(data)
        assert b"\\u0000" not in encoded
        assert data[2] == {"me": "<cycle>"}
        assert data[8].startswith("ab")
        assert next(values[10]) == 0  # iterators are not consumed
        assert capture(list(range(10**6)))[1] is True

    def test_span_limit_keeps_root(self, sdk) -> None:
        @trace(name="child")
        def child():
            pass

        @trace(name="root")
        def root():
            for _ in range(600):
                child()

        root()
        (t,) = sdk.sent()
        assert len(t["spans"]) == 500
        assert [s["name"] for s in roots(t)] == ["root"]
        assert t["metadata"]["dropped_spans"] == 101

    def test_unrecorded_parent_is_replaced_by_root(self, sdk) -> None:
        tid = sdk.client.start_trace()
        root = SpanContext(trace_id=tid, name="root")
        orphan = SpanContext(trace_id=tid, name="o", parent_span_id=str(uuid.uuid4()))
        sdk.client._add_span(tid, orphan)
        sdk.client._add_span(tid, root)
        sdk.client.end_trace(tid)
        spans = {s["name"]: s for s in sdk.sent()[0]["spans"]}
        assert spans["o"]["parent_span_id"] == spans["root"]["id"]

    def test_names_ids_and_model_are_made_valid(self, caplog) -> None:
        with caplog.at_level(logging.WARNING, "dexora"):
            client, emitter = fake_client(agent_name="équipe/agent:1" + "x" * 200)
        assert "agent_name" in caplog.text
        tid = client.start_trace("my-own-id")
        span = SpanContext(name="n" * 300, span_type="weird", model="m" * 200)
        client._add_span("my-own-id", span)
        client.end_trace("my-own-id")
        client.shutdown()
        (t,) = emitter.sent
        TraceIngest.model_validate(t)
        assert t["agent_name"].startswith("_quipe_agent_1")
        assert t["id"] == tid == client.start_trace("my-own-id")


class TestScrubbing:
    def test_applies_everywhere(self, sdk) -> None:
        mail = "bob@example.com"

        @trace(span_type="tool_call")
        def f(items, password):
            raise ValueError(f"no user {mail}")

        with pytest.raises(ValueError):
            f([{"deep": [mail]}, (mail,)], password="hunter2")
        sdk.client.log_rag(f"who is {mail}", [mail], f"it is {mail}", metadata={"m": [mail]})
        body = orjson.dumps(sdk.sent()).decode()
        assert mail not in body
        assert "hunter2" not in body
        assert sdk.sent()[1]["metadata"]["question"] == "who is [REDACTED]"

    def test_secret_across_the_cut_is_redacted(self, sdk) -> None:
        secret = "sk-abcdefghij1234567890abcdef"
        trace()(lambda s: None)("a" * (MAX_STRING - 11) + " " + secret)
        text = sdk.sent()[0]["spans"][0]["input_data"]["args"][0]
        assert "sk-" not in text


class TestRagShapes:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("text", {"id": None, "content": "text", "metadata": {}}),
            (
                {"id": 7, "text": "text", "source": "a.md"},
                {"id": "7", "content": "text", "metadata": {"source": "a.md"}},
            ),
            (
                Document(page_content="text", metadata={"p": 1}, id="d"),
                {"id": "d", "content": "text", "metadata": {"p": 1}},
            ),
            (
                (Document(page_content="text"), 0.5),
                {"id": None, "content": "text", "metadata": {"score": 0.5}},
            ),
            (
                {"id": "v", "score": 0.5, "metadata": {"text": "text", "p": 1}},  # Pinecone
                {"id": "v", "content": "text", "metadata": {"score": 0.5, "p": 1}},
            ),
        ],
    )
    def test_documents(self, value, expected) -> None:
        assert to_documents([value]) == [expected]
        assert to_documents({"documents": [value]}) == [expected]

    def test_no_documents(self) -> None:
        assert to_documents(None) == to_documents([]) == to_documents({"docs": []}) == []

    @pytest.mark.parametrize(
        "call", [(("k", 1), {"query": "Q"}), ((3, "Q"), {}), ((), {"q": "Q"})]
    )
    def test_retrieval_span(self, sdk, call) -> None:
        @trace(span_type="retrieval")
        def search(*args, **kwargs):
            return ["d1", "d2"]

        search(*call[0], **call[1])
        span = sdk.sent()[0]["spans"][0]
        assert span["input_data"]["query"] == "Q"
        assert [d["content"] for d in span["output_data"]["documents"]] == ["d1", "d2"]

    @pytest.mark.parametrize(
        "result",
        [
            "hi",
            NS(choices=[NS(message=NS(content="hi"))]),
            {"choices": [{"message": {"content": "hi"}}]},
            NS(content="hi"),
            NS(content=[NS(type="text", text="h"), {"type": "text", "text": "i"}]),
        ],
    )
    def test_llm_response(self, sdk, result) -> None:
        trace(span_type="llm_call")(lambda: result)()
        assert sdk.sent()[0]["spans"][0]["output_data"]["response"] == "hi"

    def test_llm_without_text_has_no_response(self, sdk) -> None:
        trace(span_type="llm_call")(lambda: 5)()
        assert sdk.sent()[0]["spans"][0]["output_data"] == {"result": 5}


class TestGenerators:
    def test_span_covers_iteration(self, sdk) -> None:
        @trace(name="tool", span_type="tool_call")
        def tool():
            return 1

        @trace(name="llm", span_type="llm_call")
        def stream():
            yield "a"
            tool()
            yield "b"

        assert inspect.isgeneratorfunction(stream)
        chunks = stream()
        assert next(chunks) == "a"
        tool()  # the consumer's own call is not part of the stream
        assert list(chunks) == ["b"]
        own, streamed = sorted(sdk.sent(), key=lambda t: len(t["spans"]))
        assert len(own["spans"]) == 1
        assert by_type(streamed, "llm_call")[0]["output_data"] == {"response": "ab"}
        assert len(by_type(streamed, "tool_call")) == 1

    def test_send_throw_return_and_early_stop(self, sdk) -> None:
        log = []

        @trace()
        def g():
            try:
                got = yield 1
                try:
                    yield got
                except KeyError:
                    yield "caught"
                return "end"
            finally:
                log.append("closed")

        it = g()
        assert next(it) == 1
        assert it.send("x") == "x"
        assert it.throw(KeyError()) == "caught"
        with pytest.raises(StopIteration) as stop:
            next(it)
        assert stop.value.value == "end"
        it = g()
        next(it)
        it.close()
        assert log == ["closed", "closed"]
        assert [t["status"] for t in sdk.sent()] == ["completed", "completed"]

    def test_error_during_iteration(self, sdk) -> None:
        @trace()
        def g():
            yield 1
            raise ValueError("late")

        with pytest.raises(ValueError):
            list(g())
        assert sdk.sent()[0]["status"] == "failed"

    async def test_async_generator(self, sdk) -> None:
        @trace(span_type="llm_call")
        async def g(fail):
            yield NS(choices=[NS(delta=NS(content="a"))])
            await asyncio.sleep(0)
            yield NS(choices=[])
            if fail:
                raise ValueError("late")

        assert len([c async for c in g(False)]) == 2
        with pytest.raises(ValueError):
            [c async for c in g(True)]
        it = g(False)
        await anext(it)
        await it.aclose()
        traces = sdk.sent()
        assert [t["status"] for t in traces] == ["completed", "failed", "completed"]
        assert traces[0]["spans"][0]["output_data"] == {"response": "a"}


class TestLogRagAndInit:
    def test_log_rag_shape(self, sdk) -> None:
        tid = dexora.log_rag("Q", ["d", {"content": "e"}], "A", model="m", metadata={"env": "ci"})
        (t,) = sdk.sent()
        assert t["id"] == tid == str(uuid.UUID(tid))
        assert t["metadata"] == {"env": "ci", "question": "Q", "answer": "A"}
        (root,), (docs,), (llm,) = (by_type(t, k) for k in ("chain", "retrieval", "llm_call"))
        assert root["parent_span_id"] is None
        assert docs["parent_span_id"] == llm["parent_span_id"] == root["id"]
        assert docs["input_data"] == {"query": "Q"}
        assert docs["output_data"]["documents"][1] == {"id": None, "content": "e", "metadata": {}}
        assert llm["input_data"] == {"prompts": ["Q"]}
        assert llm["output_data"] == {"response": "A"}
        assert t["model_used"] == "m"

    def test_log_rag_never_raises(self, sdk) -> None:
        dexora.log_rag(None, None, None, metadata={"trace_id": 1, "self": 2})
        assert len(sdk.sent()) == 1

    def test_init_reads_env(self, monkeypatch) -> None:
        monkeypatch.setattr("dexora.sdk.core._default_client", None)
        monkeypatch.setenv("DEXORA_ENDPOINT", "http://env:1/")
        monkeypatch.setenv("DEXORA_API_KEY", "from-env")
        emitter = dexora.init()._emitter
        assert (emitter._url, emitter._api_key) == (
            "http://env:1/api/v1/traces/ingest",
            "from-env",
        )
        emitter = dexora.init(endpoint="http://arg", api_key="arg")._emitter
        assert (emitter._url, emitter._api_key) == ("http://arg/api/v1/traces/ingest", "arg")

    def test_child_of_a_finished_trace_starts_a_new_one(self, sdk) -> None:
        tid = sdk.client.start_trace()
        stale = SpanContext(trace_id=tid)
        sdk.client.end_trace(tid)
        from dexora.sdk.core import _current_span

        token = _current_span.set(stale)
        try:
            trace(name="late")(lambda: None)()
        finally:
            _current_span.reset(token)
        assert [len(t["spans"]) for t in sdk.sent()] == [0, 1]


def test_unused_client_starts_no_thread() -> None:
    assert DexoraClient()._worker._thread is None
