"""Failure replay bundle and OTLP export of a stored trace."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from dexora.sdk.adapters.otel_export import to_otlp_resource_spans
from dexora.server.models.trace import SpanResponse, TraceDetail
from dexora.server.replay import build_replay_bundle

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def make_trace(status: str = "failed", error: str | None = "timed out") -> TraceDetail:
    trace_id, root = uuid4(), uuid4()

    def span(i: int, name: str, **kw) -> SpanResponse:
        base = {
            "id": uuid4(), "trace_id": trace_id, "parent_span_id": root, "name": name,
            "span_type": "chain", "started_at": T0 + timedelta(seconds=i), "ended_at": T0,
            "input_data": None, "output_data": None, "tokens_used": None, "model": None,
            "metadata": {},
        }  # fmt: skip
        return SpanResponse(**base | kw)

    return TraceDetail(
        id=trace_id, agent_name="bot", status=status, started_at=T0, ended_at=T0, metadata={},
        total_tokens=1, total_cost_usd=0.0, model_used="m", created_at=T0,
        spans=[  # not in start order
            span(1, "llm", span_type="llm_call", metadata={"error": error} if error else {}),
            span(0, "root", id=root, parent_span_id=None, input_data={"query": "q"}),
        ],
    )  # fmt: skip


def test_bundle_orders_spans_and_names_the_failure() -> None:
    trace = make_trace()
    bundle = build_replay_bundle(trace)
    assert [s["name"] for s in bundle["spans"]] == ["root", "llm"]
    assert bundle["trace_id"] == str(trace.id)
    assert bundle["is_reproducible_failure"] is True
    assert (bundle["failure"]["name"], bundle["failure"]["error"]) == ("llm", "timed out")
    assert [i["input_data"] for i in bundle["replay_inputs"]] == [{"query": "q"}]


def test_no_failure_when_status_completed() -> None:
    bundle = build_replay_bundle(make_trace("completed", error=None))
    assert bundle["is_reproducible_failure"] is False
    assert bundle["failure"] is None


def test_stored_trace_exports_as_otlp() -> None:
    trace = make_trace()
    body = to_otlp_resource_spans(trace.model_dump(mode="json"))
    spans = body["resourceSpans"][0]["scopeSpans"][0]["spans"]
    assert {s["traceId"] for s in spans} == {trace.id.hex}
    assert [s["status"]["code"] for s in spans] == [2, 1]
    assert spans[1]["startTimeUnixNano"] == str(int(T0.timestamp()) * 10**9)
