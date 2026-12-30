"""Bring runs from another tool into Dexora (SPEC 26)."""

from __future__ import annotations

import asyncio
import logging

import orjson
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from dexora.server.accounts import INGEST_FULL, ingest_fits
from dexora.server.api.traces import TraceConflict, record_trace
from dexora.server.core.auth import AuthContext, require_member
from dexora.server.core.errors import error_response, soft_endpoint
from dexora.server.langfuse import (
    MAX_RUNS,
    LangfuseError,
    LangfuseReader,
    allowed_urls,
    explainable,
    run_uuid,
    to_trace,
)
from dexora.server.models.trace import TraceIngest

log = logging.getLogger(__name__)
router = APIRouter()
IMPORT_SECONDS = 80  # hosts such as Render end a request after about 100 seconds


class LangfuseImport(BaseModel):
    url: str
    public_key: str = Field(min_length=1, max_length=200)
    secret_key: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=10, ge=1, le=MAX_RUNS)


@router.get("/import/langfuse", response_model=None)
async def import_options(_ctx: AuthContext = Depends(require_member)) -> dict:
    return {"urls": allowed_urls(), "max_runs": MAX_RUNS}


@router.post("/import/langfuse", response_model=None)
@soft_endpoint
async def import_langfuse(
    payload: LangfuseImport, request: Request, ctx: AuthContext = Depends(require_member)
) -> dict | JSONResponse:
    """Copy the latest runs. Runs that are here already are skipped. The keys are not stored."""
    url, db = payload.url.rstrip("/"), request.app.state.db
    if url not in allowed_urls():
        return error_response(
            422, "UNKNOWN_SERVER", "this server is not in LANGFUSE_URLS; its operator can add it"
        )
    done = {"imported": 0, "already_here": 0, "skipped": 0, "can_be_explained": 0}
    reader = LangfuseReader(url, payload.public_key, payload.secret_key)
    problem = None
    try:
        async with asyncio.timeout(IMPORT_SECONDS):
            runs = await reader.latest_runs(payload.limit)
            ids = {run: run_uuid(ctx.tenant_id, url, run) for run in runs}
            here = {
                r["id"]
                for r in await db.fetch(
                    "SELECT id FROM traces WHERE id=ANY($1::uuid[])", list(ids.values())
                )
            }
            for run, trace_id in ids.items():
                if trace_id in here:
                    done["already_here"] += 1
                    continue
                steps = await reader.steps(run)
                if not steps:
                    done["skipped"] += 1
                    continue
                trace = await asyncio.to_thread(to_trace, steps, trace_id, run)
                size = len(orjson.dumps(trace, default=str))
                if not await ingest_fits(db, ctx.tenant_id, size):
                    problem = INGEST_FULL
                    break
                try:
                    # No checks: each would cost judge calls that nobody asked for.
                    await record_trace(request, TraceIngest(**trace), ctx, check=False)
                except (ValidationError, TraceConflict) as exc:
                    log.warning("langfuse run skipped: %s", type(exc).__name__)
                    done["skipped"] += 1
                    continue
                done["imported"] += 1
                done["can_be_explained"] += explainable(trace)
    except LangfuseError as exc:
        problem = str(exc)
    except TimeoutError:
        problem = "Langfuse was slow, so the import stopped. Start it again to continue."
    finally:
        await reader.close()
    if problem and not done["imported"]:
        return error_response(502, "IMPORT_FAILED", problem)
    return {**done, "problem": problem}
