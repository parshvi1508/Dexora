"""SDK core: @trace decorator, DexoraClient. <1ms overhead target."""

from __future__ import annotations

import asyncio
import functools
import inspect
import logging
import os
import time
import uuid
from collections.abc import Callable
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from dexora.sdk import payload as pl
from dexora.sdk.buffer import RingBuffer
from dexora.sdk.delivery import BufferedTrace, DeliveryWorker
from dexora.sdk.emitter import Emitter, HttpEmitter
from dexora.sdk.scrubber import PIIScrubber

log = logging.getLogger(__name__)
_current_span: ContextVar[SpanContext | None] = ContextVar("_current_span", default=None)

DEFAULT_ENDPOINT = "http://localhost:8000"
MAX_OPEN_TRACES = 10_000  # traces that were started but never ended


@dataclass(slots=True)
class SpanContext:
    span_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    trace_id: str = ""
    parent_span_id: str | None = None
    name: str = ""
    span_type: str = "chain"
    started_at: float = field(default_factory=time.perf_counter)
    start_time: datetime = field(default_factory=lambda: datetime.now(UTC))
    input_data: dict[str, Any] | None = None
    output_data: dict[str, Any] | None = None
    tokens_used: int | None = None
    model: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def record(self, key: str, value: Any) -> None:
        """Store a bounded JSON-safe copy of `value` as input_data or output_data."""
        data, truncated = pl.capture(value)
        setattr(self, key, data)
        if truncated:
            self.metadata["truncated"] = True

    def fail(self, error: BaseException | str) -> None:
        self.metadata["error"] = error if isinstance(error, str) else pl.error_text(error)

    def to_dict(self) -> dict[str, Any]:
        """The span in the shape and limits of the ingest API."""
        elapsed = time.perf_counter() - self.started_at
        metadata, cut = pl.capture(self.metadata)
        if cut:
            metadata["truncated"] = True
        metadata["duration_ms"] = round(elapsed * 1000, 2)
        data: dict[str, dict[str, Any] | None] = {}
        for key in ("input_data", "output_data"):
            value, cut = pl.capture(getattr(self, key))
            data[key] = value if value is None or isinstance(value, dict) else {"value": value}
            if cut:
                metadata["truncated"] = True
        span_type = self.span_type
        if span_type not in pl.SPAN_TYPES:
            metadata["span_type"], span_type = str(span_type), "chain"
        tokens = self.tokens_used if isinstance(self.tokens_used, (int, float)) else 0
        return {
            "id": pl.to_uuid(self.span_id),
            "parent_span_id": pl.to_uuid(self.parent_span_id) if self.parent_span_id else None,
            "name": pl.clean_str(str(self.name))[:256] or "span",
            "span_type": span_type,
            "started_at": self.start_time.isoformat(),
            "ended_at": (self.start_time + timedelta(seconds=elapsed)).isoformat(),
            **data,
            "tokens_used": int(tokens) if tokens > 0 else None,
            "model": pl.clean_str(str(self.model))[:128] if self.model else None,
            "metadata": metadata,
        }


