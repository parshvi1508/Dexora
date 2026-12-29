"""Attribution endpoints: query and trigger XAI computation."""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from dexora.server.core.auth import AuthContext, require_admin
from dexora.server.core.db import DatabasePool
from dexora.server.core.errors import error_response, soft_endpoint
from dexora.server.core.jsonsafe import loads
from dexora.server.core.redis import attribution_key
from dexora.server.models.attribution import (
    AttributionRequest,
    AttributionResult,
    CounterfactualRequest,
)

log = logging.getLogger(__name__)
router = APIRouter()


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

    cache_key = attribution_key(ctx.tenant_id, span_id)
    cached = await redis.get(cache_key)
    if cached:
        log.debug("attribution cache hit: span=%s", span_id)
        return {"attribution": cached, "cached": True}

    row = await db.fetchrow(
        """SELECT id,span_id,method,input_segments,scores,computed_at,confidence
           FROM attributions WHERE span_id=$1
             AND EXISTS (SELECT 1 FROM spans WHERE id=$1 AND tenant_id=$2)
           ORDER BY computed_at DESC LIMIT 1""",
        span_id,
        ctx.tenant_id,
    )
    if not row:
        return error_response(404, "ATTRIBUTION_NOT_FOUND", "attribution not found")

    result = AttributionResult(
        id=row["id"],
        span_id=row["span_id"],
        method=row["method"],
        input_segments=loads(row["input_segments"]),
        scores=loads(row["scores"]),
        computed_at=row["computed_at"],
        confidence=row["confidence"],
    )

    try:
        await redis.set(cache_key, result.model_dump(mode="json"), 3600)
    except Exception:
        pass

    return {"attribution": result.model_dump(mode="json"), "cached": False}


@router.post("/attribution/compute", status_code=202, response_model=None)
@soft_endpoint
async def trigger_attribution(
    payload: AttributionRequest, request: Request, ctx: AuthContext = Depends(require_admin)
) -> dict | JSONResponse:
    db = request.app.state.db
    redis = request.app.state.redis
    task_runner = request.app.state.task_runner

    if not await _owns_span(db, payload.span_id, ctx):
        return error_response(404, "SPAN_NOT_FOUND", "span not found")

    from dexora.server.engines.xai import compute_attribution

    async def _compute_and_publish() -> None:
        result = await compute_attribution(
            db=db,
            span_id=payload.span_id,
            method=payload.method,
            max_segments=payload.max_segments,
            blob=request.app.state.blob,
        )
        if result:
            await redis.delete(attribution_key(ctx.tenant_id, payload.span_id))
            try:
                await redis.publish("attribution:ready", {**result, "tenant_id": ctx.tenant_id})
            except Exception:
                pass

    tid = task_runner.submit(f"attribution:{payload.span_id}", _compute_and_publish())
    log.info(
        "attribution compute queued: task=%s span=%s method=%s",
        tid,
        payload.span_id,
        payload.method,
    )
    return {"task_id": tid, "span_id": str(payload.span_id), "status": "computing"}


@router.post("/attribution/counterfactual", response_model=None)
@soft_endpoint
async def counterfactual_replay(
    payload: CounterfactualRequest, request: Request, ctx: AuthContext = Depends(require_admin)
) -> dict | JSONResponse:
    """Counterfactual replay: remove a segment, re-run LLM, return impact delta."""
    db = request.app.state.db
    if not await _owns_span(db, payload.span_id, ctx):
        return error_response(404, "SPAN_NOT_FOUND", "span not found")
    from dexora.server.engines.xai import compute_counterfactual

    result = await compute_counterfactual(
        db, payload.span_id, payload.remove_segment_index, blob=request.app.state.blob
    )
    if result is None:
        return error_response(404, "SPAN_NOT_FOUND", "span not found")
    if "error" in result:
        return error_response(400, "COUNTERFACTUAL_FAILED", result["error"])
    return result
