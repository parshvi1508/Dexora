"""Attribution models. Minimal, no redundancy."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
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
    details: dict = {}


class AttributionRequest(BaseModel):
    span_id: UUID


class CounterfactualRequest(BaseModel):
    span_id: UUID
    remove_parts: list[Annotated[int, Field(ge=0)]] = Field(min_length=1, max_length=50)
