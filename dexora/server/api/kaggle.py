"""Kaggle workflow: export traces for GPU-based attention extraction, import results.

GET  /api/v1/traces/export?needs_attribution=true  — export traces needing deep analysis
POST /api/v1/attributions/import                    — import Kaggle-computed attributions
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

import orjson
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from dexora.server.core.auth import AuthContext, require_admin
from dexora.server.core.errors import soft_endpoint
from dexora.server.core.jsonsafe import loads
from dexora.server.core.redis import attribution_key

log = logging.getLogger(__name__)
router = APIRouter()


class KaggleAttributionItem(BaseModel):
    span_id: uuid.UUID
    trace_id: uuid.UUID | None = None
    method: str = "attention"
    model_id: str | None = None
    input_segments: list[dict] = Field(default_factory=list)
    labels: list[str] = Field(default_factory=list)
    scores: list[float] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class KaggleImportPayload(BaseModel):
    attributions: list[KaggleAttributionItem] = Field(max_length=500)


@router.get("/traces/export", response_model=None)
@soft_endpoint
async def export_traces_for_attribution(
    request: Request,
    needs_attribution: bool = Query(True),
    limit: int = Query(100, ge=1, le=1000),
    ctx: AuthContext = Depends(require_admin),
) -> dict | JSONResponse:
    db = request.app.state.db

    base = """SELECT s.id AS span_id, s.trace_id, s.name, s.span_type,
                      s.input_data, s.output_data, s.model, t.agent_name
               FROM spans s JOIN traces t ON s.trace_id = t.id
               WHERE s.input_data IS NOT NULL AND s.output_data IS NOT NULL
                 AND s.span_type = 'llm_call' AND s.tenant_id = $2"""
    if needs_attribution:
        base += " AND NOT EXISTS (SELECT 1 FROM attributions a WHERE a.span_id = s.id)"
    rows = await db.fetch(base + " ORDER BY s.started_at DESC LIMIT $1", limit, ctx.tenant_id)

    traces = [
        {
            "span_id": str(r["span_id"]),
            "trace_id": str(r["trace_id"]),
            "agent_name": r["agent_name"],
            "name": r["name"],
            "span_type": r["span_type"],
            "model": r["model"],
            "input_data": loads(r["input_data"]),
            "output_data": loads(r["output_data"]),
        }
        for r in rows
    ]

    log.info("kaggle export: %d spans (needs_attribution=%s)", len(traces), needs_attribution)
    return {"spans": traces, "count": len(traces), "exported_at": datetime.now(UTC).isoformat()}


@router.post("/attributions/import", status_code=201, response_model=None)
@soft_endpoint
async def import_kaggle_attributions(
    payload: KaggleImportPayload,
    request: Request,
    ctx: AuthContext = Depends(require_admin),
) -> dict | JSONResponse:
    db = request.app.state.db
    imported = 0
    skipped = 0
    errors: list[str] = []

    for item in payload.attributions:
        try:
            span_exists = await db.fetchval(
                "SELECT 1 FROM spans WHERE id=$1 AND tenant_id=$2", item.span_id, ctx.tenant_id
            )
            if not span_exists:
                skipped += 1
                errors.append(f"span {item.span_id} not found")
                continue

            segments = item.input_segments
            if not segments and item.labels:
                segments = [{"label": lb} for lb in item.labels]

            if len(item.scores) != len(segments):
                skipped += 1
                errors.append(f"span {item.span_id}: scores/segments length mismatch")
                continue

            attr_id = uuid.uuid4()
            await db.execute(
                """INSERT INTO attributions (id,span_id,method,input_segments,scores,confidence)
                   VALUES ($1,$2,$3,$4,$5,$6)""",
                attr_id,
                item.span_id,
                item.method,
                orjson.dumps(segments).decode(),
                orjson.dumps(item.scores).decode(),
                item.confidence,
            )
            await request.app.state.redis.delete(attribution_key(ctx.tenant_id, item.span_id))
            imported += 1
        except Exception as exc:
            skipped += 1
            log.warning("kaggle import failed span=%s: %s", item.span_id, exc)
            errors.append(f"span {item.span_id}: could not be stored")

    log.info("kaggle import: %d imported, %d skipped", imported, skipped)
    return {
        "imported": imported,
        "skipped": skipped,
        "errors": errors[:20],
    }
