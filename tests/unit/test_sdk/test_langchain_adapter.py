"""LangChain adapter against real langchain_core runnables."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

import pytest
from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.language_models import FakeListLLM, GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.output_parsers import StrOutputParser
from langchain_core.outputs import Generation, LLMResult
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.retrievers import BaseRetriever
from langchain_core.runnables import RunnableLambda, RunnablePassthrough
from langchain_core.tools import tool

from dexora.sdk.adapters.langchain import DexoraCallbackHandler
from dexora.sdk.core import trace
from tests.unit.test_sdk.helpers import by_type, fake_client, roots


class Docs(BaseRetriever):
    broken: bool = False

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[Document]:
        if self.broken:
            raise ConnectionError("index down")
        return [Document(page_content=f"about {query}", metadata={"source": "a.md"}, id="1")]


def _model(text: str = "the answer") -> GenericFakeChatModel:
    usage = {"input_tokens": 3, "output_tokens": 4, "total_tokens": 7}
    message = AIMessage(text, usage_metadata=usage, response_metadata={"model_name": "fake-1"})
    return GenericFakeChatModel(messages=iter([message] * 100))


def _rag(retriever: BaseRetriever | None = None):
    prompt = ChatPromptTemplate.from_template("{context} {question}")
    inputs = {"context": retriever or Docs(), "question": RunnablePassthrough()}
    return inputs | prompt | _model() | StrOutputParser()


@pytest.fixture
def lc():
    client, emitter = fake_client()
    handler = DexoraCallbackHandler(client=client)

    def sent() -> list[dict]:
        assert client.flush_sync()
        assert handler._runs == {}  # nothing leaks
        assert client._traces == {}
        for t in emitter.sent:
            assert len(roots(t)) == 1
        return emitter.sent

    handler.sent = sent
    yield handler
    client.shutdown()


def _cfg(handler: DexoraCallbackHandler) -> dict:
    return {"callbacks": [handler]}


class TestRag:
    def _check(self, t: dict, question: str) -> None:
        assert t["status"] == "completed"
        assert t["metadata"]["question"] == question
        assert t["metadata"]["answer"] == "the answer"
        (docs,) = by_type(t, "retrieval")
        assert docs["input_data"] == {"query": question}
        assert docs["output_data"]["documents"] == [
            {"id": "1", "content": f"about {question}", "metadata": {"source": "a.md"}}
        ]
        (llm,) = by_type(t, "llm_call")
        assert llm["output_data"]["response"] == "the answer"
        assert question in llm["input_data"]["messages"][-1]["content"]

    def test_repeated_runs_are_separate_traces(self, lc) -> None:
        chain = _rag()
        for q in ("one", "two"):
            assert chain.invoke(q, _cfg(lc)) == "the answer"
        first, second = lc.sent()
        self._check(first, "one")
        self._check(second, "two")
        assert first["total_tokens"] == 7
        assert first["model_used"] == "fake-1"

    def test_concurrent_threads(self, lc) -> None:
        questions = [f"q{i}" for i in range(12)]
        with ThreadPoolExecutor(6) as pool:
            list(pool.map(lambda q: _rag().invoke(q, _cfg(lc)), questions))
        traces = lc.sent()
        assert len(traces) == 12
        for t in traces:
            self._check(t, t["metadata"]["question"])

    async def test_concurrent_async(self, lc) -> None:
        await asyncio.gather(*(_rag().ainvoke(f"q{i}", _cfg(lc)) for i in range(8)))
        traces = lc.sent()
        assert len(traces) == 8
        for t in traces:
            self._check(t, t["metadata"]["question"])

    def test_streaming(self, lc) -> None:
        assert "".join(_rag().stream("one", _cfg(lc))) == "the answer"
        (t,) = lc.sent()
        self._check(t, "one")

    def test_stream_stopped_early_is_not_a_failure(self, lc) -> None:
        stream = _rag().stream("one", _cfg(lc))
        next(stream)
        stream.close()
        (t,) = lc.sent()
        assert t["status"] == "completed"


class TestErrors:
    def test_retriever_error_fails_trace(self, lc) -> None:
        with pytest.raises(ConnectionError):
            _rag(Docs(broken=True)).invoke("one", _cfg(lc))
        (t,) = lc.sent()
        assert t["status"] == "failed"
        assert by_type(t, "retrieval")[0]["metadata"]["error"] == "index down"
        assert roots(t)[0]["metadata"]["error"] == "index down"

    def test_handled_tool_error_still_emits_trace(self, lc) -> None:
        @tool
        def search(q: str) -> str:
            """Search."""
            raise ValueError("no network")

        def agent(q: str, config) -> str:
            try:
                return search.invoke({"q": q}, config)
            except ValueError:
                return "fallback"

        assert RunnableLambda(agent).invoke("x", _cfg(lc)) == "fallback"
        (t,) = lc.sent()
        assert t["status"] == "completed"
        span = by_type(t, "tool_call")[0]
        assert span["metadata"]["error"] == "no network"
        assert span["input_data"] == {"input": {"q": "x"}}

    def test_llm_error(self, lc) -> None:
        with pytest.raises(Exception):
            GenericFakeChatModel(messages=iter([])).invoke("x", _cfg(lc))
        (t,) = lc.sent()
        assert t["status"] == "failed"

    def test_callbacks_never_raise(self, lc) -> None:
        lc.on_chain_start(None, None)  # no run_id
        lc.on_llm_end(object(), run_id=uuid4())
        lc.on_chain_end(None, run_id=uuid4())
        lc.on_tool_error(ValueError(), run_id=uuid4())
        with patch.object(lc._client, "start_trace", side_effect=RuntimeError):
            lc.on_chain_start(None, {}, run_id=uuid4())
        assert lc.sent() == []


class TestRootKinds:
    def test_llm_root(self, lc) -> None:
        FakeListLLM(responses=["hello"]).invoke("hi", _cfg(lc))
        (t,) = lc.sent()
        assert t["spans"][0]["input_data"] == {"prompts": ["hi"]}
        assert t["spans"][0]["output_data"] == {"response": "hello"}

    def test_retriever_root(self, lc) -> None:
        Docs().invoke("hi", _cfg(lc))
        (t,) = lc.sent()
        assert t["spans"][0]["span_type"] == "retrieval"

    def test_tool_root(self, lc) -> None:
        @tool
        def double(n: int) -> int:
            """Double."""
            return n * 2

        assert double.invoke({"n": 2}, _cfg(lc)) == 4
        (t,) = lc.sent()
        assert t["spans"][0]["output_data"] == {"output": 4}

    def test_nested_in_trace_decorator(self, lc) -> None:
        @trace(name="outer")
        def outer():
            return _rag().invoke("one", _cfg(lc))

        with patch("dexora.sdk.core._default_client", lc._client):
            outer()
            outer()
        traces = lc.sent()
        assert len(traces) == 2
        for t in traces:
            assert roots(t)[0]["name"] == "outer"
            assert len(by_type(t, "retrieval")) == 1


class TestModelInfo:
    def test_model_and_usage_from_invocation_params_and_llm_output(self, lc) -> None:
        run_id = uuid4()
        lc.on_llm_start(
            {"name": "gpt"}, ["p"], run_id=run_id, invocation_params={"model_name": "gpt-x"}
        )
        usage = {"token_usage": {"prompt_tokens": 2, "completion_tokens": 3}}
        lc.on_llm_end(
            LLMResult(generations=[[Generation(text="r")]], llm_output=usage), run_id=run_id
        )
        span = lc.sent()[0]["spans"][0]
        assert (span["name"], span["model"], span["tokens_used"]) == ("gpt", "gpt-x", 5)

    def test_abandoned_children_do_not_leak(self, lc) -> None:
        root = uuid4()
        lc.on_chain_start(None, {}, run_id=root)
        lc.on_llm_start(None, ["p"], run_id=uuid4(), parent_run_id=root)
        lc.on_chain_end({}, run_id=root)
        assert len(lc.sent()) == 1
