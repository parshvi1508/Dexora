"""Try a prompt on the page, without an agent: run it once, then ask Why? and repair it."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from dexora.server.accounts import (
    DEMO_USED_UP,
    FREE_CHARS,
    INGEST_FULL,
    demo_calls_left,
    demo_model,
    ingest_fits,
    payer,
)
from dexora.server.api.traces import _scrub, record_trace
from dexora.server.core.auth import AuthContext, require_admin
from dexora.server.core.config import settings
from dexora.server.core.db import DatabasePool
from dexora.server.core.errors import error_response, soft_endpoint
from dexora.server.decision_tests import system_of, try_system
from dexora.server.demo import run_once
from dexora.server.engines import why
from dexora.server.engines.decisions import Decision
from dexora.server.engines.llm_client import ChatError
from dexora.server.engines.why import Call, NotReplayable
from dexora.server.models.trace import CleanStr, TraceIngest

router = APIRouter()

AGENT = "my-prompt"
NOT_BLANK = r"\S"
NEEDED_CALLS = 20  # one run and its explanation
# On the server's own key a stranger's prompt stays small.
FREE_TOKENS = 1000
TOO_LONG = f"Without your own model key, the texts may have {FREE_CHARS} characters together."
NEEDS_KEY = "Add a model key to run your own prompt. A free one from Groq works."


class ToolSpec(BaseModel):
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    description: CleanStr = Field(default="", max_length=1000)
    parameters: dict = Field(default_factory=lambda: {"type": "object", "properties": {}})


class PlaygroundRequest(BaseModel):
    system: CleanStr = Field(min_length=1, max_length=50_000, pattern=NOT_BLANK)
    request: CleanStr = Field(min_length=1, max_length=20_000, pattern=NOT_BLANK)
    tools: list[ToolSpec] = Field(default_factory=list, max_length=20)
    model: CleanStr | None = Field(default=None, min_length=1, max_length=128)


class SystemRequest(BaseModel):
    span_id: UUID
    system: Annotated[CleanStr, Field(min_length=1, max_length=100_000, pattern=NOT_BLANK)]


async def _is_free(db: DatabasePool, tenant_id: str) -> bool:
    """Whether a run of this workspace is paid by the demo budget of the server."""
    return (await payer(db, tenant_id, False)).kind == "nobody"


@router.get("/playground", response_model=None)
@soft_endpoint
async def options(request: Request, ctx: AuthContext = Depends(require_admin)) -> dict:
    """Who pays for the next run, and on which model it goes."""
    db = request.app.state.db
    if not await _is_free(db, ctx.tenant_id):
        kind = (await payer(db, ctx.tenant_id, False)).kind
        return {"paid_by": kind, "ready": True, "model": settings.xai_llm_model}
    left = await demo_calls_left(db, ctx.tenant_id) if settings.demo_calls_per_day else 0
    ready = left >= NEEDED_CALLS and why._llm.configured
    return {"paid_by": "demo", "ready": ready, "model": await demo_model(db, ctx.tenant_id)}


@router.post("/playground", status_code=201, response_model=None)
@soft_endpoint
async def run_prompt(
    payload: PlaygroundRequest, request: Request, ctx: AuthContext = Depends(require_admin)
) -> dict | JSONResponse:
    """Ask the model once and record it like a run of an agent. No tool is really called."""
    db = request.app.state.db
    free = await _is_free(db, ctx.tenant_id)
    params: dict = {"temperature": 0.0}
    model = payload.model or settings.xai_llm_model
    if free:
        if not settings.demo_calls_per_day or not why._llm.configured:
            return error_response(402, "NEEDS_KEY", NEEDS_KEY)
        if len(payload.model_dump_json()) > FREE_CHARS:
            return error_response(422, "TOO_LONG", TOO_LONG)
        if await demo_calls_left(db, ctx.tenant_id) < NEEDED_CALLS:
            return error_response(402, "NEEDS_KEY", DEMO_USED_UP)
        model = await demo_model(db, ctx.tenant_id)
        params = {**params, "max_tokens": FREE_TOKENS}
    if not await ingest_fits(db, ctx.tenant_id, len(payload.model_dump_json())):
        return error_response(429, "WORKSPACE_FULL", INGEST_FULL)

    tools = [{"type": "function", "function": t.model_dump()} for t in payload.tools]
    call = Call(model, [], Decision(), tools, params, tenant_id=ctx.tenant_id, is_demo=free)

    async def ask(ready: Call) -> dict:
        try:
            return await run_once(
                ready.client, AGENT, ready.model, payload.system, payload.request, tools, params
            )
        except ChatError as exc:
            if exc.wait:
                raise why.RateLimited(f"The model did not answer: {exc}") from exc
            raise

    try:
        run = await why.run_paid(db, call, ask)
        run.pop("recorded_model", None)
    except NotReplayable as exc:
        return error_response(400, "NOT_REPLAYABLE", str(exc))
    except ChatError as exc:
        return error_response(502, "MODEL_FAILED", f"The model did not answer: {exc}")
    recorded = TraceIngest(**run)
    _scrub(recorded)
    await record_trace(request, recorded, ctx, is_demo=free, check=False)
    step = next(s for s in recorded.spans if s.span_type == "llm_call")
    return {"trace_id": str(recorded.id), "span_id": str(step.id)}


@router.get("/spans/{span_id}/system", response_model=None)
@soft_endpoint
async def recorded_system(
    span_id: UUID, request: Request, ctx: AuthContext = Depends(require_admin)
) -> dict | JSONResponse:
    """The system prompt of a step, to change it. None when the step has none."""
    call = await _own_call(request, span_id, ctx)
    if isinstance(call, JSONResponse):
        return call
    return {"system": system_of(call.messages)}


@router.post("/attribution/try-system", response_model=None)
@soft_endpoint
async def try_other_system(
    payload: SystemRequest, request: Request, ctx: AuthContext = Depends(require_admin)
) -> dict | JSONResponse:
    """Repeat a step three times with another system prompt. Stores nothing."""
    call = await _own_call(request, payload.span_id, ctx)
    if isinstance(call, JSONResponse):
        return call
    if call.is_demo and len(payload.system) > FREE_CHARS:
        return error_response(422, "TOO_LONG", TOO_LONG)
    if call.is_demo:
        call.params.setdefault("max_tokens", FREE_TOKENS)
    try:
        return await try_system(request.app.state.db, call, payload.system)
    except NotReplayable as exc:
        return error_response(400, "NOT_REPLAYABLE", str(exc))


async def _own_call(request: Request, span_id: UUID, ctx: AuthContext) -> Call | JSONResponse:
    db = request.app.state.db
    try:
        call = await why.load_call(db, request.app.state.blob, span_id)
    except NotReplayable as exc:
        return error_response(400, "NOT_REPLAYABLE", str(exc))
    if call is None or call.tenant_id != ctx.tenant_id:
        return error_response(404, "SPAN_NOT_FOUND", "span not found")
    return call
