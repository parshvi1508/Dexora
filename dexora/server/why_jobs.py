"""Explanations that were asked for. Postgres holds them, so a restart loses none (SPEC 26)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from uuid import UUID, uuid4

from dexora.server.checks import poll, wake_workers
from dexora.server.core.blob import BlobStore
from dexora.server.core.db import DatabasePool
from dexora.server.engines import why

log = logging.getLogger(__name__)

MAX_JOBS_PER_TENANT = 5  # an explanation is often 15 or more paid model calls
MAX_ATTEMPTS = 3
HEARTBEAT_SECONDS = 10.0
DEAD_AFTER_SECONDS = 45.0  # without a heartbeat
JOB_TIMEOUT_SECONDS = 900

# Called with the tenant and the stored result.
Done = Callable[[str, dict], Awaitable[None]]


async def request(db: DatabasePool, tenant_id: str, span_id: UUID) -> str:
    """Ask for an explanation. "new", "running" when one is already on its way, or "full"."""
    async with db.pool.acquire() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", f"why:{tenant_id}")
        spans = await conn.fetch("SELECT span_id FROM why_jobs WHERE tenant_id=$1", tenant_id)
        if any(r["span_id"] == span_id for r in spans):
            return "running"
        if len(spans) >= MAX_JOBS_PER_TENANT:
            return "full"
        await conn.execute(
            "INSERT INTO why_jobs (span_id, tenant_id) VALUES ($1, $2)", span_id, tenant_id
        )
    return "new"


async def is_running(db: DatabasePool, tenant_id: str, span_id: UUID) -> bool:
    return bool(
        await db.fetchval(
            "SELECT 1 FROM why_jobs WHERE span_id=$1 AND tenant_id=$2", span_id, tenant_id
        )
    )


async def run_next(
    db: DatabasePool, blob: BlobStore | None, done: Done, span_id: UUID | None = None
) -> bool:
    """Do one job: this one, or any that is due. False when there is none."""
    worker = uuid4()
    job = await db.fetchrow(
        """UPDATE why_jobs SET attempts=attempts+1, locked_by=$1, locked_at=clock_timestamp()
           WHERE span_id = (
               SELECT span_id FROM why_jobs
               WHERE ($2::uuid IS NULL OR span_id=$2) AND next_attempt_at <= now()
                 AND (locked_by IS NULL OR locked_at < now() - $3 * interval '1 second')
               ORDER BY next_attempt_at LIMIT 1 FOR UPDATE SKIP LOCKED)
           RETURNING span_id, tenant_id, attempts""",
        worker,
        span_id,
        DEAD_AFTER_SECONDS,
    )
    if job is None:
        return False
    span_id = job["span_id"]
    beat = asyncio.create_task(_heartbeat(db, worker))
    try:
        if job["attempts"] > MAX_ATTEMPTS:
            reason = "The server stopped each time it worked on this explanation. Try again."
            result: dict | None = await why.store(db, span_id, why.failure(reason))
        else:
            result = await _explain(db, blob, span_id)
        if result:
            await done(job["tenant_id"], result)
        await db.execute("DELETE FROM why_jobs WHERE locked_by=$1", worker)
    except asyncio.CancelledError:  # shutdown: the next start takes over at once
        await asyncio.shield(_release(db, worker, 0))
        raise
    except Exception as exc:
        log.exception("explanation crashed span=%s attempt=%d", span_id, job["attempts"])
        if job["attempts"] < MAX_ATTEMPTS:
            await _release(db, worker, 2.0 ** job["attempts"])
            wake_workers()
        else:
            reason = f"The explanation failed: internal error ({type(exc).__name__})."
            await why.store(db, span_id, why.failure(reason))
            await db.execute("DELETE FROM why_jobs WHERE locked_by=$1", worker)
    finally:
        beat.cancel()
    return True


async def _explain(db: DatabasePool, blob: BlobStore | None, span_id: UUID) -> dict | None:
    try:
        async with asyncio.timeout(JOB_TIMEOUT_SECONDS) as limit:
            return await why.compute_attribution(db, span_id, blob=blob)
    except TimeoutError:
        if not limit.expired():
            raise  # a timeout of the database, which another try can solve
        minutes = JOB_TIMEOUT_SECONDS // 60
        reason = f"The model needed more than {minutes} minutes. Try again later."
        return await why.store(db, span_id, why.failure(reason))


async def _heartbeat(db: DatabasePool, worker: UUID) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            await db.execute("UPDATE why_jobs SET locked_at=now() WHERE locked_by=$1", worker)
        except Exception as exc:
            log.warning("why job heartbeat failed: %s", type(exc).__name__)


async def _release(db: DatabasePool, worker: UUID, wait: float) -> None:
    await db.execute(
        """UPDATE why_jobs SET locked_by=NULL, locked_at=NULL,
             next_attempt_at=now() + $2 * interval '1 second' WHERE locked_by=$1""",
        worker,
        wait,
    )


async def run_worker(db: DatabasePool, blob: BlobStore, done: Done) -> None:
    """Finish what an earlier process left, and retry what failed, until cancelled."""
    await poll("why worker", lambda: run_next(db, blob, done))
