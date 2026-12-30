"""Saved decisions that must stay right."""

from __future__ import annotations

from typing import Self
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator

from dexora.server.core.auth import AuthContext, require_admin
from dexora.server.core.errors import error_response, soft_endpoint
from dexora.server.core.jsonsafe import loads
from dexora.server.decision_tests import MAX_TESTS, run_test, save_test
from dexora.server.engines.why import NotReplayable
from dexora.server.models.trace import CleanStr

router = APIRouter()


class TestRequest(BaseModel):
    span_id: UUID
    name: CleanStr = Field(min_length=1, max_length=200)
    remove_parts: list[int] = Field(default_factory=list, max_length=50)
    expect_tools: list[CleanStr] | None = Field(default=None, max_length=20)
    # The right value of an argument, by its name, such as {"amount": "50"}.
    expect_args: dict[CleanStr, CleanStr] = Field(default_factory=dict, max_length=20)
    must_contain: CleanStr | None = Field(default=None, max_length=500)
    must_not_contain: CleanStr | None = Field(default=None, max_length=500)
    # The repaired system prompt, in the place of the recorded one.
    system: CleanStr | None = Field(default=None, min_length=1, max_length=100_000)

    @model_validator(mode="after")
    def _something_expected(self) -> Self:
        rules = (self.expect_args, self.must_contain, self.must_not_contain)
        if self.expect_tools is None and not any(rules):
            raise ValueError("say what the right decision is")
        if any(n < 0 for n in self.remove_parts):
            raise ValueError("parts are numbered from 0")
        if self.system and self.remove_parts:
            raise ValueError("give a system prompt or remove_parts, not both")
        return self


class RunRequest(BaseModel):
    system: CleanStr | None = Field(default=None, min_length=1, max_length=100_000)
    model: CleanStr | None = Field(default=None, min_length=1, max_length=128)


@router.get("/tests", response_model=None)
@soft_endpoint
async def list_tests(request: Request, ctx: AuthContext = Depends(require_admin)) -> dict:
    rows = await request.app.state.db.fetch(
        """SELECT id, name, call->>'model' AS model, removed, expect, is_demo, created_at,
                  last_result, last_run_at
           FROM decision_tests WHERE tenant_id=$1 ORDER BY created_at DESC""",
        ctx.tenant_id,
    )
    fields = ("removed", "expect", "last_result")
    return {"tests": [{**dict(r), **{f: loads(r[f]) for f in fields}} for r in rows]}


@router.post("/tests", status_code=201, response_model=None)
@soft_endpoint
async def create_test(
    payload: TestRequest, request: Request, ctx: AuthContext = Depends(require_admin)
) -> dict | JSONResponse:
    """Save a step without the part that misled it, and what the right decision is."""
    db = request.app.state.db
    if not await db.fetchval(
        "SELECT 1 FROM spans WHERE id=$1 AND tenant_id=$2", payload.span_id, ctx.tenant_id
    ):
        return error_response(404, "SPAN_NOT_FOUND", "span not found")
    expect = {
        "tools": sorted(payload.expect_tools) if payload.expect_tools is not None else None,
        "args": payload.expect_args or None,
        "must_contain": payload.must_contain,
        "must_not_contain": payload.must_not_contain,
    }
    try:
        test_id = await save_test(
            db,
            request.app.state.blob,
            ctx.tenant_id,
            payload.span_id,
            payload.name,
            payload.remove_parts,
            {k: v for k, v in expect.items() if v is not None},
            payload.system,
        )
    except NotReplayable as exc:
        return error_response(400, "NOT_REPLAYABLE", str(exc))
    if test_id is None:
        return error_response(409, "TOO_MANY_TESTS", f"a workspace holds {MAX_TESTS} tests")
    return {"id": str(test_id)}


@router.post("/tests/{test_id}/run", response_model=None)
@soft_endpoint
async def run_one(
    test_id: UUID,
    request: Request,
    payload: RunRequest | None = None,
    ctx: AuthContext = Depends(require_admin),
) -> dict | JSONResponse:
    """Repeat the saved call three times. Passes only when every run is right."""
    db, given = request.app.state.db, payload or RunRequest()
    row = await db.fetchrow(
        "SELECT id, call, expect, is_demo FROM decision_tests WHERE id=$1 AND tenant_id=$2",
        test_id,
        ctx.tenant_id,
    )
    if row is None:
        return error_response(404, "TEST_NOT_FOUND", "test not found")
    try:
        return await run_test(db, ctx.tenant_id, row, given.system, given.model)
    except NotReplayable as exc:
        return error_response(400, "NOT_REPLAYABLE", str(exc))


@router.delete("/tests/{test_id}", status_code=204, response_model=None)
@soft_endpoint
async def delete_test(
    test_id: UUID, request: Request, ctx: AuthContext = Depends(require_admin)
) -> Response:
    done = await request.app.state.db.execute(
        "DELETE FROM decision_tests WHERE id=$1 AND tenant_id=$2", test_id, ctx.tenant_id
    )
    if done == "DELETE 0":
        return error_response(404, "TEST_NOT_FOUND", "test not found")
    return Response(status_code=204)
