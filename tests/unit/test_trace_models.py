"""Tests for Pydantic trace/span models."""

from datetime import datetime, timezone

from dexora.server.models.trace import SpanCreate, TraceIngest


class TestTraceIngest:
    def test_minimal(self) -> None:
        t = TraceIngest(agent_name="test", started_at=datetime.now(timezone.utc))
        assert t.agent_name == "test"
        assert t.status == "running"
        assert t.total_tokens == 0
        assert t.spans == []

    def test_with_spans(self) -> None:
        now = datetime.now(timezone.utc)
        span = SpanCreate(name="call_1", span_type="llm_call", started_at=now)
        t = TraceIngest(agent_name="test", started_at=now, spans=[span])
        assert len(t.spans) == 1
        assert t.spans[0].span_type == "llm_call"

    def test_uuid_auto_generated(self) -> None:
        t = TraceIngest(agent_name="test", started_at=datetime.now(timezone.utc))
        assert t.id is not None


class TestSpanCreate:
    def test_all_span_types(self) -> None:
        now = datetime.now(timezone.utc)
        for st in ["chain", "llm_call", "tool_call", "retrieval"]:
            span = SpanCreate(name="test", span_type=st, started_at=now)
            assert span.span_type == st

    def test_optional_fields_default_none(self) -> None:
        now = datetime.now(timezone.utc)
        span = SpanCreate(name="test", span_type="chain", started_at=now)
        assert span.parent_span_id is None
        assert span.ended_at is None
        assert span.input_data is None
        assert span.tokens_used is None
