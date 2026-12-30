"""LangChain adapter: maps callback runs to Dexora spans by run_id."""

from __future__ import annotations

import functools
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler

from dexora.sdk.core import DexoraClient, SpanContext, _current_span, get_client
from dexora.sdk.payload import chat_request, derive_qa, extract_text, safe_attr, to_documents

log = logging.getLogger(__name__)

MAX_OPEN_RUNS = 10_000  # runs whose end callback never came


@dataclass(slots=True)
class _Tree:
    """All open runs below one LangChain root run."""

    root_id: Any
    trace_id: str
    owned: bool  # False when nested in a trace that someone else will end
    run_ids: set[Any] = field(default_factory=set)


@dataclass(slots=True)
class _Run:
    span: SpanContext
    tree: _Tree
    inputs: Any = None


def _safe(callback: Callable[..., None]) -> Callable[..., None]:
    """A tracing problem must never reach the host app."""

    @functools.wraps(callback)
    def wrapped(*args: Any, **kwargs: Any) -> None:
        try:
            callback(*args, **kwargs)
        except Exception:
            log.debug("dexora: %s failed", callback.__name__, exc_info=True)

    return wrapped


class DexoraCallbackHandler(BaseCallbackHandler):
    """LangChain callback handler that emits Dexora traces.

    One instance can serve any number of concurrent and repeated runs.

    Usage:
        from dexora.sdk.adapters.langchain import DexoraCallbackHandler
        handler = DexoraCallbackHandler()
        chain.invoke(input, config={"callbacks": [handler]})
    """

    def __init__(self, client: DexoraClient | None = None) -> None:
        self._client = client
        self._runs: dict[Any, _Run] = {}
        self._lock = threading.Lock()

    @property
    def client(self) -> DexoraClient:
        return self._client or get_client()

    # --- run bookkeeping ---

    def _start(
        self,
        span_type: str,
        serialized: dict[str, Any] | None,
        inputs: dict[str, Any],
        kwargs: dict[str, Any],
        raw_inputs: Any = None,
        model: str | None = None,
    ) -> None:
        run_id, parent_id = kwargs["run_id"], kwargs.get("parent_run_id")
        span = SpanContext(name=_name(serialized, kwargs, span_type), span_type=span_type)
        span.model = model
        span.record("input_data", inputs)
        with self._lock:
            if run_id in self._runs:
                return
            parent = self._runs.get(parent_id) if parent_id else None
            if parent:
                tree = parent.tree
                span.parent_span_id = parent.span.span_id
            else:
                outer = _current_span.get()
                if outer is not None and not self.client.has_trace(outer.trace_id):
                    outer = None
                trace_id = outer.trace_id if outer else self.client.start_trace()
                span.parent_span_id = outer.span_id if outer else None
                tree = _Tree(run_id, trace_id, owned=outer is None)
            span.trace_id = tree.trace_id
            tree.run_ids.add(run_id)
            self._runs[run_id] = _Run(span, tree, raw_inputs)
            while len(self._runs) > MAX_OPEN_RUNS:
                self._runs.pop(next(iter(self._runs)))

    def _span(self, run_id: Any) -> SpanContext | None:
        run = self._runs.get(run_id)
        return run.span if run else None

    def _end(
        self,
        run_id: Any,
        outputs: dict[str, Any] | None,
        error: BaseException | str | None = None,
        raw_outputs: Any = None,
        failed: bool = False,
    ) -> None:
        with self._lock:
            run = self._runs.pop(run_id, None)
            if run is None:
                return
            tree, is_root = run.tree, run.tree.root_id == run_id
            tree.run_ids.discard(run_id)
            if is_root:  # children that never ended must not stay in the map
                for child_id in tree.run_ids:
                    self._runs.pop(child_id, None)
        try:
            if outputs is not None:
                run.span.record("output_data", outputs)
            if error is not None:
                run.span.fail(error)
            self.client._add_span(tree.trace_id, run.span)
            if is_root and tree.owned:
                qa = derive_qa(run.inputs, raw_outputs)
                if qa:
                    self.client.set_trace_metadata(tree.trace_id, **qa)
        finally:
            if is_root and tree.owned:
                self.client.end_trace(tree.trace_id, "failed" if failed else "completed")

    def _fail(self, error: BaseException, run_id: Any, outputs: Any = None) -> None:
        if isinstance(error, GeneratorExit):  # the consumer stopped a stream early
            self._end(run_id, outputs)
        else:
            self._end(run_id, outputs, error, failed=True)

    # --- chains ---

    @_safe
    def on_chain_start(self, serialized: Any, inputs: Any, **kwargs: Any) -> None:
        data = inputs if isinstance(inputs, dict) else {"input": inputs}
        self._start("chain", serialized, data, kwargs, raw_inputs=inputs)

    @_safe
    def on_chain_end(self, outputs: Any, *, run_id: Any, **kwargs: Any) -> None:
        data = outputs if isinstance(outputs, dict) else {"output": outputs}
        run = self._runs.get(run_id)
        if run and kwargs.get("inputs") is not None:
            # When streaming, the full input is only known at the end.
            run.inputs = kwargs["inputs"]
            whole = run.inputs if isinstance(run.inputs, dict) else {"input": run.inputs}
            run.span.record("input_data", whole)
        self._end(run_id, data, raw_outputs=outputs)

    @_safe
    def on_chain_error(self, error: BaseException, *, run_id: Any, **kwargs: Any) -> None:
        self._fail(error, run_id)

    # --- models ---

    @_safe
    def on_llm_start(self, serialized: Any, prompts: list[str], **kwargs: Any) -> None:
        self._start(
            "llm_call", serialized, {"prompts": list(prompts)}, kwargs, model=_model(kwargs)
        )

    @_safe
    def on_chat_model_start(self, serialized: Any, messages: list[Any], **kwargs: Any) -> None:
        self._start(
            "llm_call", serialized, _chat_input(messages, kwargs), kwargs, model=_model(kwargs)
        )

    @_safe
    def on_llm_end(self, response: Any, *, run_id: Any, **kwargs: Any) -> None:
        span = self._span(run_id)
        if span is None:
            return
        outputs: dict[str, Any] = {}
        try:
            outputs = _llm_output(response)
            tokens, model = _usage(response)
            span.tokens_used = tokens
            span.model = span.model or model
        finally:
            self._end(run_id, outputs)

    @_safe
    def on_llm_error(self, error: BaseException, *, run_id: Any, **kwargs: Any) -> None:
        partial = kwargs.get("response")
        outputs = _llm_output(partial) if safe_attr(partial, "generations") else None
        self._fail(error, run_id, outputs)

    # --- tools ---

    @_safe
    def on_tool_start(self, serialized: Any, input_str: str, **kwargs: Any) -> None:
        self._start("tool_call", serialized, {"input": kwargs.get("inputs") or input_str}, kwargs)

    @_safe
    def on_tool_end(self, output: Any, *, run_id: Any, **kwargs: Any) -> None:
        is_message = safe_attr(output, "tool_call_id") is not None
        value = safe_attr(output, "content") if is_message else output
        # An error the tool handled itself arrives as a normal result.
        handled = is_message and safe_attr(output, "status") == "error"
        self._end(run_id, {"output": value}, error=str(value) if handled else None)

    @_safe
    def on_tool_error(self, error: BaseException, *, run_id: Any, **kwargs: Any) -> None:
        self._fail(error, run_id)

    # --- retrievers ---

    @_safe
    def on_retriever_start(self, serialized: Any, query: str, **kwargs: Any) -> None:
        self._start("retrieval", serialized, {"query": query}, kwargs, raw_inputs=query)

    @_safe
    def on_retriever_end(self, documents: Any, *, run_id: Any, **kwargs: Any) -> None:
        self._end(run_id, {"documents": to_documents(documents)})

    @_safe
    def on_retriever_error(self, error: BaseException, *, run_id: Any, **kwargs: Any) -> None:
        self._fail(error, run_id)


