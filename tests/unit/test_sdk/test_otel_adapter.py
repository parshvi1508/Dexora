"""OTel-compatibility tests (ADR-005: compatible, not dependent).

Covers both directions:
  - zero-dependency OTLP/JSON export (otel_export.py)
  - a real round trip through the opentelemetry SDK (otel_bridge.py), using
    opentelemetry-sdk as a test-only dependency (pyproject `otel` extra) —
    dexora.sdk.core itself never imports it.
"""

from __future__ import annotations

import uuid
from uuid import UUID

import pytest

from dexora.sdk.adapters.otel_export import to_otlp_resource_spans, to_otlp_span

otel_sdk = pytest.importorskip(
    "opentelemetry.sdk.trace",
    reason="opentelemetry-sdk is a test-only dependency (pyproject `otel` extra)",
)


class TestOtlpExportShape:
    def test_to_otlp_span_shape(self, sample_trace_payload: dict) -> None:
        span = sample_trace_payload["spans"][0]
        otlp = to_otlp_span(span, sample_trace_payload["id"])

        assert set(otlp) == {
            "traceId",
            "spanId",
            "parentSpanId",
            "name",
            "kind",
            "startTimeUnixNano",
            "endTimeUnixNano",
            "attributes",
            "status",
        }
        assert len(otlp["traceId"]) == 32 and all(c in "0123456789abcdef" for c in otlp["traceId"])
        assert len(otlp["spanId"]) == 16 and all(c in "0123456789abcdef" for c in otlp["spanId"])
        assert otlp["startTimeUnixNano"].isdigit()
        assert otlp["endTimeUnixNano"].isdigit()
        assert otlp["status"]["code"] in (1, 2)
        assert otlp["name"] == span["name"]

    def test_parent_span_id_present_when_set(self) -> None:
        now = "2026-01-01T00:00:00+00:00"
        parent_id = str(uuid.uuid4())
        span = {
            "id": str(uuid.uuid4()),
            "parent_span_id": parent_id,
            "name": "child",
            "span_type": "tool_call",
            "started_at": now,
            "ended_at": now,
            "tokens_used": None,
            "model": None,
            "metadata": {},
        }
        otlp = to_otlp_span(span, str(uuid.uuid4()))
        assert otlp["parentSpanId"] != ""
        assert len(otlp["parentSpanId"]) == 16

    def test_parent_span_id_empty_when_root(self) -> None:
        now = "2026-01-01T00:00:00+00:00"
        span = {
            "id": str(uuid.uuid4()),
            "parent_span_id": None,
            "name": "root",
            "span_type": "chain",
            "started_at": now,
            "ended_at": now,
            "tokens_used": None,
            "model": None,
            "metadata": {},
        }
        otlp = to_otlp_span(span, str(uuid.uuid4()))
        assert otlp["parentSpanId"] == ""

    def test_error_metadata_maps_to_error_status(self) -> None:
        now = "2026-01-01T00:00:00+00:00"
        span = {
            "id": str(uuid.uuid4()),
            "parent_span_id": None,
            "name": "failing_call",
            "span_type": "llm_call",
            "started_at": now,
            "ended_at": now,
            "tokens_used": None,
            "model": None,
            "metadata": {"error": "boom"},
        }
        otlp = to_otlp_span(span, str(uuid.uuid4()))
        assert otlp["status"]["code"] == 2  # OTLP StatusCode.ERROR

    def test_to_otlp_resource_spans_wraps_full_trace(self, sample_trace_payload: dict) -> None:
        request = to_otlp_resource_spans(sample_trace_payload)

        assert "resourceSpans" in request
        rs = request["resourceSpans"][0]
        service_name = rs["resource"]["attributes"][0]["value"]["stringValue"]
        assert service_name == sample_trace_payload["agent_name"]
        spans = rs["scopeSpans"][0]["spans"]
        assert len(spans) == len(sample_trace_payload["spans"])
        assert all(s["traceId"] == spans[0]["traceId"] for s in spans)


