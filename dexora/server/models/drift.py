"""Drift models. Minimal."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class DriftBaseline(BaseModel):
    id: UUID
    agent_name: str
    attribution_distribution: dict
    computed_at: datetime
    sample_count: int


class DriftAlert(BaseModel):
    id: UUID
    agent_name: str
    kl_divergence: float
    threshold: float
    triggered_at: datetime
    resolved_at: datetime | None
    details: dict | None


class DriftStatus(BaseModel):
    agent_name: str
    has_baseline: bool
    baseline: DriftBaseline | None = None
    active_alerts: list[DriftAlert] = []
    is_drifting: bool = False


class BaselineRequest(BaseModel):
    agent_name: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_\-. ]+$")
    min_samples: int = Field(default=50, ge=10, le=10000)
