"""Attribution endpoints: query and trigger XAI computation."""

from __future__ import annotations

import logging
from uuid import UUID

import orjson
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from dexora.server.core.auth import require_admin
from dexora.server.core.errors import soft_endpoint
from dexora.server.models.attribution import (
    AttributionRequest,
    AttributionResult,
    CounterfactualRequest,
)

log = logging.getLogger(__name__)
router = APIRouter()


@router.get("/spans/{span_id}/attribution", response_model=None)
@soft_endpoint
async def get_attribution(
    span_id: UUID, request: Request, _scope: str = Depends(require_admin)
) -> dict | JSONResponse:
    db, redis = request.app.state.db, request.app.state.redis

    cache_key = f"attribution:{span_id}"
    cached = await redis.get(cache_key)
    if cached:
        log.debug("attribution cache hit: span=%s", span_id)
        return {"attribution": cached, "cached": True}

    row = await db.fetchrow(
        """SELECT id,span_id,method,input_segments,scores,computed_at,confidence
           FROM attributions WHERE span_id=$1 ORDER BY computed_at DESC LIMIT 1""",
        span_id,
    )
    if not row:
        return JSONResponse(
            status_code=404,
            content={
                "error": {
                    "code": "ATTRIBUTION_NOT_FOUND",
                    "message": "attribution not found",
                    "detail": {},
                }
            },
        )

    segments = (
        orjson.loads(row["input_segments"])
        if isinstance(row["input_segments"], (str, bytes))
        else row["input_segments"]
    )
    scores = (
        orjson.loads(row["scores"]) if isinstance(row["scores"], (str, bytes)) else row["scores"]
    )

    result = AttributionResult(
        id=row["id"],
        span_id=row["span_id"],
        method=row["method"],
        input_segments=segments,
        scores=scores,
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
    payload: AttributionRequest, request: Request, _scope: str = Depends(require_admin)
) -> dict | JSONResponse:
    db = request.app.state.db
    redis = request.app.state.redis
    task_runner = request.app.state.task_runner

    span = await db.fetchrow("SELECT id,input_data FROM spans WHERE id=$1", payload.span_id)
    if not span:
        return JSONResponse(
            status_code=404,
            content={
                "error": {"code": "SPAN_NOT_FOUND", "message": "span not found", "detail": {}}
            },
        )

    from dexora.server.engines.xai import compute_attribution

    async def _compute_and_publish() -> None:
        result = await compute_attribution(
            db=db,
            span_id=payload.span_id,
            method=payload.method,
            max_segments=payload.max_segments,
        )
        if result:
            await redis.delete(f"attribution:{payload.span_id}")
            try:
                await redis.publish("attribution:ready", result)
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
    payload: CounterfactualRequest, request: Request, _scope: str = Depends(require_admin)
) -> dict | JSONResponse:
    """Counterfactual replay: remove a segment, re-run LLM, return impact delta."""
    db = request.app.state.db
    from dexora.server.engines.xai import compute_counterfactual

    result = await compute_counterfactual(db, payload.span_id, payload.remove_segment_index)
    if result is None:
        return JSONResponse(
            status_code=404,
            content={
                "error": {"code": "SPAN_NOT_FOUND", "message": "span not found", "detail": {}}
            },
        )
    if "error" in result:
        return JSONResponse(
            status_code=400,
            content={
                "error": {
                    "code": "COUNTERFACTUAL_FAILED",
                    "message": result["error"],
                    "detail": {},
                }
            },
        )
    return result