def _bridge():
    from opentelemetry.sdk.trace import TracerProvider

    from dexora.sdk.adapters.otel_bridge import DexoraSpanProcessor
    from dexora.sdk.core import DexoraClient
    from dexora.sdk.emitter import Emitter

    sent: list[dict] = []

    class Capture(Emitter):
        async def emit(self, payload):
            sent.append(payload)
            return True

        async def emit_batch(self, payloads):
            sent.extend(payloads)
            return len(payloads)

        async def close(self):
            pass

    client = DexoraClient(emitter=Capture(), scrub_pii=False)
    provider = TracerProvider()
    provider.add_span_processor(DexoraSpanProcessor(client=client))
    return client, provider, provider.get_tracer("dexora-test"), sent


class TestOtelBridgeRoundTrip:
    """Real OTel spans -> Dexora -> OTLP/JSON, validated against OTel's own id formatting."""

    def test_span_processor_forwards_into_dexora_client(self) -> None:
        from opentelemetry.trace import format_span_id, format_trace_id

        client, provider, tracer, sent = _bridge()

        with tracer.start_as_current_span("parent-op") as parent:
            trace_id_hex = format_trace_id(parent.get_span_context().trace_id)
            parent_span_id_hex = format_span_id(parent.get_span_context().span_id)
            with tracer.start_as_current_span("child-op"):
                pass

        provider.force_flush()
        provider.shutdown()

        assert not client.has_trace(trace_id_hex)
        assert len(sent) == 1
        trace = sent[0]
        assert UUID(trace["id"]).hex == trace_id_hex
        assert trace["status"] == "completed"
        assert len(trace["spans"]) == 2

        names = {s["name"] for s in trace["spans"]}
        assert names == {"parent-op", "child-op"}

        parent_dict = next(s for s in trace["spans"] if s["name"] == "parent-op")
        # Dexora ids are full UUID hex (32 chars); OTel's are 64-bit (16 chars).
        # The bridge zero-pads, so the original OTel id survives in the low bits.
        assert UUID(parent_dict["id"]).hex == parent_span_id_hex.rjust(32, "0")
        assert parent_dict["parent_span_id"] is None

        child_dict = next(s for s in trace["spans"] if s["name"] == "child-op")
        assert child_dict["parent_span_id"] == parent_dict["id"]

    def test_bridged_span_re_exports_as_valid_otlp(self) -> None:
        """Full round trip: OTel span -> Dexora dict -> OTLP/JSON -> id sanity check
        against opentelemetry.trace's own formatting, proving the shapes agree."""
        from opentelemetry.trace import format_trace_id

        client, provider, tracer, sent = _bridge()

        with tracer.start_as_current_span("solo-op") as span:
            expected_trace_id = format_trace_id(span.get_span_context().trace_id)

        provider.force_flush()
        trace = sent[0]

        otlp_request = to_otlp_resource_spans(trace)
        otlp_span = otlp_request["resourceSpans"][0]["scopeSpans"][0]["spans"][0]

        assert otlp_span["traceId"] == expected_trace_id
        assert otlp_span["name"] == "solo-op"
        assert otlp_span["parentSpanId"] == ""

    def test_remote_parent_errors_and_gen_ai_attributes(self) -> None:
        """A service called by another one still sends its part of the trace."""
        from opentelemetry.trace import (
            NonRecordingSpan,
            SpanContext,
            Status,
            StatusCode,
            TraceFlags,
            set_span_in_context,
        )

        client, provider, tracer, sent = _bridge()
        remote = SpanContext(0xABC, 0xDEF, is_remote=True, trace_flags=TraceFlags(1))
        with tracer.start_as_current_span(
            "chat", context=set_span_in_context(NonRecordingSpan(remote))
        ) as span:
            span.set_attribute("gen_ai.request.model", "m")
            span.set_attribute("gen_ai.usage.input_tokens", 3)
            span.set_attribute("gen_ai.usage.output_tokens", 4)
            span.set_status(Status(StatusCode.ERROR, "boom"))
        provider.force_flush()

        (trace,) = sent
        assert (trace["status"], trace["total_tokens"], trace["model_used"]) == ("failed", 7, "m")
        (only,) = trace["spans"]
        assert (only["span_type"], only["parent_span_id"]) == ("llm_call", None)
        assert only["metadata"]["error"] == "boom"
