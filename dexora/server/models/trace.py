"""Trace and span models. Strict validation at API boundary."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any
from uuid import UUID, uuid4

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field

from dexora.server.core.jsonsafe import clean_json

PG_INT_MAX = 2_147_483_647
AGENT_NAME_PATTERN = r"^[\w\-. ]*[\w\-.][\w\-. ]*$"  # not only spaces


def _as_utc(value: datetime) -> datetime:
    if not 1970 <= value.year <= 9000:  # beyond this, time zone arithmetic overflows
        raise ValueError("the year must be between 1970 and 9000")
    return value if value.tzinfo else value.replace(tzinfo=UTC)


UtcDatetime = Annotated[datetime, AfterValidator(_as_utc)]
CleanStr = Annotated[str, BeforeValidator(clean_json)]
CleanDict = Annotated[dict[str, Any], BeforeValidator(clean_json)]


class TraceStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class SpanType(StrEnum):
    LLM_CALL = "llm_call"
    TOOL_CALL = "tool_call"
    RETRIEVAL = "retrieval"
    CHAIN = "chain"


class SpanCreate(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    parent_span_id: UUID | None = None
    name: CleanStr = Field(min_length=1, max_length=256)
    span_type: SpanType
    started_at: UtcDatetime
    ended_at: UtcDatetime | None = None
    input_data: CleanDict | None = None
    output_data: CleanDict | None = None
    tokens_used: int | None = Field(default=None, ge=0, le=PG_INT_MAX)
    model: CleanStr | None = Field(default=None, max_length=128)
    metadata: CleanDict = Field(default_factory=dict)


class TraceIngest(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    agent_name: str = Field(min_length=1, max_length=128, pattern=AGENT_NAME_PATTERN)
    status: TraceStatus = TraceStatus.RUNNING
    started_at: UtcDatetime
    ended_at: UtcDatetime | None = None
    metadata: CleanDict = Field(default_factory=dict)
    total_tokens: int = Field(default=0, ge=0, le=PG_INT_MAX)
    total_cost_usd: float = Field(default=0.0, ge=0.0, lt=10_000)
    model_used: CleanStr | None = Field(default=None, max_length=128)
    spans: list[SpanCreate] = Field(default_factory=list, max_length=500)


class SpanResponse(BaseModel):
    id: UUID
    trace_id: UUID
    parent_span_id: UUID | None
    name: str
    span_type: str
    started_at: datetime
    ended_at: datetime | None
    input_data: dict | None
    output_data: dict | None
    tokens_used: int | None
    model: str | None
    metadata: dict


class TraceResponse(BaseModel):
    id: UUID
    agent_name: str
    status: str
    started_at: datetime
    ended_at: datetime | None
    metadata: dict
    total_tokens: int
    total_cost_usd: float
    model_used: str | None
    created_at: datetime


class TraceDetail(TraceResponse):
    spans: list[SpanResponse] = Field(default_factory=list)


class TraceListResponse(BaseModel):
    traces: list[TraceResponse]
    total: int
    next_cursor: str | None = None
