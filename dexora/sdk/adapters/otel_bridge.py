"""Bridge real OpenTelemetry spans into Dexora (ADR-005: "mixed tracing" edge case).

Requires opentelemetry-sdk (the `otel` extra). This module is the one place in
the codebase that imports it — core tracing (dexora/sdk/core.py) never does,
per ADR-005. Same pattern as adapters/langchain.py hard-importing langchain_core:
an opt-in adapter, not a dependency of the SDK itself.

Usage:
    from opentelemetry.sdk.trace import TracerProvider
    from dexora.sdk.adapters.otel_bridge import DexoraSpanProcessor

    provider = TracerProvider()
    provider.add_span_processor(DexoraSpanProcessor())
    # spans created through `provider`'s tracers now also flow into Dexora,
    # correlated by OTel's own trace id (Dexora trace ids and OTel trace ids
    # use the same 32-hex-char format, so no translation is needed there).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor
from opentelemetry.trace import StatusCode, format_span_id, format_trace_id

from dexora.sdk import payload as pl
from dexora.sdk.core import DexoraClient, get_client

log = logging.getLogger(__name__)

# OTel span kind -> Dexora span_type
_SPAN_TYPE_BY_KIND = {"CLIENT": "tool_call", "PRODUCER": "tool_call", "CONSUMER": "tool_call"}


def _uuid(hex_id: str) -> str:
    """OTel ids as UUIDs. A 64-bit span id keeps its value in the low bits."""
    return pl.to_uuid(hex_id.rjust(32, "0"))


def _iso(ns: int) -> str:
    return datetime.fromtimestamp(ns / 1_000_000_000, tz=UTC).isoformat()


def _tokens(attrs: dict[str, Any]) -> int | None:
    total = attrs.get("llm.tokens_used") or attrs.get("gen_ai.usage.total_tokens")
    if not total:
        used = [attrs.get(f"gen_ai.usage.{k}_tokens") or 0 for k in ("input", "output")]
        total = sum(n for n in used if isinstance(n, (int, float)))
    return int(total) if isinstance(total, (int, float)) and total > 0 else None


def _is_local_root(span: Any) -> bool:
    """The first span of this process: it has no parent, or its parent is in another service."""
    return span.parent is None or span.parent.is_remote


def otel_span_to_dexora_dict(span: ReadableSpan) -> dict[str, Any]:
    """Convert a finished OTel span into the dict shape of `SpanContext.to_dict()`."""
    ctx = span.get_span_context()
    if ctx is None:
        raise ValueError("span has no context")
    attrs = dict(span.attributes or {})
    start_ns = span.start_time or 0
    model = attrs.get("llm.model") or attrs.get("gen_ai.request.model")
    metadata, _ = pl.capture(attrs)
    if span.status.status_code == StatusCode.ERROR:
        metadata["error"] = span.status.description or "error"
    kind = _SPAN_TYPE_BY_KIND.get(span.kind.name, "chain")
    return {
        "id": _uuid(format_span_id(ctx.span_id)),
        "parent_span_id": None
        if span.parent is None or _is_local_root(span)
        else _uuid(format_span_id(span.parent.span_id)),
        "name": pl.clean_str(span.name)[:256] or "span",
        "span_type": "llm_call" if model else kind,
        "started_at": _iso(start_ns),
        "ended_at": _iso(span.end_time or start_ns),
        "input_data": None,
        "output_data": None,
        "tokens_used": _tokens(attrs),
        "model": pl.clean_str(str(model))[:128] if model else None,
        "metadata": metadata,
    }


class DexoraSpanProcessor(SpanProcessor):
    """Forwards every finished OTel span into Dexora, grouped by OTel's own trace id.

    A trace is sent when the first span of this process ends. Spans that end later are not
    recorded. Like every SDK entry point, this never raises into the host application.
    """

    def __init__(self, client: DexoraClient | None = None) -> None:
        self._client = client

    @property
    def client(self) -> DexoraClient:
        return self._client or get_client()

    def on_start(self, span: Any, parent_context: Any = None) -> None:
        try:
            trace_id = format_trace_id(span.get_span_context().trace_id)
            if _is_local_root(span) and not self.client.has_trace(trace_id):
                self.client.start_trace(trace_id)
        except Exception:
            log.warning("dexora: could not start an OTel trace", exc_info=True)

    def on_end(self, span: ReadableSpan) -> None:
        try:
            ctx = span.get_span_context()
            if ctx is None:
                return
            trace_id = format_trace_id(ctx.trace_id)
            root = _is_local_root(span)
            self.client._append_span(trace_id, root, lambda: otel_span_to_dexora_dict(span))
            if root:
                failed = span.status.status_code == StatusCode.ERROR
                self.client.end_trace(trace_id, "failed" if failed else "completed")
        except Exception:
            log.warning("dexora: could not record OTel span %r", span.name, exc_info=True)

    def shutdown(self) -> None:
        self.force_flush()

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        return self.client.flush_sync(timeout_millis / 1000)


__all__ = ["DexoraSpanProcessor", "otel_span_to_dexora_dict"]
