"""Internal self-observability: ingestion rate, DLQ depth, DB pool stats,
redis connectivity, and request latency — distinct from the customer-facing
trace/span data exposed under /traces, /attribution, /drift.

GET /api/v1/health already reports a yes/no up-or-down; GET /api/v1/metrics
already reports request-latency percentiles. This endpoint aggregates both
plus the pipeline/ingestion internals an operator (not a Dexora customer)
needs when something's wrong, in one place. Operator only, because it covers every tenant.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from dexora.server.core.auth import AuthContext, require_operator
from dexora.server.core.errors import soft_endpoint
from dexora.server.core.selfmetrics import ingestion_snapshot, latency_summary
from dexora.server.pipeline import DLQ_KEY

router = APIRouter()


async def _dlq_depth(redis) -> int | None:
    if not redis.available:
        return None
    try:
        return await redis.client.llen(DLQ_KEY)
    except Exception:
        return None


@router.get("/observability")
@soft_endpoint
async def observability(request: Request, _ctx: AuthContext = Depends(require_operator)) -> dict:
    db = request.app.state.db
    redis = request.app.state.redis

    return {
        "ingestion": ingestion_snapshot(),
        "dlq_depth": await _dlq_depth(redis),
        "db_connected": db.available,
        "db_pool": db.pool_stats(),
        "redis_connected": redis.available,
        "active_background_tasks": request.app.state.task_runner.active_count,
        "request_latency": latency_summary(),
    }
