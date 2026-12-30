"""Drift models. Minimal."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from dexora.server.core.config import settings
from dexora.server.models.trace import AGENT_NAME_PATTERN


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
    baseline_at: datetime | None = None
    baseline_runs: int = 0
    threshold: float
    signals: list[dict] = []
    active_alerts: list[DriftAlert] = []
    is_drifting: bool = False


class BaselineRequest(BaseModel):
    agent_name: str = Field(min_length=1, max_length=128, pattern=AGENT_NAME_PATTERN)
    min_samples: int = Field(default_factory=lambda: settings.drift_min_samples, ge=10, le=10000)
