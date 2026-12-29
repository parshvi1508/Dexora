"""Hallucination check endpoints (SPEC 24)."""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from dexora.server.checks import (
    CHECK_TIMEOUT_SECONDS,
    PayloadUnavailable,
    judge_ready,
    load_rag,
    loads,
    wake_workers,
)
from dexora.server.core.auth import require_admin, require_ingest
from dexora.server.core.errors import error_response, soft_endpoint

log = logging.getLogger(__name__)
router = APIRouter()

COLUMNS = """c.trace_id, t.agent_name, c.status, c.verdict, c.faithfulness, c.claims, c.question,
    c.answer, c.error, c.judge_model, c.attempts, c.created_at, c.completed_at"""
VERDICTS = ("supported", "unsupported", "unverified", "no_claims")
JUDGE_DISABLED = "the judge is off; set JUDGE_ENABLED=true and configure JUDGE_API_URL"


def encode_cursor(ts: datetime, row_id: UUID) -> str:
    return base64.urlsafe_b64encode(f"{ts.isoformat()}|{row_id}".encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, UUID] | None:
    try:
        ts, row_id = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        parsed = datetime.fromisoformat(ts)
        return (parsed, UUID(row_id)) if parsed.tzinfo else None
    except (ValueError, binascii.Error):
        return None


def _check(row: Any) -> dict:
    return {**dict(row), "trace_id": str(row["trace_id"]), "claims": loads(row["claims"])}


@router.get("/checks", response_model=None)
@soft_endpoint
async def list_checks(
    request: Request,
    verdict: Literal["supported", "unsupported", "unverified", "no_claims"] | None = None,
    status: Literal["pending", "running", "completed", "error", "skipped"] | None = None,
    agent_name: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = None,
    _scope: str = Depends(require_admin),
) -> dict | JSONResponse:
    db = request.app.state.db
    params: list[Any] = []

    def bind(value: Any) -> str:
        params.append(value)
        return f"${len(params)}"

    agent = f"t.agent_name = {bind(agent_name)}" if agent_name else "TRUE"
    count_rows = await db.fetch(
        f"""SELECT c.status, c.verdict, COUNT(*) AS n FROM hallucination_checks c
            JOIN traces t ON t.id = c.trace_id WHERE {agent} GROUP BY 1, 2""",
        *params,
    )
    counts = dict.fromkeys((*VERDICTS, "pending", "error", "skipped"), 0)
    for r in count_rows:
        key = r["verdict"] or ("pending" if r["status"] == "running" else r["status"])
        counts[key] += r["n"]

    conds = [agent]
    if verdict:
        conds.append(f"c.verdict = {bind(verdict)}")
    if status:
        conds.append(f"c.status = {bind(status)}")
    if cursor:
        pos = decode_cursor(cursor)
        if pos is None:
            return error_response(400, "INVALID_CURSOR", "cursor is not valid")
        conds.append(f"(c.created_at, c.trace_id) < ({bind(pos[0])}, {bind(pos[1])})")
    rows = await db.fetch(
        f"""SELECT {COLUMNS} FROM hallucination_checks c JOIN traces t ON t.id = c.trace_id
            WHERE {" AND ".join(conds)}
            ORDER BY c.created_at DESC, c.trace_id DESC LIMIT {bind(limit + 1)}""",
        *params,
    )
    page = rows[:limit]
    more = len(rows) > limit
    return {
        "checks": [_check(r) for r in page],
        "next_cursor": encode_cursor(page[-1]["created_at"], page[-1]["trace_id"])
        if more
        else None,
        "judge_enabled": judge_ready(),
        "counts": counts,
    }


async def _full_check(request: Request, trace_id: UUID) -> dict | None:
    db = request.app.state.db
    row = await db.fetchrow(
        f"""SELECT {COLUMNS} FROM hallucination_checks c JOIN traces t ON t.id = c.trace_id
            WHERE c.trace_id = $1""",
        trace_id,
    )
    if row is None:
        return None
    check = _check(row)
    try:
        question, answer, documents = await load_rag(db, request.app.state.blob, trace_id)
    except PayloadUnavailable as exc:
        log.warning("check documents unavailable trace=%s: %s", trace_id, exc)
        question, answer, documents = None, None, []
    check["question"] = check["question"] or question
    check["answer"] = check["answer"] or answer
    check["documents"] = documents
    return check


@router.get("/traces/{trace_id}/check", response_model=None)
@soft_endpoint
async def get_check(
    trace_id: UUID, request: Request, _scope: str = Depends(require_admin)
) -> dict | JSONResponse:
    check = await _full_check(request, trace_id)
    return check or error_response(404, "CHECK_NOT_FOUND", "this trace has no check")


@router.post("/traces/{trace_id}/check", status_code=202, response_model=None)
@soft_endpoint
async def queue_check(
    trace_id: UUID, request: Request, _scope: str = Depends(require_admin)
) -> dict | JSONResponse:
    if not judge_ready():
        return error_response(409, "JUDGE_DISABLED", JUDGE_DISABLED)
    # A check that is already running keeps running; its result is what was asked for.
    await request.app.state.db.execute(
        """INSERT INTO hallucination_checks (trace_id) SELECT id FROM traces WHERE id = $1
           ON CONFLICT (trace_id) DO UPDATE SET
             status='pending', verdict=NULL, faithfulness=NULL, claims='[]', error=NULL,
             judge_model=NULL, attempts=0, next_attempt_at=now(), completed_at=NULL,
             alert_status=NULL, alert_next_at=NULL
           WHERE hallucination_checks.status <> 'running'""",
        trace_id,
    )
    wake_workers()
    check = await _full_check(request, trace_id)
    return check or error_response(404, "TRACE_NOT_FOUND", "trace not found")


class CheckDocument(BaseModel):
    id: str | None = None
    content: str = Field(min_length=1, max_length=200_000)
    metadata: dict = Field(default_factory=dict)


class CheckRequest(BaseModel):
    question: str = Field(default="", max_length=32_000)
    answer: str = Field(min_length=1, max_length=32_000)
    documents: list[CheckDocument] = Field(min_length=1, max_length=200)


@router.post("/check", response_model=None)
@soft_endpoint
async def check_now(
    payload: CheckRequest, request: Request, _scope: str = Depends(require_ingest)
) -> dict | Response:
    from dexora.server.engines.faithfulness import JudgeError, check_faithfulness

    if not judge_ready():
        return error_response(409, "JUDGE_DISABLED", JUDGE_DISABLED)
    try:
        async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
            result = await check_faithfulness(
                payload.question, payload.answer, [d.model_dump() for d in payload.documents]
            )
    except TimeoutError:
        return error_response(502, "JUDGE_FAILED", "judge timed out", {"retryable": True})
    except JudgeError as exc:
        return error_response(502, "JUDGE_FAILED", str(exc), {"retryable": exc.retryable})
    return result.to_dict()
