"""Hallucination check jobs. Postgres is the queue, so work survives restarts (SPEC 24)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from uuid import UUID

import httpx
import orjson

from dexora.server.accounts import delete_old_guests, judge_key
from dexora.server.core.auth import is_signup
from dexora.server.core.blob import BlobStore
from dexora.server.core.config import settings
from dexora.server.core.db import DatabasePool
from dexora.server.core.jsonsafe import clean_json, loads

log = logging.getLogger(__name__)

# Must stay below STALE_AFTER, or a slow check would be claimed twice.
CHECK_TIMEOUT_SECONDS = 600
STALE_AFTER = "15 minutes"
ALERT_MAX_ATTEMPTS = 5

Notify = Callable[[str, dict], Awaitable[None]]

# $2 is a hash of what the judge reads, or NULL when the request carried none of it. Sending the
# same content again changes nothing. New content starts over, also when a check is running: that
# worker loses its lock, so it cannot store a verdict on the old answer.
ENQUEUE_SQL = """
    INSERT INTO hallucination_checks (trace_id, tenant_id, input_hash)
    SELECT t.id, t.tenant_id, $2::text FROM traces t WHERE t.id = $1::uuid AND EXISTS (
        SELECT 1 FROM spans WHERE trace_id = $1::uuid AND span_type = 'retrieval')
    ON CONFLICT (trace_id) DO UPDATE SET
        status='pending', verdict=NULL, faithfulness=NULL, claims='[]', question=NULL,
        answer=NULL, error=NULL, judge_model=NULL, attempts=0, next_attempt_at=now(),
        locked_at=NULL, completed_at=NULL, alert_status=NULL, alert_next_at=NULL,
        input_hash=EXCLUDED.input_hash
    WHERE EXCLUDED.input_hash IS NOT NULL
      AND hallucination_checks.input_hash IS DISTINCT FROM EXCLUDED.input_hash"""

# For content that will not be checked now: better no verdict than one about an older answer.
DROP_STALE_SQL = """
    DELETE FROM hallucination_checks
    WHERE trace_id = $1::uuid AND $2::text IS NOT NULL AND input_hash IS DISTINCT FROM $2::text"""

CLAIM_SQL = f"""
    UPDATE hallucination_checks
    SET status = 'running', attempts = attempts + 1, locked_at = clock_timestamp()
    WHERE trace_id = (
        SELECT trace_id FROM hallucination_checks
        WHERE (status = 'pending' AND next_attempt_at <= now())
           OR (status = 'running' AND locked_at < now() - interval '{STALE_AFTER}')
        ORDER BY next_attempt_at
        LIMIT 1 FOR UPDATE SKIP LOCKED)
    RETURNING trace_id, tenant_id, attempts, locked_at"""


_wakeups: set[asyncio.Event] = set()


def wake_workers() -> None:
    """New work was stored: idle workers of this process look at the queue now."""
    for event in _wakeups:
        event.set()


class PayloadUnavailable(Exception):
    """An offloaded span payload could not be read."""


def judge_ready() -> bool:
    from dexora.server.engines.faithfulness import judge_available

    return judge_available()


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _documents(output: Any) -> list[dict]:
    raw = output.get("documents") if isinstance(output, dict) else None
    docs = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, str):
            item = {"content": item}
        if not isinstance(item, dict) or not _text(item.get("content")):
            continue
        meta = item.get("metadata")
        doc_id = item.get("id")
        docs.append(
            {
                "id": None if doc_id is None else str(doc_id),
                "content": item["content"],
                "metadata": meta if isinstance(meta, dict) else {},
            }
        )
    return docs


def extract_rag(metadata: dict, spans: list[dict]) -> tuple[str | None, str | None, list[dict]]:
    """Return (question, answer, documents). Spans must be in start order."""
    question, answer = _text(metadata.get("question")), _text(metadata.get("answer"))
    documents: list[dict] = []
    query = response = None
    for span in spans:
        if span["span_type"] == "retrieval":
            found = _documents(span["output_data"])
            if (span.get("metadata") or {}).get("truncated"):  # set by the SDK
                found = [{**d, "truncated": True} for d in found]
            documents.extend(found)
            if query is None and isinstance(span["input_data"], dict):
                query = _text(span["input_data"].get("query"))
        elif span["span_type"] == "llm_call" and isinstance(span["output_data"], dict):
            response = _text(span["output_data"].get("response")) or response
    return question or query, answer or response, documents


async def load_rag(
    db: DatabasePool, blob: BlobStore, trace_id: UUID
) -> tuple[str | None, str | None, list[dict]]:
    meta = await db.fetchval("SELECT metadata FROM traces WHERE id=$1", trace_id)
    rows = await db.fetch(
        """SELECT span_type, input_data, output_data, metadata, payload_url, payload_inline
           FROM spans WHERE trace_id=$1 AND span_type IN ('retrieval', 'llm_call')
           ORDER BY started_at, id""",
        trace_id,
    )
    spans = []
    for r in rows:
        inp, out = loads(r["input_data"]), loads(r["output_data"])
        if not r["payload_inline"] and r["payload_url"]:
            try:
                data = await blob.get_payload(r["payload_url"])
            except Exception as exc:
                raise PayloadUnavailable(f"stored payload unavailable: {exc}") from exc
            inp, out = data.get("input"), data.get("output")
        spans.append(
            {
                "span_type": r["span_type"],
                "input_data": inp,
                "output_data": out,
                "metadata": loads(r["metadata"]),
            }
        )
    return extract_rag(loads(meta) or {}, spans)


def retry_delay(attempt: int, retry_after: float | None = None) -> float:
    backoff = min(15.0 * 2 ** (attempt - 1), 900.0)
    return min(max(backoff, retry_after or 0.0), 86_400.0)


async def process_next(db: DatabasePool, blob: BlobStore, notify: Notify) -> bool:
    """Claim and run one check. Returns False when the queue is empty."""
    job = await db.fetchrow(CLAIM_SQL)
    if job is None:
        return False
    trace_id, attempt, lock = job["trace_id"], job["attempts"], job["locked_at"]
    try:
        if attempt > settings.check_max_attempts:
            await _finish(db, trace_id, lock, "error", error="check did not finish after retries")
        else:
            await _run_check(db, blob, notify, trace_id, job["tenant_id"], attempt, lock)
    except asyncio.CancelledError:
        # Shutdown: hand the job back so the next start picks it up at once.
        await asyncio.shield(
            db.execute(
                """UPDATE hallucination_checks
                   SET status='pending', attempts=attempts-1, locked_at=NULL
                   WHERE trace_id=$1 AND status='running' AND locked_at=$2""",
                trace_id,
                lock,
            )
        )
        raise
    return True


async def _run_check(
    db: DatabasePool,
    blob: BlobStore,
    notify: Notify,
    trace_id: UUID,
    tenant_id: str,
    attempt: int,
    lock: datetime,
) -> None:
    from dexora.server.engines.faithfulness import JudgeError, check_faithfulness, own_key

    question = answer = None
    try:
        question, answer, documents = await load_rag(db, blob, trace_id)
        if not documents or not answer:
            reason = "no retrieved documents in trace" if not documents else "no answer in trace"
            await _finish(
                db, trace_id, lock, "skipped", error=reason, question=question, answer=answer
            )
            return
        key = await judge_key(db, tenant_id)
        if key is None:
            await _finish(db, trace_id, lock, "skipped", error="this workspace has no judge key",
                          question=question, answer=answer)  # fmt: skip
            return
        token = own_key.set(key)
        try:
            async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
                result = await check_faithfulness(question or "", answer, documents)
        finally:
            own_key.reset(token)
    except Exception as exc:
        known = isinstance(exc, (JudgeError, PayloadUnavailable, TimeoutError))
        retryable = getattr(exc, "retryable", True)
        # Unknown errors are logged in full but not shown: they can hold internals.
        message = (
            (str(exc) or type(exc).__name__) if known else f"internal error ({type(exc).__name__})"
        )
        if known:
            log.warning("check failed trace=%s attempt=%d: %s", trace_id, attempt, message)
        else:
            log.exception("check crashed trace=%s attempt=%d", trace_id, attempt)
        if retryable and attempt < settings.check_max_attempts:
            await db.execute(
                """UPDATE hallucination_checks
                   SET status='pending', locked_at=NULL, error=$3,
                       next_attempt_at=now() + $4 * interval '1 second'
                   WHERE trace_id=$1 AND status='running' AND locked_at=$2""",
                trace_id,
                lock,
                message[:1000],
                retry_delay(attempt, getattr(exc, "retry_after", None)),
            )
        else:
            await _finish(
                db, trace_id, lock, "error", error=message, question=question, answer=answer
            )
        return

    data = result.to_dict()
    # The webhook is the operator's. Text of someone else's workspace must not go there.
    wants_alert = bool(settings.alert_webhook_url) and not is_signup(tenant_id)
    alert = data["verdict"] == "unsupported" and wants_alert
    saved = await _finish(
        db, trace_id, lock, "completed", question=question, answer=answer, result=data, alert=alert
    )
    if saved:
        if alert:
            wake_workers()
        log.info("check completed trace=%s verdict=%s", trace_id, data["verdict"])
        await notify(
            "check:ready",
            {
                "trace_id": str(trace_id),
                "tenant_id": tenant_id,
                "verdict": data["verdict"],
                "faithfulness": data["faithfulness"],
            },
        )


async def _finish(
    db: DatabasePool,
    trace_id: UUID,
    lock: datetime,
    status: str,
    *,
    error: str | None = None,
    question: str | None = None,
    answer: str | None = None,
    result: dict | None = None,
    alert: bool = False,
) -> bool:
    """Store the outcome, unless another worker took the job over in the meantime."""
    result = result or {}
    row = await db.fetchrow(
        """UPDATE hallucination_checks
           SET status=$3, error=$4, question=$5, answer=$6, verdict=$7, faithfulness=$8,
               claims=$9, judge_model=$10, locked_at=NULL, completed_at=now(),
               alert_status = CASE WHEN $11 THEN 'pending' END,
               alert_next_at = CASE WHEN $11 THEN now() END, alert_attempts=0
           WHERE trace_id=$1 AND status='running' AND locked_at=$2
           RETURNING trace_id""",
        trace_id,
        lock,
        status,
        error[:1000] if error else None,
        question,
        answer,
        result.get("verdict"),
        result.get("faithfulness"),
        orjson.dumps(clean_json(result.get("claims", []))).decode(),
        result.get("judge_model"),
        alert,
    )
    return row is not None


def alert_request(row: Any) -> tuple[bytes, dict[str, str]]:
    """Build the webhook body and headers. Slack accepts only its own fields."""
    claims = [c["text"] for c in loads(row["claims"]) if c.get("verdict") == "unsupported"]
    text = (
        f"Dexora: {len(claims)} unsupported claim(s) in an answer from {row['agent_name']} "
        f"(trace {row['trace_id']})"
    )
    payload: dict[str, Any] = {"text": text}
    if httpx.URL(settings.alert_webhook_url).host != "hooks.slack.com":
        payload |= {
            "event": "check.unsupported",
            "trace_id": str(row["trace_id"]),
            "tenant_id": row["tenant_id"],
            "agent_name": row["agent_name"],
            "faithfulness": row["faithfulness"],
            "unsupported_claims": claims,
        }
    body = orjson.dumps(payload)
    headers = {"content-type": "application/json"}
    if settings.alert_webhook_secret:
        ts = str(int(time.time()))
        digest = hmac.new(
            settings.alert_webhook_secret.encode(), f"{ts}.".encode() + body, hashlib.sha256
        ).hexdigest()
        headers |= {"x-dexora-timestamp": ts, "x-dexora-signature": f"sha256={digest}"}
    return body, headers


async def send_next_alert(db: DatabasePool, client: httpx.AsyncClient) -> bool:
    """Deliver one webhook, at least once. Returns False when nothing is due."""
    row = await db.fetchrow(
        """UPDATE hallucination_checks c
           SET alert_attempts = alert_attempts + 1,
               alert_next_at = now() + (30 * power(4, alert_attempts)) * interval '1 second'
           FROM traces t
           WHERE t.id = c.trace_id AND c.trace_id = (
               SELECT trace_id FROM hallucination_checks
               WHERE alert_status = 'pending' AND alert_next_at <= now()
               ORDER BY alert_next_at LIMIT 1 FOR UPDATE SKIP LOCKED)
           RETURNING c.trace_id, c.claims, c.faithfulness, c.alert_attempts,
                     t.agent_name, t.tenant_id"""
    )
    if row is None:
        return False
    try:
        body, headers = alert_request(row)
        resp = await client.post(settings.alert_webhook_url, content=body, headers=headers)
        resp.raise_for_status()
        status = "sent"
    except Exception as exc:
        # The URL can itself be a secret, so only log the error type and status.
        code = getattr(getattr(exc, "response", None), "status_code", None)
        log.warning(
            "webhook failed trace=%s error=%s http=%s", row["trace_id"], type(exc).__name__, code
        )
        if row["alert_attempts"] < ALERT_MAX_ATTEMPTS:
            return True
        status = "failed"
    await db.execute(
        "UPDATE hallucination_checks SET alert_status=$2 WHERE trace_id=$1",
        row["trace_id"],
        status,
    )
    return True


async def delete_trace(
    db: DatabasePool, blob: BlobStore, trace_id: UUID, tenant_id: str | None = None
) -> bool:
    """Delete a trace and its offloaded payloads. Blobs go first so none is orphaned.

    With a tenant, only a trace of that tenant is deleted. Retention passes none.
    """
    if tenant_id is not None and not await db.fetchval(
        "SELECT 1 FROM traces WHERE id=$1 AND tenant_id=$2", trace_id, tenant_id
    ):
        return False
    rows = await db.fetch(
        "SELECT payload_url FROM spans WHERE trace_id=$1 AND payload_url IS NOT NULL", trace_id
    )
    if rows and not blob.available:
        raise PayloadUnavailable("trace has stored payloads but R2 is not configured")
    for r in rows:
        await blob.delete_payload(r["payload_url"])
    return await db.execute("DELETE FROM traces WHERE id=$1", trace_id) != "DELETE 0"


async def apply_retention(db: DatabasePool, blob: BlobStore, days: int) -> int:
    deleted = 0
    while True:
        rows = await db.fetch(
            """SELECT id FROM traces WHERE created_at < now() - $1 * interval '1 day'
               ORDER BY created_at LIMIT 200""",
            days,
        )
        for r in rows:
            deleted += await delete_trace(db, blob, r["id"])
        if len(rows) < 200:
            return deleted


async def _poll(name: str, step: Callable[[], Awaitable[bool]]) -> None:
    """Repeat `step`. The pause doubles while there is nothing to do and ends on wake_workers()."""
    wake = asyncio.Event()
    _wakeups.add(wake)
    pause = settings.check_poll_seconds
    try:
        while True:
            wake.clear()  # before the step, so work that arrives during it is not missed
            try:
                busy = await step()
            except Exception as exc:
                log.warning("%s: %s: %s", name, type(exc).__name__, exc)
                await asyncio.sleep(5)
                continue
            if busy:
                pause = settings.check_poll_seconds
                continue
            try:
                await asyncio.wait_for(wake.wait(), pause)
                pause = settings.check_poll_seconds
            except TimeoutError:
                pause = min(pause * 2, max(pause, settings.check_idle_poll_seconds))
    finally:
        _wakeups.discard(wake)


async def run_workers(db: DatabasePool, blob: BlobStore, notify: Notify) -> None:
    """Run every background loop until cancelled."""

    async def retention() -> bool:
        if removed := await apply_retention(db, blob, settings.retention_days):
            log.info("retention: deleted %d traces", removed)
        await delete_old_guests(db, blob)
        await asyncio.sleep(3600)
        return True

    async with httpx.AsyncClient(timeout=10.0) as client, asyncio.TaskGroup() as group:
        if judge_ready():
            for _ in range(max(1, settings.check_concurrency)):
                group.create_task(_poll("check worker", lambda: process_next(db, blob, notify)))
        if settings.alert_webhook_url:
            group.create_task(_poll("alert worker", lambda: send_next_alert(db, client)))
        if settings.retention_days > 0:
            group.create_task(_poll("retention", retention))
