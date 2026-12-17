"""Trace and span models. Strict validation at API boundary."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import BaseModel, Field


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
    name: str = Field(min_length=1, max_length=256)
    span_type: SpanType
    started_at: datetime
    ended_at: datetime | None = None
    input_data: dict | None = None
    output_data: dict | None = None
    tokens_used: int | None = Field(default=None, ge=0)
    model: str | None = Field(default=None, max_length=128)
    metadata: dict = Field(default_factory=dict)


class TraceIngest(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    agent_name: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_\-. ]+$")
    status: TraceStatus = TraceStatus.RUNNING
    started_at: datetime
    ended_at: datetime | None = None
    metadata: dict = Field(default_factory=dict)
    total_tokens: int = Field(default=0, ge=0)
    total_cost_usd: float = Field(default=0.0, ge=0.0)
    model_used: str | None = Field(default=None, max_length=128)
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