class DexoraClient:
    """Collects traces and delivers them from a background thread."""

    def __init__(
        self,
        endpoint: str = DEFAULT_ENDPOINT,
        buffer_size: int = 1024,
        emitter: Emitter | None = None,
        agent_name: str = "default",
        flush_interval: float = 1.0,
        flush_threshold: int = 10,
        api_key: str | None = None,
        scrub_pii: bool = True,
        scrub_patterns: list[str] | None = None,
    ) -> None:
        self._agent_name = pl.clean_agent_name(agent_name)
        self._buffer = RingBuffer(capacity=buffer_size)
        self._emitter = emitter or HttpEmitter(endpoint, api_key=api_key)
        self._scrubber = PIIScrubber(patterns=scrub_patterns) if scrub_pii else None
        self._traces: dict[str, dict[str, Any]] = {}
        self._worker = DeliveryWorker(
            self._buffer,
            self._emitter,
            lambda trace: pl.finalize(trace, self._scrubber),
            flush_interval,
            flush_threshold,
        )

    @property
    def buffer(self) -> RingBuffer:
        return self._buffer

    @property
    def dropped(self) -> int:
        """Traces lost to a full buffer or refused by the server."""
        return self._buffer.dropped + self._worker.rejected

    # --- traces ---

    def start_trace(self, trace_id: str | None = None) -> str:
        tid = pl.to_uuid(trace_id) if trace_id else str(uuid.uuid4())
        while len(self._traces) >= MAX_OPEN_TRACES:
            self._traces.pop(next(iter(self._traces), ""), None)
        self._traces[tid] = {
            "id": tid,
            "agent_name": self._agent_name,
            "status": "running",
            "started_at": datetime.now(UTC).isoformat(),
            "ended_at": None,
            "metadata": {},
            "total_tokens": 0,
            "total_cost_usd": 0.0,
            "model_used": None,
            "spans": [],
        }
        log.debug("trace started: id=%s agent=%s", tid, self._agent_name)
        return tid

    def _open(self, trace_id: str) -> dict[str, Any] | None:
        td = self._traces.get(trace_id)
        return td if td or not trace_id else self._traces.get(pl.to_uuid(trace_id))

    def has_trace(self, trace_id: str) -> bool:
        return self._open(trace_id) is not None

    def set_trace_metadata(self, trace_id: str, /, **values: Any) -> None:
        """Add trace metadata. `question` and `answer` override the server's inference."""
        td = self._open(trace_id)
        if td is not None:
            data, truncated = pl.capture(values)
            td["metadata"].update(data)
            if truncated:
                td["metadata"]["truncated"] = True

    def end_trace(self, trace_id: str, status: str = "completed") -> None:
        td = self._open(trace_id)
        if td is None or self._traces.pop(td["id"], None) is None:
            return
        spans = td["spans"]
        td["status"] = status if status in ("completed", "failed", "running") else "completed"
        td["ended_at"] = datetime.now(UTC).isoformat()
        td["total_tokens"] = sum(s["tokens_used"] or 0 for s in spans)
        td["model_used"] = next((s["model"] for s in reversed(spans) if s["model"]), None)
        self._buffer.append(BufferedTrace(td))
        log.debug("trace ended: id=%s status=%s spans=%d", td["id"], status, len(spans))
        self._worker.notify()

    def _add_span(self, trace_id: str, span: SpanContext) -> None:
        self._append_span(trace_id, span.parent_span_id is None, span.to_dict)

    def _append_span(
        self, trace_id: str, is_root: bool, build: Callable[[], dict[str, Any]]
    ) -> None:
        td = self._open(trace_id)
        if td is None:
            return
        # Children end before their root, so one place is kept free for the root.
        limit = pl.MAX_SPANS if is_root else pl.MAX_SPANS - 1
        if len(td["spans"]) >= limit:
            td["metadata"]["dropped_spans"] = td["metadata"].get("dropped_spans", 0) + 1
            return
        td["spans"].append(build())

    def log_rag(
        self,
        question: str,
        documents: Any,
        answer: Any,
        model: str | None = None,
        metadata: dict[str, Any] | None = None,
        messages: list[Any] | None = None,
    ) -> str:
        """Record one RAG answer without any framework. Returns the trace id.

        `messages` is the chat prompt that was sent. "Why?" needs it, and `model`.
        """
        tid = self.start_trace()
        try:
            text = pl.extract_text(answer)
            answer = str(answer or "") if text is None else text
            question = str(question or "")
            root = SpanContext(trace_id=tid, name="rag")
            root.record("input_data", {"args": [], "kwargs": {"question": question}})
            root.record("output_data", {"result": answer})

            def child(name: str, span_type: str, inputs: Any, outputs: Any) -> None:
                span = SpanContext(
                    trace_id=tid, parent_span_id=root.span_id, name=name, span_type=span_type
                )
                if span_type == "llm_call":
                    span.model = model
                    if not messages:
                        span.metadata["prompt_recorded"] = False
                span.record("input_data", inputs)
                span.record("output_data", outputs)
                self._add_span(tid, span)

            docs = pl.to_documents(documents)
            child("retrieval", "retrieval", {"query": question}, {"documents": docs})
            prompt = pl.chat_request(messages, {}) if messages else {"prompts": [question]}
            child("llm", "llm_call", prompt, {"response": answer})
            self._add_span(tid, root)
            extra = metadata if isinstance(metadata, dict) else {}
            self.set_trace_metadata(tid, **{str(k): v for k, v in extra.items()})
            given = {"question": question, "answer": answer}
            self.set_trace_metadata(tid, **{k: v for k, v in given.items() if v})
        except Exception:
            log.warning("dexora: log_rag could not record everything", exc_info=True)
        self.end_trace(tid)
        return tid

    # --- delivery ---

    def flush_sync(self, timeout: float = 5.0) -> bool:
        """Send buffered traces now. True when nothing is left to send."""
        return self._worker.flush(timeout)

    def shutdown(self, timeout: float = 5.0) -> bool:
        """Final flush and close. True when every trace was handed over."""
        return self._worker.shutdown(timeout)

    async def flush(self) -> None:
        await asyncio.to_thread(self.flush_sync)

    async def close(self) -> None:
        await asyncio.to_thread(self.shutdown)


