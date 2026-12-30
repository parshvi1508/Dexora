"""Why? endpoints: explain a step, read the explanation, and what-if runs (SPEC 25)."""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from dexora.server import why_jobs
from dexora.server.api.traces import notify
from dexora.server.core.auth import AuthContext, require_admin
from dexora.server.core.db import DatabasePool
from dexora.server.core.errors import error_response, soft_endpoint
from dexora.server.core.jsonsafe import loads
from dexora.server.core.redis import RedisClient, attribution_key
from dexora.server.engines.why import NotReplayable, preview, what_if
from dexora.server.models.attribution import (
    AttributionRequest,
    AttributionResult,
    CounterfactualRequest,
)

log = logging.getLogger(__name__)
router = APIRouter()


def announce(redis: RedisClient) -> why_jobs.Done:
    """What happens when an explanation is stored: open pages show it."""

    async def done(tenant_id: str, result: dict) -> None:
        await redis.delete(attribution_key(tenant_id, result["span_id"]))
        await notify(redis, "attribution:ready", {**result, "tenant_id": tenant_id})

    return done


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
    computing = await why_jobs.is_running(db, ctx.tenant_id, span_id)
    cache_key = attribution_key(ctx.tenant_id, span_id)
    cached = await redis.get(cache_key)
    if cached:
        log.debug("attribution cache hit: span=%s", span_id)
        return {"attribution": cached, "cached": True, "computing": computing}

    # The newest explanation, and the newest failed attempt. A failure must not hide the former.
    rows = await db.fetch(
        """SELECT DISTINCT ON (failed) id, span_id, method, input_segments, scores, computed_at,
                  confidence, details, COALESCE(details->>'status', '') = 'error' AS failed
           FROM attributions WHERE span_id=$1
             AND EXISTS (SELECT 1 FROM spans WHERE id=$1 AND tenant_id=$2)
           ORDER BY failed, computed_at DESC""",
        span_id,
        ctx.tenant_id,
    )
    if not rows:
        return error_response(
            404, "ATTRIBUTION_NOT_FOUND", "attribution not found", {"computing": computing}
        )

    row, details = rows[0], loads(rows[0]["details"]) or {}
    if len(rows) > 1 and rows[1]["computed_at"] > row["computed_at"]:
        failed = loads(rows[1]["details"])
        details["last_error"] = {"id": str(rows[1]["id"]), "error": failed.get("error")}
    result = AttributionResult(
        id=row["id"],
        span_id=row["span_id"],
        method=row["method"],
        input_segments=loads(row["input_segments"]),
        scores=loads(row["scores"]),
        computed_at=row["computed_at"],
        confidence=row["confidence"],
        details=details,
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
    db, blob, span_id = request.app.state.db, request.app.state.blob, payload.span_id
    if not await _owns_span(db, span_id, ctx):
        return error_response(404, "SPAN_NOT_FOUND", "span not found")

    asked = await why_jobs.request(db, ctx.tenant_id, span_id)
    if asked == "running":  # a second click must not pay for the same answer again
        return {"span_id": str(span_id), "status": "computing"}
    if asked == "full":
        return error_response(
            429,
            "TOO_MANY_EXPLANATIONS",
            f"{why_jobs.MAX_JOBS_PER_TENANT} explanations are already running, "
            "wait for one to finish",
        )
    run = why_jobs.run_next(db, blob, announce(request.app.state.redis), span_id)
    tid = request.app.state.task_runner.submit(f"why:{span_id}", run)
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
