"""Drift endpoints: agents, status and baseline."""

from __future__ import annotations

import re
import unicodedata

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from dexora.server.core.auth import AuthContext, require_admin
from dexora.server.core.config import settings
from dexora.server.core.errors import error_response, soft_endpoint
from dexora.server.core.jsonsafe import loads
from dexora.server.engines.drift import compute_baseline, measure
from dexora.server.models.drift import BaselineRequest, DriftAlert, DriftStatus
from dexora.server.models.trace import AGENT_NAME_PATTERN

router = APIRouter()
_AGENT_RE = re.compile(AGENT_NAME_PATTERN)


@router.get("/drift", response_model=None)
@soft_endpoint
async def list_agents(request: Request, ctx: AuthContext = Depends(require_admin)) -> dict:
    rows = await request.app.state.db.fetch(
        """SELECT t.agent_name, COUNT(*) AS runs,
                  COUNT(*) FILTER (WHERE t.status='failed') AS failed,
                  MAX(t.started_at) AS last_run,
                  EXISTS (SELECT 1 FROM drift_baselines b WHERE b.tenant_id=$1
                          AND b.agent_name=t.agent_name) AS has_baseline,
                  EXISTS (SELECT 1 FROM drift_alerts a WHERE a.tenant_id=$1
                          AND a.agent_name=t.agent_name AND a.resolved_at IS NULL) AS is_drifting
           FROM traces t WHERE t.tenant_id=$1
           GROUP BY t.agent_name ORDER BY MAX(t.started_at) DESC LIMIT 100""",
        ctx.tenant_id,
    )
    return {"agents": [dict(r) for r in rows], "baseline_runs": settings.drift_min_samples}


@router.get("/drift/{agent_name}", response_model=None)
@soft_endpoint
async def get_drift_status(
    agent_name: str, request: Request, ctx: AuthContext = Depends(require_admin)
) -> DriftStatus | JSONResponse:
    if not _AGENT_RE.fullmatch(agent_name):
        return error_response(400, "INVALID_AGENT_NAME", "invalid agent name")
    name = unicodedata.normalize("NFC", agent_name)
    db = request.app.state.db
    baseline = await db.fetchrow(
        """SELECT computed_at, sample_count FROM drift_baselines
           WHERE agent_name=$1 AND tenant_id=$2""",
        name,
        ctx.tenant_id,
    )
    alerts = await db.fetch(
        """SELECT id,agent_name,kl_divergence,threshold,triggered_at,resolved_at,details
           FROM drift_alerts WHERE agent_name=$1 AND tenant_id=$2
           AND resolved_at IS NULL ORDER BY triggered_at DESC""",
        name,
        ctx.tenant_id,
    )
    signals = await measure(db, name, settings.drift_kl_threshold, ctx.tenant_id)
    return DriftStatus(
        agent_name=name,
        has_baseline=baseline is not None,
        baseline_at=baseline["computed_at"] if baseline else None,
        baseline_runs=baseline["sample_count"] if baseline else 0,
        threshold=settings.drift_kl_threshold,
        signals=signals,
        active_alerts=[
            DriftAlert(**{**dict(r), "details": loads(r["details"]) or {}}) for r in alerts
        ],
        is_drifting=any(s["drifting"] for s in signals),
    )


@router.post("/drift/baseline", status_code=201, response_model=None)
@soft_endpoint
async def create_baseline(
    payload: BaselineRequest, request: Request, ctx: AuthContext = Depends(require_admin)
) -> dict | JSONResponse:
    """The latest runs of the agent become what is normal for it."""
    name = unicodedata.normalize("NFC", payload.agent_name)
    if not await compute_baseline(
        request.app.state.db, name, payload.min_samples, tenant_id=ctx.tenant_id
    ):
        return error_response(
            409,
            "NOT_ENOUGH_SAMPLES",
            f"a baseline needs {payload.min_samples} finished runs of this agent",
            {"needed": payload.min_samples},
        )
    return {"agent_name": name, "status": "created"}
