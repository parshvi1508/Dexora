"""SDK core: @trace decorator, DexoraClient. <1ms overhead target."""

from __future__ import annotations

import asyncio
import atexit
import functools
import logging
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from dexora.sdk.buffer import RingBuffer
from dexora.sdk.emitter import Emitter, HttpEmitter
from dexora.sdk.scrubber import PIIScrubber

log = logging.getLogger(__name__)
_current_span: ContextVar[SpanContext | None] = ContextVar("_current_span", default=None)


@dataclass(slots=True)
class SpanContext:
    span_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    trace_id: str = ""
    parent_span_id: str | None = None
    name: str = ""
    span_type: str = "chain"
    started_at: float = field(default_factory=time.perf_counter)
    start_time: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    input_data: dict[str, Any] | None = None
    output_data: dict[str, Any] | None = None
    tokens_used: int | None = None
    model: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.span_id, "parent_span_id": self.parent_span_id,
            "name": self.name, "span_type": self.span_type,
            "started_at": self.start_time.isoformat(),
            "ended_at": datetime.now(timezone.utc).isoformat(),
            "input_data": self.input_data, "output_data": self.output_data,
            "tokens_used": self.tokens_used, "model": self.model,
            "metadata": {**self.metadata, "duration_ms": round((time.perf_counter() - self.started_at) * 1000, 2)},
        }


class DexoraClient:
    __slots__ = ("_agent_name", "_buffer", "_emitter", "_traces", "_flush_interval", "_flush_threshold", "_flush_task", "_scrubber", "_atexit_registered")

    def __init__(self, endpoint: str = "http://localhost:8000", buffer_size: int = 1024,
                 emitter: Emitter | None = None, agent_name: str = "default",
                 flush_interval: float = 1.0, flush_threshold: int = 10,
                 api_key: str | None = None, scrub_pii: bool = True,
                 scrub_patterns: list[str] | None = None) -> None:
        self._agent_name = agent_name
        self._buffer = RingBuffer(capacity=buffer_size)
        self._emitter = emitter or HttpEmitter(endpoint, api_key=api_key)
        self._traces: dict[str, dict[str, Any]] = {}
        self._flush_interval = flush_interval
        self._flush_threshold = flush_threshold
        self._flush_task: asyncio.Task | None = None
        self._scrubber = PIIScrubber(patterns=scrub_patterns) if scrub_pii else None
        self._atexit_registered = False

    @property
    def buffer(self) -> RingBuffer:
        return self._buffer

    def _start_auto_flush(self) -> None:
        try:
            loop = asyncio.get_running_loop()
            if self._flush_task is None or self._flush_task.done():
                self._flush_task = loop.create_task(self._auto_flush_loop())
        except RuntimeError:
            pass
        if not self._atexit_registered:
            atexit.register(self._atexit_flush)
            self._atexit_registered = True

    def _atexit_flush(self) -> None:
        items = self._buffer.drain()
        if not items:
            return
        log.debug("atexit flush: %d items", len(items))
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                loop.create_task(self._emitter.emit_batch(items))
            else:
                loop.run_until_complete(self._emitter.emit_batch(items))
        except Exception:
            log.warning("atexit flush failed, %d traces lost", len(items))

    async def flush(self) -> None:
        await self._flush()

    async def _auto_flush_loop(self) -> None:
        while True:
            await asyncio.sleep(self._flush_interval)
            await self._flush()

    def start_trace(self, trace_id: str | None = None) -> str:
        tid = trace_id or uuid.uuid4().hex
        self._traces[tid] = {
            "id": tid, "agent_name": self._agent_name, "status": "running",
            "started_at": datetime.now(timezone.utc).isoformat(), "ended_at": None,
            "metadata": {}, "total_tokens": 0, "total_cost_usd": 0.0, "model_used": None, "spans": [],
        }
        self._start_auto_flush()
        log.debug("trace started: id=%s agent=%s", tid, self._agent_name)
        return tid

    def end_trace(self, trace_id: str, status: str = "completed") -> None:
        td = self._traces.pop(trace_id, None)
        if not td:
            return
        td["status"] = status
        td["ended_at"] = datetime.now(timezone.utc).isoformat()
        self._buffer.append(td)
        log.debug("trace ended: id=%s status=%s spans=%d", trace_id, status, len(td["spans"]))
        if self._buffer.size >= self._flush_threshold:
            log.debug("flush threshold reached: buffer=%d threshold=%d", self._buffer.size, self._flush_threshold)
            self._try_flush()

    def _add_span(self, trace_id: str, span: SpanContext) -> None:
        td = self._traces.get(trace_id)
        if not td:
            return
        td["spans"].append(span.to_dict())
        if span.tokens_used:
            td["total_tokens"] += span.tokens_used
        if span.model:
            td["model_used"] = span.model

    def _try_flush(self) -> None:
        try:
            asyncio.get_running_loop().create_task(self._flush())
        except RuntimeError:
            pass

    async def _flush(self) -> None:
        items = self._buffer.drain()
        if not items:
            return
        try:
            sent = await self._emitter.emit_batch(items)
            if sent < len(items):
                log.warning("flush partial: sent=%d/%d, re-buffering %d", sent, len(items), len(items) - sent)
            for item in items[sent:]:
                self._buffer.append(item)
        except Exception as exc:
            log.warning("flush failed: %s, re-buffering %d items", exc, len(items))
            for item in items:
                self._buffer.append(item)

    async def close(self) -> None:
        log.debug("sdk client closing, final flush")
        if self._flush_task and not self._flush_task.done():
            self._flush_task.cancel()
        await self._flush()
        await self._emitter.close()


