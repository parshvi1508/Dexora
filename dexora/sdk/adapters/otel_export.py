"""OTLP/JSON export of Dexora spans — zero dependency (ADR-005: compatible, not dependent).

Converts Dexora's own trace/span dicts (the shape `SpanContext.to_dict()` and the
`traces.ingest` payload already use) into the OTLP/JSON wire format described by
opentelemetry-proto's trace.proto (ExportTraceServiceRequest). That format is what a
real OTel Collector's `otlphttp` receiver accepts over HTTP with
`Content-Type: application/json`, and what `opentelemetry.trace.format_trace_id` /
`format_span_id` produce for display — so the ids emitted here use the same
lowercase, zero-padded hex convention OTel itself uses.

This module imports nothing beyond the stdlib. It does not require
opentelemetry-sdk to be installed; see adapters/otel_bridge.py for the
opentelemetry-sdk-dependent SpanProcessor that bridges real OTel spans into Dexora.

Known limitation: Dexora span/trace ids are 128-bit (uuid4().hex, 32 hex chars),
but the OTLP spec requires an 8-byte (16 hex char) span id. We take the low 16
hex chars of the Dexora span id as the OTLP span id. Collisions are possible in
theory (two Dexora spans sharing their lower 64 bits) but are not a practical
concern at Dexora's span volumes, and this only affects the exported copy —
Dexora's own storage keeps the full id.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from dexora import __version__

# OTLP Span.SpanKind (trace.proto): 0=UNSPECIFIED 1=INTERNAL 2=SERVER 3=CLIENT
# 4=PRODUCER 5=CONSUMER
_OTLP_KIND_BY_SPAN_TYPE = {
    "chain": 1,
    "llm_call": 3,
    "tool_call": 3,
    "retrieval": 3,
}
# OTLP Status.StatusCode: 0=UNSET, 1=OK, 2=ERROR
_STATUS_OK = 1
_STATUS_ERROR = 2


def _clean_hex(value: Any) -> str:
    return str(value).replace("-", "").lower()


def _to_hex_id(value: Any, nhex: int) -> str:
    """Normalize a Dexora id (uuid4 hex, possibly dashed) to an `nhex`-char hex id.

    Oversized ids are truncated to their low `nhex` hex digits (see module
    docstring); undersized ones are zero-padded on the left, matching how
    opentelemetry.trace.format_trace_id/format_span_id zero-pad short ids.
    """
    cleaned = _clean_hex(value)
    if len(cleaned) >= nhex:
        return cleaned[-nhex:]
    return cleaned.rjust(nhex, "0")


def _iso_to_unix_nano(iso_str: str) -> int:
    dt = datetime.fromisoformat(iso_str)
    return int(dt.timestamp() * 1_000_000_000)


def _attr_value(value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    return {"stringValue": str(value)}


def _dict_to_otlp_attributes(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"key": str(k), "value": _attr_value(v)} for k, v in data.items() if v is not None]


def to_otlp_span(span: dict[str, Any], trace_id: Any) -> dict[str, Any]:
    """Convert one Dexora span dict into an OTLP/JSON `Span` message shape.

    `span` is the dict shape produced by `SpanContext.to_dict()` / stored in
    the `spans` table: keys `id`, `parent_span_id`, `name`, `span_type`,
    `started_at`, `ended_at`, `tokens_used`, `model`, `metadata`.
    """
    metadata = span.get("metadata") or {}
    has_error = bool(metadata.get("error"))
    start_ns = _iso_to_unix_nano(span["started_at"])
    end_ns = _iso_to_unix_nano(span["ended_at"]) if span.get("ended_at") else start_ns

    attributes = _dict_to_otlp_attributes(
        {
            "dexora.span_type": span.get("span_type"),
            "dexora.model": span.get("model"),
            "dexora.tokens_used": span.get("tokens_used"),
            **{f"dexora.metadata.{k}": v for k, v in metadata.items()},
        }
    )

    parent_id = span.get("parent_span_id")
    return {
        "traceId": _to_hex_id(trace_id, 32),
        "spanId": _to_hex_id(span["id"], 16),
        "parentSpanId": _to_hex_id(parent_id, 16) if parent_id else "",
        "name": span.get("name") or "",
        "kind": _OTLP_KIND_BY_SPAN_TYPE.get(str(span.get("span_type")), 1),
        "startTimeUnixNano": str(start_ns),
        "endTimeUnixNano": str(end_ns),
        "attributes": attributes,
        "status": {"code": _STATUS_ERROR if has_error else _STATUS_OK},
    }


def to_otlp_resource_spans(trace: dict[str, Any]) -> dict[str, Any]:
    """Wrap a Dexora trace (with its `spans` list) into a full OTLP/JSON export
    request body, postable as-is to a collector's `/v1/traces` otlphttp endpoint.
    """
    trace_id = trace.get("id") or trace.get("trace_id")
    spans = [to_otlp_span(s, trace_id) for s in trace.get("spans", [])]
    return {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": _dict_to_otlp_attributes(
                        {
                            "service.name": trace.get("agent_name", "dexora"),
                        }
                    ),
                },
                "scopeSpans": [
                    {
                        "scope": {"name": "dexora.sdk", "version": __version__},
                        "spans": spans,
                    }
                ],
            }
        ],
    }
