"""Background trace processor: subscribes to trace:new, dispatches XAI + drift.

Heuristic per spec 07: auto-attribute failed traces, traces with >3 tool calls,
and random 10% sample. Always updates drift detector.
Failures → retry with exponential backoff → dead-letter queue after max retries.
DLQ auto-purge: tasks older than 7 days removed by background sweep.
"""

from __future__ import annotations

import asyncio
import logging
import random
import uuid
from datetime import UTC, datetime

import orjson

from dexora.server.core.config import settings
from dexora.server.core.db import DatabasePool
from dexora.server.core.redis import RedisClient

log = logging.getLogger(__name__)

DLQ_KEY = "dexora:dlq"
DLQ_PURGE_DAYS = 7
SAMPLE_RATE = 0.10
MAX_RETRIES = 3
BASE_DELAY = 1.0


async def _with_retry(coro_fn, max_retries: int = MAX_RETRIES, base_delay: float = BASE_DELAY):
    for attempt in range(max_retries + 1):
        try:
            return await coro_fn()
        except Exception as e:
            if attempt == max_retries:
                raise
            delay = base_delay * (2**attempt)
            log.warning("retry attempt %d/%d: %s (wait %.1fs)", attempt + 1, max_retries, e, delay)
            await asyncio.sleep(delay)


def _should_attribute(trace_row: dict) -> bool:
    if trace_row.get("status") == "failed":
        return True
    tool_count = trace_row.get("tool_call_count", 0)
    if tool_count > 3:
        return True
    return random.random() < SAMPLE_RATE


async def _process_trace(db: DatabasePool, redis: RedisClient, trace_id: str) -> None:
    row = await db.fetchrow(
        """SELECT t.id, t.agent_name, t.status,
                  (SELECT COUNT(*) FROM spans s
                   WHERE s.trace_id=t.id AND s.span_type='tool_call') AS tool_call_count
           FROM traces t WHERE t.id=$1""",
        uuid.UUID(trace_id),
    )
    if not row:
        log.warning("trace processor: trace %s not found", trace_id)
        return

    trace_data = {
        "status": row["status"],
        "tool_call_count": row["tool_call_count"],
    }

    if _should_attribute(trace_data):
        spans = await db.fetch(
            """SELECT id FROM spans
               WHERE trace_id=$1 AND input_data IS NOT NULL AND output_data IS NOT NULL""",
            row["id"],
        )
        from dexora.server.engines.xai import compute_attribution

        for span_row in spans:
            try:
                result = await _with_retry(
                    lambda sid=span_row["id"]: compute_attribution(
                        db=db,
                        span_id=sid,
                        method=settings.xai_default_method,
                    )
                )
                if result:
                    await redis.publish("attribution:ready", result)
            except Exception as exc:
                log.error("attribution failed for span %s: %s", span_row["id"], exc)
                await _push_dlq(
                    redis,
                    "attribution",
                    {"span_id": str(span_row["id"]), "trace_id": trace_id},
                    str(exc),
                )

    try:
        attr_rows = await db.fetch(
            """SELECT a.scores FROM attributions a
               JOIN spans s ON a.span_id=s.id
               WHERE s.trace_id=$1""",
            row["id"],
        )
        # The baseline is per attribution, so compare each one alone, never joined together.
        for ar in attr_rows:
            raw = ar["scores"]
            scores = orjson.loads(raw) if isinstance(raw, (str, bytes)) else (raw or [])
            if scores:
                from dexora.server.engines.drift import check_drift

                await check_drift(
                    db, row["agent_name"], scores, settings.drift_kl_threshold, redis=redis
                )
    except Exception as exc:
        log.error("drift check failed for trace %s: %s", trace_id, exc)


async def _push_dlq(
    redis: RedisClient, task_type: str, payload: dict, error: str, attempts: int = MAX_RETRIES
) -> None:
    entry = {
        "task_type": task_type,
        "payload": payload,
        "error": error,
        "attempts": attempts,
        "last_attempt_at": datetime.now(UTC).isoformat(),
    }
    await redis.push_dlq(DLQ_KEY, entry)
    log.warning("DLQ push: type=%s payload=%s", task_type, payload)


async def subscribe_and_process(db: DatabasePool, redis: RedisClient) -> None:
    while True:
        try:
            pubsub = redis.subscriber()
            if pubsub is None:
                log.warning("trace processor: redis unavailable, retry in 5s")
                await asyncio.sleep(5)
                continue
            await pubsub.subscribe("trace:new")
            log.info("trace processor: subscribed to trace:new")
            async for msg in pubsub.listen():
                if msg["type"] != "message":
                    continue
                try:
                    data = orjson.loads(msg["data"])
                    trace_id = data.get("trace_id")
                    if trace_id:
                        await _process_trace(db, redis, trace_id)
                except Exception as exc:
                    log.error("trace processor: message handling failed: %s", exc)
        except asyncio.CancelledError:
            log.info("trace processor: shutting down")
            break
        except Exception:
            log.warning("trace processor: reconnecting in 2s")
            await asyncio.sleep(2)


async def purge_dlq(redis: RedisClient) -> int:
    if not redis.available:
        return 0
    purged = 0
    cutoff = datetime.now(UTC).timestamp() - (DLQ_PURGE_DAYS * 86400)
    length = await redis.client.llen(DLQ_KEY)
    keep: list[str] = []
    for _ in range(length):
        raw = await redis.client.lpop(DLQ_KEY)
        if not isinstance(raw, (str, bytes)):
            break
        try:
            entry = orjson.loads(raw)
            ts = datetime.fromisoformat(entry.get("last_attempt_at", "")).timestamp()
            if ts >= cutoff:
                keep.append(raw if isinstance(raw, str) else raw.decode())
            else:
                purged += 1
        except Exception:
            purged += 1
    for item in keep:
        await redis.client.rpush(DLQ_KEY, item)
    if purged:
        log.info("DLQ purge: removed %d expired entries", purged)
    return purged


async def dlq_purge_loop(redis: RedisClient) -> None:
    while True:
        try:
            await asyncio.sleep(3600)
            await purge_dlq(redis)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            log.error("DLQ purge loop error: %s", exc)
            await asyncio.sleep(60)