_default_client: DexoraClient | None = None


def init(
    endpoint: str = "http://localhost:8000",
    agent_name: str = "default",
    buffer_size: int = 1024,
    api_key: str | None = None,
    scrub_pii: bool = True,
    scrub_patterns: list[str] | None = None,
) -> DexoraClient:
    global _default_client
    _default_client = DexoraClient(
        endpoint=endpoint, agent_name=agent_name, buffer_size=buffer_size,
        api_key=api_key, scrub_pii=scrub_pii, scrub_patterns=scrub_patterns,
    )
    return _default_client


def get_client() -> DexoraClient:
    global _default_client
    if _default_client is None:
        log.warning("dexora SDK not initialized, auto-init with defaults (call init() for custom config)")
        _default_client = DexoraClient()
    return _default_client


def _safe_capture(args: tuple, kwargs: dict, scrubber: PIIScrubber | None = None) -> dict:
    try:
        result = {"args": [repr(a)[:500] for a in args], "kwargs": {k: repr(v)[:500] for k, v in kwargs.items()}}
        return scrubber.scrub_dict(result) if scrubber else result
    except Exception:
        return {"error": "capture failed"}


def _safe_serialize(obj: Any, scrubber: PIIScrubber | None = None) -> dict:
    try:
        result = {"result": repr(obj)[:1000]}
        return scrubber.scrub_dict(result) if scrubber else result
    except Exception:
        return {"error": "serialize failed"}


def _run_span(client: DexoraClient, func_name: str, span_type: str, capture_input: bool, capture_output: bool):
    parent = _current_span.get()
    trace_id = parent.trace_id if parent and parent.trace_id else client.start_trace()
    span = SpanContext(
        trace_id=trace_id, parent_span_id=parent.span_id if parent else None,
        name=func_name, span_type=span_type,
    )
    return trace_id, span, parent


def trace(name: str | None = None, span_type: str = "chain", capture_input: bool = True, capture_output: bool = True) -> Callable:
    def dec(func: Callable) -> Callable:
        fn = name or func.__name__

        @functools.wraps(func)
        async def async_wrap(*a: Any, **kw: Any) -> Any:
            try:
                client = get_client()
                tid, span, parent = _run_span(client, fn, span_type, capture_input, capture_output)
            except Exception:
                log.debug("dexora tracing unavailable, executing without trace")
                return await func(*a, **kw)
            if capture_input:
                span.input_data = _safe_capture(a, kw, client._scrubber)
            tok = _current_span.set(span)
            try:
                result = await func(*a, **kw)
                if capture_output:
                    span.output_data = _safe_serialize(result, client._scrubber)
                return result
            except Exception as exc:
                span.metadata["error"] = str(exc)
                raise
            finally:
                try:
                    client._add_span(tid, span)
                    _current_span.reset(tok)
                    if parent is None:
                        client.end_trace(tid)
                except Exception:
                    log.debug("dexora span finalization failed")

        @functools.wraps(func)
        def sync_wrap(*a: Any, **kw: Any) -> Any:
            try:
                client = get_client()
                tid, span, parent = _run_span(client, fn, span_type, capture_input, capture_output)
            except Exception:
                log.debug("dexora tracing unavailable, executing without trace")
                return func(*a, **kw)
            if capture_input:
                span.input_data = _safe_capture(a, kw, client._scrubber)
            tok = _current_span.set(span)
            try:
                result = func(*a, **kw)
                if capture_output:
                    span.output_data = _safe_serialize(result, client._scrubber)
                return result
            except Exception as exc:
                span.metadata["error"] = str(exc)
                raise
            finally:
                try:
                    client._add_span(tid, span)
                    _current_span.reset(tok)
                    if parent is None:
                        client.end_trace(tid)
                except Exception:
                    log.debug("dexora span finalization failed")

        return async_wrap if asyncio.iscoroutinefunction(func) else sync_wrap
    return dec
