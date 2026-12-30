"""Background trace processor: explains steps of ingested traces.

Heuristic per spec 07: auto-attribute failed traces, traces with >3 tool calls,
and random 10% sample.
Failures → retry with exponential backoff → dead-letter queue after max retries.
DLQ auto-purge: tasks older than 7 days removed by background sweep.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
import uuid
from datetime import UTC, datetime

import orjson

from dexora.server.core.blob import BlobStore
from dexora.server.core.config import settings
from dexora.server.core.db import DatabasePool
from dexora.server.core.redis import RedisClient, attribution_key
from dexora.server.core.tasks import TaskRunner, retry

log = logging.getLogger(__name__)

DLQ_KEY = "dexora:dlq"
DLQ_PURGE_DAYS = 7
SAMPLE_RATE = 0.10
MAX_RETRIES = 3
BASE_DELAY = 1.0

TRACE_STREAM = "dexora:stream:trace:new"
TRACE_GROUP = "dexora:trace-processors"
STREAM_BLOCK_MS = 25_000  # an entry ends the wait; a hosted Redis counts every empty read
# An entry read this long ago and still not acknowledged belongs to a worker that died.
CLAIM_IDLE_MS = 15 * 60 * 1000
CLAIM_EVERY_SECONDS = 60
MAX_LOCAL_JOBS = 1000


async def _with_retry(coro_fn, max_retries: int = MAX_RETRIES, base_delay: float = BASE_DELAY):
    return await retry(max_retries, base_delay)(coro_fn)()


def _should_attribute(trace_row: dict) -> bool:
    if trace_row.get("status") == "failed":
        return True
    tool_count = trace_row.get("tool_call_count", 0)
    if tool_count > 3:
        return True
    return random.random() < SAMPLE_RATE


async def _process_trace(
    db: DatabasePool, redis: RedisClient, trace_id: str, blob: BlobStore | None = None
) -> None:
    row = await db.fetchrow(
        """SELECT t.id, t.tenant_id, t.agent_name, t.status,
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
        from dexora.server.engines.why import compute_attribution

        # One step per run: an explanation repeats the call fifteen times or more.
        span_id = await db.fetchval(
            """SELECT id FROM spans WHERE trace_id=$1 AND span_type='llm_call'
               ORDER BY started_at DESC, id DESC LIMIT 1""",
            row["id"],
        )
        if span_id is None:
            return
        try:
            result = await _with_retry(lambda: compute_attribution(db, span_id, blob=blob))
            if result:
                await redis.delete(attribution_key(row["tenant_id"], span_id))
                await redis.publish("attribution:ready", {**result, "tenant_id": row["tenant_id"]})
        except Exception as exc:
            log.error("attribution failed for span %s: %s", span_id, exc)
            await _push_dlq(
                redis, "attribution", {"span_id": str(span_id), "trace_id": trace_id}, str(exc)
            )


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


async def dispatch_trace(
    db: DatabasePool, redis: RedisClient, blob: BlobStore, runner: TaskRunner, event: dict
) -> None:
    """Queue a stored trace for processing. Never fails the ingest request.

    With Redis the job goes to a stream and survives a restart. Without it, it runs here.
    """
    if event["status"] == "running":
        return  # processed when the finished trace arrives
    if redis.available:
        try:
            await redis.xadd(TRACE_STREAM, {"trace_id": event["trace_id"]})
            return
        except Exception as exc:
            log.warning("stream unavailable, processing locally: %s", exc)

    if runner.active_count >= MAX_LOCAL_JOBS:
        log.warning("trace %s not processed: %d jobs waiting", event["trace_id"], MAX_LOCAL_JOBS)
        return

    async def run() -> None:
        async with runner.slots:
            await _process_trace(db, redis, event["trace_id"], blob)

    runner.submit(f"process:{event['trace_id']}", run())


async def _handle_entry(
    db: DatabasePool,
    redis: RedisClient,
    blob: BlobStore | None,
    stream: str,
    group: str,
    entry_id: str,
    fields: dict,
) -> None:
    try:
        await _process_trace(db, redis, orjson.loads(fields["data"])["trace_id"], blob)
    except Exception as exc:
        log.error("trace processor: entry %s failed: %s", entry_id, exc)
        await _push_dlq(redis, "trace_dispatch", fields, str(exc))
    # Not reached on shutdown: the entry stays pending and another worker takes it over.
    await redis.xack(stream, group, entry_id)


async def subscribe_and_process(
    db: DatabasePool,
    redis: RedisClient,
    blob: BlobStore | None = None,
    *,
    stream: str = TRACE_STREAM,
    group: str = TRACE_GROUP,
    consumer: str | None = None,
    max_concurrent: int | None = None,
    claim_idle_ms: int = CLAIM_IDLE_MS,
) -> None:
    """Process traces from the stream until cancelled. Several replicas share the work."""
    consumer = consumer or f"worker-{uuid.uuid4().hex[:8]}"
    limit = max_concurrent or settings.pipeline_max_concurrent
    running: dict[asyncio.Task, str] = {}  # task -> stream entry id
    ready = False
    next_claim = 0.0
    try:
        while True:
            try:
                if not ready:
                    await redis.ensure_group(stream, group)
                    ready = True
                    log.info("trace processor: %s reads %s", consumer, stream)
                free = limit - len(running)
                if free <= 0:  # read no more than can be processed
                    await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
                    continue
                entries: list[tuple[str, dict]] = []
                if time.monotonic() >= next_claim:
                    claimed = await redis.xautoclaim(stream, group, consumer, claim_idle_ms, free)
                    # A slow job of this worker looks abandoned too. Do not start it twice.
                    entries = [e for e in claimed if e[0] not in running.values()]
                    if not entries:
                        next_claim = time.monotonic() + CLAIM_EVERY_SECONDS
                if not entries:
                    entries = await redis.xreadgroup(
                        stream, group, consumer, free, STREAM_BLOCK_MS
                    )
            except Exception as exc:
                log.warning("trace processor: %s, retry in 2s", exc)
                ready = False
                await asyncio.sleep(2)
                continue
            for entry_id, fields in entries:
                task = asyncio.create_task(
                    _handle_entry(db, redis, blob, stream, group, entry_id, fields)
                )
                running[task] = entry_id
                task.add_done_callback(lambda done: running.pop(done, None))
    finally:
        jobs = list(running)
        for task in jobs:
            task.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)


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
