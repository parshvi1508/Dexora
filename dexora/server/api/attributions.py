"""Why? endpoints: explain a step, read the explanation, and what-if runs (SPEC 25)."""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from dexora.server.api.traces import notify
from dexora.server.core.auth import AuthContext, require_admin
from dexora.server.core.db import DatabasePool
from dexora.server.core.errors import error_response, soft_endpoint
from dexora.server.core.jsonsafe import loads
from dexora.server.core.redis import attribution_key
from dexora.server.engines.why import NotReplayable, compute_attribution, preview, what_if
from dexora.server.models.attribution import (
    AttributionRequest,
    AttributionResult,
    CounterfactualRequest,
)

log = logging.getLogger(__name__)
router = APIRouter()


MAX_JOBS_PER_TENANT = 5  # an explanation is often 15 or more paid model calls


def _job(tenant_id: str, span_id: object = "") -> str:
    return f"why:{tenant_id}:{span_id}"


async def _owns_span(db: DatabasePool, span_id: UUID, ctx: AuthContext) -> bool:
    return bool(
        await db.fetchval(
            "SELECT 1 FROM spans WHERE id=$1 AND tenant_id=$2", span_id, ctx.tenant_id
        )
    )


@router.get("/spans/{span_id}/attribution", response_model=None)
@soft_endpoint
async def get_attribution(
    span_id: UUID, request: Request, ctx: AuthContext = Depends(require_admin)
) -> dict | JSONResponse:
    db, redis = request.app.state.db, request.app.state.redis

    # Read this first: a job that ends in between has stored its result by then.
    computing = request.app.state.task_runner.running(_job(ctx.tenant_id, span_id)) > 0
    cache_key = attribution_key(ctx.tenant_id, span_id)
    cached = await redis.get(cache_key)
    if cached:
        log.debug("attribution cache hit: span=%s", span_id)
        return {"attribution": cached, "cached": True, "computing": computing}

    row = await db.fetchrow(
        """SELECT id,span_id,method,input_segments,scores,computed_at,confidence,details
           FROM attributions WHERE span_id=$1
             AND EXISTS (SELECT 1 FROM spans WHERE id=$1 AND tenant_id=$2)
           ORDER BY computed_at DESC LIMIT 1""",
        span_id,
        ctx.tenant_id,
    )
    if not row:
        return error_response(
            404, "ATTRIBUTION_NOT_FOUND", "attribution not found", {"computing": computing}
        )

    result = AttributionResult(
        id=row["id"],
        span_id=row["span_id"],
        method=row["method"],
        input_segments=loads(row["input_segments"]),
        scores=loads(row["scores"]),
        computed_at=row["computed_at"],
        confidence=row["confidence"],
        details=loads(row["details"]) or {},
    )

    try:
        await redis.set(cache_key, result.model_dump(mode="json"), 3600)
    except Exception:
        pass

    return {
        "attribution": result.model_dump(mode="json"),
        "cached": False,
        "computing": computing,
    }


@router.get("/spans/{span_id}/attribution/cost", response_model=None)
@soft_endpoint
async def attribution_cost(
    span_id: UUID, request: Request, ctx: AuthContext = Depends(require_admin)
) -> dict | JSONResponse:
    """How many model calls an explanation needs, about what they cost, and who pays."""
    db = request.app.state.db
    if not await _owns_span(db, span_id, ctx):
        return error_response(404, "SPAN_NOT_FOUND", "span not found")
    return await preview(db, span_id, blob=request.app.state.blob)


@router.post("/attribution/compute", status_code=202, response_model=None)
@soft_endpoint
async def trigger_attribution(
    payload: AttributionRequest, request: Request, ctx: AuthContext = Depends(require_admin)
) -> dict | JSONResponse:
    """Explain a step. The result, or the reason why there is none, is stored for the span."""
    db, redis = request.app.state.db, request.app.state.redis
    blob, span_id = request.app.state.blob, payload.span_id
    if not await _owns_span(db, span_id, ctx):
        return error_response(404, "SPAN_NOT_FOUND", "span not found")

    runner, job = request.app.state.task_runner, _job(ctx.tenant_id, span_id)
    if runner.running(job):  # a second click must not pay for the same answer again
        return {"span_id": str(span_id), "status": "computing"}
    if runner.running(_job(ctx.tenant_id)) >= MAX_JOBS_PER_TENANT:
        return error_response(
            429,
            "TOO_MANY_EXPLANATIONS",
            f"{MAX_JOBS_PER_TENANT} explanations are already running, wait for one to finish",
        )

    async def run() -> None:
        result = await compute_attribution(db, span_id, blob=blob)
        if result:
            await redis.delete(attribution_key(ctx.tenant_id, span_id))
            await notify(redis, "attribution:ready", {**result, "tenant_id": ctx.tenant_id})

    tid = runner.submit(job, run())
    return {"task_id": tid, "span_id": str(span_id), "status": "computing"}


@router.post("/attribution/counterfactual", response_model=None)
@soft_endpoint
async def counterfactual_replay(
    payload: CounterfactualRequest, request: Request, ctx: AuthContext = Depends(require_admin)
) -> dict | JSONResponse:
    """What if these parts had not been in the prompt? Stores nothing."""
    db = request.app.state.db
    if not await _owns_span(db, payload.span_id, ctx):
        return error_response(404, "SPAN_NOT_FOUND", "span not found")
    try:
        result = await what_if(
            db, payload.span_id, payload.remove_parts, blob=request.app.state.blob
        )
    except NotReplayable as exc:
        return error_response(400, "NOT_REPLAYABLE", str(exc))
    return result or error_response(404, "SPAN_NOT_FOUND", "span not found")