def _name(serialized: Any, kwargs: dict[str, Any], default: str) -> str:
    info = serialized if isinstance(serialized, dict) else {}
    path = info.get("id")
    last = path[-1] if isinstance(path, (list, tuple)) and path else None
    return str(kwargs.get("name") or info.get("name") or last or default)


def _model(kwargs: dict[str, Any]) -> str | None:
    params = kwargs.get("invocation_params") or {}
    metadata = kwargs.get("metadata") or {}
    keys = ("model", "model_name", "model_id", "azure_deployment")
    found = [params.get(k) for k in keys] + [metadata.get("ls_model_name")]
    return next((v for v in found if isinstance(v, str) and v), None)


def _chat_input(batches: list[Any], kwargs: dict[str, Any]) -> dict[str, Any]:
    """The call in OpenAI chat format, so that the server can repeat it. Text if that fails."""
    if len(batches) == 1:
        try:
            from langchain_core.messages import convert_to_openai_messages

            messages = convert_to_openai_messages(list(batches[0]))
            return chat_request(messages, kwargs.get("invocation_params") or {})
        except Exception:
            log.debug("dexora: messages kept as text only", exc_info=True)
    return {"prompts": ["\n".join(_message_text(m) for m in batch) for batch in batches]}


def _message_text(message: Any) -> str:
    text = extract_text(message)
    if not text:
        text = str(safe_attr(message, "tool_calls") or safe_attr(message, "content") or "")
    return f"{safe_attr(message, 'type') or 'message'}: {text}"


def _generations(response: Any) -> list[Any]:
    batches = safe_attr(response, "generations") or []
    return [batch[0] for batch in batches if batch]


def _llm_output(response: Any) -> dict[str, Any]:
    if safe_attr(response, "generations") is None:
        return {"response": extract_text(response) or ""}
    generations = _generations(response)
    out: dict[str, Any] = {"response": "\n".join(extract_text(g) or "" for g in generations)}
    messages = [safe_attr(g, "message") for g in generations]
    calls = [call for m in messages for call in safe_attr(m, "tool_calls") or []]
    if calls:
        out["tool_calls"] = calls
    return out


def _usage(response: Any) -> tuple[int | None, str | None]:
    """Total tokens and model name, from llm_output or from the messages."""
    info = safe_attr(response, "llm_output")
    info = info if isinstance(info, dict) else {}
    messages = [safe_attr(g, "message") for g in _generations(response)]
    model = info.get("model_name") or info.get("model")
    for m in messages:
        meta = safe_attr(m, "response_metadata") or {}
        model = model or meta.get("model_name") or meta.get("model")
    tokens = _total(info.get("token_usage") or info.get("usage"))
    if tokens is None:
        counts = [_total(safe_attr(m, "usage_metadata")) for m in messages]
        tokens = sum(c for c in counts if c) or None
    return tokens, model if isinstance(model, str) else None


def _total(usage: Any) -> int | None:
    if not isinstance(usage, dict):
        return None
    if isinstance(usage.get("total_tokens"), int):
        return usage["total_tokens"]
    keys = ("prompt_tokens", "completion_tokens", "input_tokens", "output_tokens")
    parts = [usage[k] for k in keys if isinstance(usage.get(k), int)]
    return sum(parts) if parts else None
