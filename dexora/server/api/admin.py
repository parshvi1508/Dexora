"""Admin endpoints: DLQ management. The queue holds every tenant's jobs."""

from __future__ import annotations

import logging
from uuid import UUID

import orjson
from fastapi import APIRouter, Depends, Query, Request

from dexora.server import why_jobs
from dexora.server.checks import wake_workers
from dexora.server.core.auth import AuthContext, require_operator
from dexora.server.core.errors import soft_endpoint
from dexora.server.pipeline import DLQ_KEY, _process_trace, purge_dlq

log = logging.getLogger(__name__)
router = APIRouter()


@router.get("/admin/dlq")
@soft_endpoint
async def list_dlq(
    request: Request,
    limit: int = Query(50, ge=1, le=500),
    _ctx: AuthContext = Depends(require_operator),
) -> dict:
    redis = request.app.state.redis
    if not redis.available:
        return {"tasks": [], "total": 0}

    length = await redis.client.llen(DLQ_KEY)
    raw_items = await redis.client.lrange(DLQ_KEY, 0, limit - 1)
    tasks = []
    for raw in raw_items:
        try:
            tasks.append(orjson.loads(raw))
        except Exception:
            tasks.append({"raw": str(raw), "error": "parse_failed"})

    return {"tasks": tasks, "total": length}


@router.post("/admin/dlq/retry")
@soft_endpoint
async def retry_dlq(
    request: Request,
    limit: int = Query(50, ge=1, le=500),
    _ctx: AuthContext = Depends(require_operator),
) -> dict:
    db, redis = request.app.state.db, request.app.state.redis
    if not redis.available:
        return {"retried": 0, "failed": 0, "total_remaining": 0}

    retried = 0
    failed = 0
    requeue: list[dict] = []
    for _ in range(limit):
        entry = await redis.pop_dlq(DLQ_KEY)
        if not entry:
            break

        task_type = entry.get("task_type", "")
        payload = entry.get("payload", {})

        try:
            if task_type == "trace_dispatch":
                await _process_trace(db, orjson.loads(payload["data"])["trace_id"])
                retried += 1
            elif task_type == "attribution":  # queued by an older version
                span_id = UUID(payload["span_id"])
                tenant_id = await db.fetchval("SELECT tenant_id FROM spans WHERE id=$1", span_id)
                if tenant_id and await why_jobs.request(db, tenant_id, span_id) == "full":
                    raise RuntimeError("enough explanations are waiting")
                wake_workers()
                retried += 1
            else:
                log.warning("DLQ retry: unknown task_type=%s", task_type)
                failed += 1
                requeue.append(entry)
        except Exception as exc:
            log.error("DLQ retry failed: type=%s error=%s", task_type, exc)
            failed += 1
            requeue.append(entry)

    for entry in requeue:
        await redis.push_dlq(DLQ_KEY, entry)

    remaining = await redis.client.llen(DLQ_KEY) if redis.available else 0
    log.info("DLQ retry: retried=%d failed=%d remaining=%d", retried, failed, remaining)
    return {"retried": retried, "failed": failed, "total_remaining": remaining}


@router.post("/admin/dlq/purge")
@soft_endpoint
async def purge_dlq_endpoint(
    request: Request,
    _ctx: AuthContext = Depends(require_operator),
) -> dict:
    redis = request.app.state.redis
    purged = await purge_dlq(redis)
    remaining = await redis.client.llen(DLQ_KEY) if redis.available else 0
    return {"purged": purged, "remaining": remaining}
