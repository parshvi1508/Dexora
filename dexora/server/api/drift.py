"""Drift detection endpoints: status and baseline."""

from __future__ import annotations

import logging
import re
import unicodedata

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from dexora.server.core.auth import AuthContext, require_admin
from dexora.server.core.errors import error_response, soft_endpoint
from dexora.server.core.jsonsafe import loads
from dexora.server.models.drift import BaselineRequest, DriftAlert, DriftBaseline, DriftStatus
from dexora.server.models.trace import AGENT_NAME_PATTERN

log = logging.getLogger(__name__)
router = APIRouter()
_AGENT_RE = re.compile(AGENT_NAME_PATTERN)


@router.get("/drift/{agent_name}", response_model=None)
@soft_endpoint
async def get_drift_status(
    agent_name: str, request: Request, ctx: AuthContext = Depends(require_admin)
) -> DriftStatus | JSONResponse:
    if not agent_name or not _AGENT_RE.fullmatch(agent_name):
        log.debug("drift status rejected: invalid agent_name=%r", agent_name)
        return error_response(400, "INVALID_AGENT_NAME", "invalid agent name")
    name = unicodedata.normalize("NFC", agent_name)
    db, redis = request.app.state.db, request.app.state.redis

    cache_key = f"drift:status:{ctx.tenant_id}:{name}"
    cached = await redis.get(cache_key)
    if cached:
        log.debug("drift status cache hit: agent=%s", name)
        return DriftStatus(**cached)

    baseline_row = await db.fetchrow(
        "SELECT * FROM drift_baselines WHERE agent_name=$1 AND tenant_id=$2", name, ctx.tenant_id
    )
    alert_rows = await db.fetch(
        """SELECT * FROM drift_alerts WHERE agent_name=$1 AND tenant_id=$2
           AND resolved_at IS NULL ORDER BY triggered_at DESC""",
        name,
        ctx.tenant_id,
    )

    baseline = (
        DriftBaseline(
            id=baseline_row["id"],
            agent_name=baseline_row["agent_name"],
            attribution_distribution=loads(baseline_row["attribution_distribution"]) or {},
            computed_at=baseline_row["computed_at"],
            sample_count=baseline_row["sample_count"],
        )
        if baseline_row
        else None
    )

    alerts = [
        DriftAlert(
            id=r["id"],
            agent_name=r["agent_name"],
            kl_divergence=r["kl_divergence"],
            threshold=r["threshold"],
            triggered_at=r["triggered_at"],
            resolved_at=r["resolved_at"],
            details=loads(r["details"]) or {},
        )
        for r in alert_rows
    ]

    result = DriftStatus(
        agent_name=name,
        has_baseline=baseline is not None,
        baseline=baseline,
        active_alerts=alerts,
        is_drifting=len(alerts) > 0,
    )

    try:
        await redis.set(cache_key, result.model_dump(mode="json"), 300)
    except Exception:
        pass
    return result


@router.post("/drift/baseline", status_code=201, response_model=None)
@soft_endpoint
async def create_baseline(
    payload: BaselineRequest, request: Request, ctx: AuthContext = Depends(require_admin)
) -> dict | JSONResponse:
    if not payload.agent_name or not _AGENT_RE.fullmatch(payload.agent_name):
        log.debug("baseline rejected: invalid agent_name=%r", payload.agent_name)
        return error_response(400, "INVALID_AGENT_NAME", "invalid agent name")
    name = unicodedata.normalize("NFC", payload.agent_name)
    db, task_runner = request.app.state.db, request.app.state.task_runner

    available = await db.fetchval(
        """SELECT COUNT(*) FROM attributions a JOIN spans s ON a.span_id=s.id
           JOIN traces t ON s.trace_id=t.id WHERE t.agent_name=$1 AND t.tenant_id=$2""",
        name,
        ctx.tenant_id,
    )
    if available < payload.min_samples:
        return error_response(
            409,
            "NOT_ENOUGH_SAMPLES",
            "a baseline needs more attributions of this agent",
            {"available": available, "needed": payload.min_samples},
        )

    from dexora.server.engines.drift import compute_baseline

    tid = task_runner.submit(
        f"baseline:{name}",
        compute_baseline(
            db=db, agent_name=name, min_samples=payload.min_samples, tenant_id=ctx.tenant_id
        ),
    )
    log.info(
        "baseline compute queued: task=%s agent=%s min_samples=%d", tid, name, payload.min_samples
    )
    return {"task_id": tid, "agent_name": name, "status": "computing"}
