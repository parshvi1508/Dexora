"""Attribution models. Minimal, no redundancy."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class AttributionResult(BaseModel):
    id: UUID
    span_id: UUID
    method: str
    input_segments: list[dict]
    scores: list[float]
    computed_at: datetime
    confidence: float | None


class AttributionRequest(BaseModel):
    span_id: UUID
    method: str = "perturbation"
    max_segments: int = Field(default=100, ge=1, le=500)


class CounterfactualRequest(BaseModel):
    span_id: UUID
    remove_segment_index: int = Field(ge=0)
