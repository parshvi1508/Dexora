"""Drift detection endpoints: status and baseline."""

from __future__ import annotations

import logging
import re
import unicodedata
from typing import Any

import orjson
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from dexora.server.core.auth import require_admin
from dexora.server.core.errors import soft_endpoint
from dexora.server.models.drift import BaselineRequest, DriftAlert, DriftBaseline, DriftStatus

log = logging.getLogger(__name__)
router = APIRouter()
_AGENT_RE = re.compile(r"^[a-zA-Z0-9_\-. ]+$")


def _jsonb(val: Any) -> dict:
    if isinstance(val, (str, bytes)):
        return orjson.loads(val)
    return val if val else {}


@router.get("/drift/{agent_name}", response_model=None)
@soft_endpoint
async def get_drift_status(
    agent_name: str, request: Request, _scope: str = Depends(require_admin)
) -> DriftStatus | JSONResponse:
    if not agent_name or not _AGENT_RE.match(agent_name):
        log.debug("drift status rejected: invalid agent_name=%r", agent_name)
        return JSONResponse(
            status_code=400,
            content={
                "error": {
                    "code": "INVALID_AGENT_NAME",
                    "message": "invalid agent name",
                    "detail": {},
                }
            },
        )
    name = unicodedata.normalize("NFC", agent_name.strip())
    db, redis = request.app.state.db, request.app.state.redis

    cached = await redis.get(f"drift:status:{name}")
    if cached:
        log.debug("drift status cache hit: agent=%s", name)
        return DriftStatus(**cached)

    baseline_row = await db.fetchrow("SELECT * FROM drift_baselines WHERE agent_name=$1", name)
    alert_rows = await db.fetch(
        """SELECT * FROM drift_alerts WHERE agent_name=$1 AND resolved_at IS NULL
           ORDER BY triggered_at DESC""",
        name,
    )

    baseline = (
        DriftBaseline(
            id=baseline_row["id"],
            agent_name=baseline_row["agent_name"],
            attribution_distribution=_jsonb(baseline_row["attribution_distribution"]),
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
            details=_jsonb(r["details"]),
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
        await redis.set(f"drift:status:{name}", result.model_dump(mode="json"), 300)
    except Exception:
        pass
    return result


@router.post("/drift/baseline", status_code=201, response_model=None)
@soft_endpoint
async def create_baseline(
    payload: BaselineRequest, request: Request, _scope: str = Depends(require_admin)
) -> dict | JSONResponse:
    if not payload.agent_name or not _AGENT_RE.match(payload.agent_name):
        log.debug("baseline rejected: invalid agent_name=%r", payload.agent_name)
        return JSONResponse(
            status_code=400,
            content={
                "error": {
                    "code": "INVALID_AGENT_NAME",
                    "message": "invalid agent name",
                    "detail": {},
                }
            },
        )
    name = unicodedata.normalize("NFC", payload.agent_name.strip())
    db, task_runner = request.app.state.db, request.app.state.task_runner

    from dexora.server.engines.drift import compute_baseline

    tid = task_runner.submit(
        f"baseline:{name}",
        compute_baseline(db=db, agent_name=name, min_samples=payload.min_samples),
    )
    log.info(
        "baseline compute queued: task=%s agent=%s min_samples=%d", tid, name, payload.min_samples
    )
    return {"task_id": tid, "agent_name": name, "status": "computing"}