_default_client: DexoraClient | None = None


def init(
    endpoint: str | None = None,
    agent_name: str = "default",
    buffer_size: int = 1024,
    api_key: str | None = None,
    scrub_pii: bool = True,
    scrub_patterns: list[str] | None = None,
) -> DexoraClient:
    """Set the default client. Endpoint and key default to DEXORA_ENDPOINT, DEXORA_API_KEY."""
    global _default_client
    _default_client = DexoraClient(
        endpoint=endpoint or os.environ.get("DEXORA_ENDPOINT") or DEFAULT_ENDPOINT,
        agent_name=agent_name,
        buffer_size=buffer_size,
        api_key=api_key or os.environ.get("DEXORA_API_KEY") or None,
        scrub_pii=scrub_pii,
        scrub_patterns=scrub_patterns,
    )
    return _default_client


def get_client() -> DexoraClient:
    if _default_client is None:
        log.warning("dexora SDK not initialized, using defaults (call init() for custom config)")
        return init()
    return _default_client


def log_rag(
    question: str,
    documents: Any,
    answer: Any,
    model: str | None = None,
    metadata: dict[str, Any] | None = None,
    messages: list[Any] | None = None,
) -> str:
    """`DexoraClient.log_rag` on the default client."""
    return get_client().log_rag(
        question, documents, answer, model=model, metadata=metadata, messages=messages
    )


class SpanScope:
    """One traced call. `with scope:` makes it the current span while host code runs.

    No method raises: if tracing breaks, the host's call goes on without it.
    """

    __slots__ = ("client", "span", "owned", "_token")

    def __init__(
        self, name: str, span_type: str, client: Callable[[], DexoraClient] | None = None
    ) -> None:
        self.span: SpanContext | None = None
        self._token: Token[SpanContext | None] | None = None
        try:
            self.client = client() if client else get_client()
            parent = _current_span.get()
            # A span copied into a background task can outlive its trace: start a new one then.
            if parent is not None and not self.client.has_trace(parent.trace_id):
                parent = None
            self.owned = parent is None
            self.span = SpanContext(
                trace_id=parent.trace_id if parent else self.client.start_trace(),
                parent_span_id=parent.span_id if parent else None,
                name=name,
                span_type=span_type,
            )
        except Exception:
            log.debug("dexora tracing unavailable, executing without trace", exc_info=True)

    def __enter__(self) -> SpanScope:
        if self.span:
            self._token = _current_span.set(self.span)
        return self

    def __exit__(self, *exc: Any) -> None:
        if self._token:
            try:
                _current_span.reset(self._token)
            except ValueError:  # resumed in another context, which has its own value
                pass
            self._token = None

    def record(self, key: str, build: Callable[[], Any]) -> None:
        if self.span:
            try:
                self.span.record(key, build())
            except Exception:
                log.debug("dexora capture failed", exc_info=True)

    def finish(self, error: BaseException | None = None, **trace_metadata: Any) -> None:
        if not self.span:
            return
        try:
            if error is not None:
                self.span.fail(error)
            self.client._add_span(self.span.trace_id, self.span)
            if self.owned:
                if trace_metadata:
                    self.client.set_trace_metadata(self.span.trace_id, **trace_metadata)
                self.client.end_trace(
                    self.span.trace_id, "completed" if error is None else "failed"
                )
        except Exception:
            log.debug("dexora span finalization failed", exc_info=True)


