"""Inference router: how hard each step looks, and a test of the smaller model. Advice only."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from dexora.server.api.traces import load_trace
from dexora.server.core.auth import AuthContext, require_admin
from dexora.server.core.config import settings
from dexora.server.core.errors import error_response, soft_endpoint
from dexora.server.engines.router import ClassificationResult, ComplexityClassifier
from dexora.server.engines.why import NotReplayable, read_messages, try_model

router = APIRouter()
_clf = ComplexityClassifier()
MAX_CLASSIFY_CHARS = 20_000


class TryModelRequest(BaseModel):
    model: str = Field(min_length=1, max_length=128)


def _advice(result: ClassificationResult) -> dict:
    return {
        "complexity_score": result.score,
        "complexity_level": result.level,
        "recommended_tier": result.recommended_model,
        "recommended_model": getattr(settings, f"router_{result.recommended_model}_model") or None,
    }


@router.get("/router/classify")
@soft_endpoint
async def classify_query(
    text: str = Query(..., min_length=1, max_length=4096),
    _ctx: AuthContext = Depends(require_admin),
) -> dict:
    return {"text_length": len(text), **_advice(_clf.classify(text))}


@router.get("/traces/{trace_id}/routing", response_model=None)
@soft_endpoint
async def trace_routing(
    trace_id: UUID, request: Request, ctx: AuthContext = Depends(require_admin)
) -> dict | JSONResponse:
    """Advice for every LLM step of a run, from the wording of what the user asked."""
    trace = await load_trace(request, trace_id, ctx)
    if trace is None:
        return error_response(404, "TRACE_NOT_FOUND", "trace not found")
    steps = []
    for span in trace.spans:
        if span.span_type != "llm_call":
            continue
        try:
            messages = read_messages(span.input_data)
        except NotReplayable:
            continue
        asked = [m["content"] for m in messages if m["role"] == "user"]
        text = asked[-1] if asked and isinstance(asked[-1], str) else ""
        if text.strip():
            advice = _advice(_clf.classify(text[:MAX_CLASSIFY_CHARS]))
            steps.append({"span_id": str(span.id), "model": span.model, **advice})
    return {"trace_id": str(trace_id), "steps": steps}


@router.post("/spans/{span_id}/try-model", response_model=None)
@soft_endpoint
async def try_other_model(
    span_id: UUID,
    payload: TryModelRequest,
    request: Request,
    ctx: AuthContext = Depends(require_admin),
) -> dict | JSONResponse:
    """Repeat a step on another model and compare the decision. Stores nothing."""
    db = request.app.state.db
    if not await db.fetchval(
        "SELECT 1 FROM spans WHERE id=$1 AND tenant_id=$2", span_id, ctx.tenant_id
    ):
        return error_response(404, "SPAN_NOT_FOUND", "span not found")
    try:
        result = await try_model(db, span_id, payload.model, blob=request.app.state.blob)
    except NotReplayable as exc:
        return error_response(400, "NOT_REPLAYABLE", str(exc))
    return result or error_response(404, "SPAN_NOT_FOUND", "span not found")
