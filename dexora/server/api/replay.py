"""Take a trace out of Dexora: as a replay bundle, or as OTLP/JSON for any OTel collector."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from dexora.sdk.adapters.otel_export import to_otlp_resource_spans
from dexora.server.api.traces import load_trace
from dexora.server.core.auth import AuthContext, require_admin
from dexora.server.core.errors import error_response, soft_endpoint
from dexora.server.replay import build_replay_bundle

router = APIRouter()


@router.get("/traces/{trace_id}/replay", response_model=None)
@soft_endpoint
async def get_replay_bundle(
    trace_id: UUID, request: Request, ctx: AuthContext = Depends(require_admin)
) -> dict | JSONResponse:
    trace = await load_trace(request, trace_id, ctx)
    if trace is None:
        return error_response(404, "TRACE_NOT_FOUND", "trace not found")
    return build_replay_bundle(trace)


@router.get("/traces/{trace_id}/otlp", response_model=None)
@soft_endpoint
async def get_otlp(
    trace_id: UUID, request: Request, ctx: AuthContext = Depends(require_admin)
) -> dict | JSONResponse:
    trace = await load_trace(request, trace_id, ctx)
    if trace is None:
        return error_response(404, "TRACE_NOT_FOUND", "trace not found")
    return to_otlp_resource_spans(trace.model_dump(mode="json"))