def _arguments(func: Callable[..., Any], args: Any, kwargs: dict[str, Any]) -> dict[str, Any]:
    """Arguments by name. Those the function takes as **kwargs are included."""
    signature = inspect.signature(func)
    named = dict(signature.bind(*args, **kwargs).arguments)
    for p in signature.parameters.values():
        if p.kind is p.VAR_KEYWORD:
            named.update(named.pop(p.name, {}))
    return named


def _with_system(named: dict[str, Any]) -> list[Any]:
    """Anthropic takes the system prompt as its own argument."""
    system, messages = named.get("system"), list(named["messages"])
    return [{"role": "system", "content": system}, *messages] if system else messages


def _call_input(span_type: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any]:
    data: dict[str, Any] = {"args": args, "kwargs": kwargs}
    if span_type == "retrieval":
        query = pl.find_query(args, kwargs)
        if query is not None:
            data["query"] = query
    return data


def _call_output(span_type: str, result: Any) -> dict[str, Any]:
    if span_type == "retrieval":
        return {"documents": pl.to_documents(result)}
    if span_type == "llm_call":
        text, calls = pl.extract_text(result), pl.tool_calls(result)
        found = {"response": text, "tool_calls": calls or None}
        return {"result": result, **{k: v for k, v in found.items() if v is not None}}
    return {"result": result}


class _Stream:
    """Bounded record of what a generator yielded."""

    def __init__(self, span_type: str) -> None:
        self._type = span_type
        self._items: list[Any] = []
        self._texts: list[str] = []
        self._chars = 0

    def add(self, item: Any) -> None:
        if len(self._items) <= pl.MAX_ITEMS:
            self._items.append(item)
        if self._type == "llm_call" and self._chars <= pl.MAX_STRING:
            text = pl.extract_text(item)
            if text:
                self._texts.append(text)
                self._chars += len(text)

    def output(self) -> dict[str, Any]:
        if self._texts:
            return {"response": "".join(self._texts)}
        return _call_output("chain" if self._type == "llm_call" else self._type, self._items)


