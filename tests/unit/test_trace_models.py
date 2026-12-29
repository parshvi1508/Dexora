"""Tests for Pydantic trace/span models."""

from datetime import UTC, datetime

from dexora.server.core.jsonsafe import clean_json
from dexora.server.models.trace import SpanCreate, TraceIngest


class TestTraceIngest:
    def test_minimal(self) -> None:
        t = TraceIngest(agent_name="test", started_at=datetime.now(UTC))
        assert t.agent_name == "test"
        assert t.status == "running"
        assert t.total_tokens == 0
        assert t.spans == []

    def test_with_spans(self) -> None:
        now = datetime.now(UTC)
        span = SpanCreate(name="call_1", span_type="llm_call", started_at=now)
        t = TraceIngest(agent_name="test", started_at=now, spans=[span])
        assert len(t.spans) == 1
        assert t.spans[0].span_type == "llm_call"

    def test_uuid_auto_generated(self) -> None:
        t = TraceIngest(agent_name="test", started_at=datetime.now(UTC))
        assert t.id is not None


class TestSpanCreate:
    def test_all_span_types(self) -> None:
        now = datetime.now(UTC)
        for st in ["chain", "llm_call", "tool_call", "retrieval"]:
            span = SpanCreate(name="test", span_type=st, started_at=now)
            assert span.span_type == st

    def test_optional_fields_default_none(self) -> None:
        now = datetime.now(UTC)
        span = SpanCreate(name="test", span_type="chain", started_at=now)
        assert span.parent_span_id is None
        assert span.ended_at is None
        assert span.input_data is None
        assert span.tokens_used is None


def test_half_an_emoji_does_not_break_storage() -> None:
    cleaned = clean_json({"k\ud83d": ["cut \ud83d", "whole \U0001f600"]})
    assert cleaned == {"k?": ["cut ?", "whole \U0001f600"]}