def instrument(
    func: Callable[..., Any],
    name: str,
    span_type: str,
    capture_input: bool = True,
    capture_output: bool = True,
    client: Callable[[], DexoraClient] | None = None,
) -> Callable[..., Any]:
    """Wrap a sync or async function or generator function in a span."""

    def begin(args: tuple[Any, ...], kwargs: dict[str, Any]) -> SpanScope:
        scope = SpanScope(name, span_type, client)
        named = chat_arguments(args, kwargs)
        if named and scope.span and isinstance(named.get("model"), str):
            scope.span.model = named["model"]
        if capture_input:
            scope.record(
                "input_data",
                lambda: (
                    pl.chat_request(_with_system(named), named)
                    if named
                    else _call_input(span_type, args, kwargs)
                ),
            )
        return scope

    def chat_arguments(args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any] | None:
        """Arguments of a model call that takes `messages`, so that it can be replayed."""
        if span_type != "llm_call":
            return None
        try:
            named = _arguments(func, args, kwargs)
        except (TypeError, ValueError):
            return None
        return named if isinstance(named.get("messages"), (list, tuple)) else None

    def end(scope: SpanScope, result: Any) -> None:
        if span_type == "llm_call" and scope.span:
            model, tokens = pl.response_info(result)
            scope.span.model = scope.span.model or model
            scope.span.tokens_used = scope.span.tokens_used or tokens
        if capture_output:
            scope.record("output_data", lambda: _call_output(span_type, result))
        scope.finish()

    def end_stream(scope: SpanScope, stream: _Stream, error: BaseException | None) -> None:
        if capture_output:
            scope.record("output_data", stream.output)
        scope.finish(error)

    def collect(stream: _Stream, item: Any) -> None:
        if capture_output:
            try:
                stream.add(item)
            except Exception:
                log.debug("dexora capture failed", exc_info=True)

    @functools.wraps(func)
    async def async_wrap(*a: Any, **kw: Any) -> Any:
        scope = begin(a, kw)
        try:
            with scope:
                result = await func(*a, **kw)
        except BaseException as exc:
            scope.finish(exc)
            raise
        end(scope, result)
        return result

    @functools.wraps(func)
    def sync_wrap(*a: Any, **kw: Any) -> Any:
        scope = begin(a, kw)
        try:
            with scope:
                result = func(*a, **kw)
        except BaseException as exc:
            scope.finish(exc)
            raise
        end(scope, result)
        return result

    # Generators: the span is current only while the generator's own code runs, and it
    # ends when iteration does. A consumer that stops early is not an error.

    @functools.wraps(func)
    def gen_wrap(*a: Any, **kw: Any) -> Any:
        scope, stream = begin(a, kw), _Stream(span_type)
        sent: Any = None
        thrown: BaseException | None = None
        error: BaseException | None = None
        try:
            gen = func(*a, **kw)
            while True:
                try:
                    with scope:
                        item = gen.send(sent) if thrown is None else gen.throw(thrown)
                except StopIteration as stop:
                    return stop.value
                collect(stream, item)
                sent = thrown = None
                try:
                    sent = yield item
                except GeneratorExit:
                    with scope:
                        gen.close()
                    raise
                except BaseException as exc:
                    thrown = exc
        except GeneratorExit:
            raise
        except BaseException as exc:
            error = exc
            raise
        finally:
            end_stream(scope, stream, error)

    @functools.wraps(func)
    async def async_gen_wrap(*a: Any, **kw: Any) -> Any:
        scope, stream = begin(a, kw), _Stream(span_type)
        sent: Any = None
        thrown: BaseException | None = None
        error: BaseException | None = None
        try:
            gen = func(*a, **kw)
            while True:
                try:
                    with scope:
                        item = await (gen.asend(sent) if thrown is None else gen.athrow(thrown))
                except StopAsyncIteration:
                    return
                collect(stream, item)
                sent = thrown = None
                try:
                    sent = yield item
                except GeneratorExit:
                    with scope:
                        await gen.aclose()
                    raise
                except BaseException as exc:
                    thrown = exc
        except GeneratorExit:
            raise
        except BaseException as exc:
            error = exc
            raise
        finally:
            end_stream(scope, stream, error)

    if inspect.isasyncgenfunction(func):
        return async_gen_wrap
    if inspect.isgeneratorfunction(func):
        return gen_wrap
    if inspect.iscoroutinefunction(func):
        return async_wrap
    return sync_wrap


def trace(
    name: str | None = None,
    span_type: str = "chain",
    capture_input: bool = True,
    capture_output: bool = True,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator that records each call as a span, and as a trace when it is the outermost."""

    def dec(func: Callable[..., Any]) -> Callable[..., Any]:
        span_name = name or str(getattr(func, "__name__", type(func).__name__))
        return instrument(func, span_name, span_type, capture_input, capture_output)

    return dec
