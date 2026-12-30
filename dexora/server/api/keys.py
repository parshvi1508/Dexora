"""API keys over HTTP: a team adds and removes its people and apps without database access.

One key per person or app. An admin key manages the keys of its own tenant. The server operator
(admin of the default tenant) also makes keys for other tenants, which is how a new team starts.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from dexora.server.core.auth import (
    BOOTSTRAP_NAME,
    TENANT_ID,
    AuthContext,
    create_api_key,
    list_api_keys,
    require_admin,
    require_member,
    revoke_api_key,
)
from dexora.server.core.errors import error_response, soft_endpoint
from dexora.server.models.trace import CleanStr

router = APIRouter()


class KeyRequest(BaseModel):
    name: CleanStr = Field(min_length=1, max_length=128)
    scope: Literal["ingest", "admin"] = "ingest"
    tenant_id: str | None = Field(default=None, pattern=rf"^{TENANT_ID.pattern}$")


@router.get("/keys", response_model=None)
@soft_endpoint
async def list_keys(request: Request, ctx: AuthContext = Depends(require_admin)) -> dict:
    """The keys of the caller's tenant, or of every tenant for the operator. Never the secret."""
    rows = await list_api_keys(request.app.state.db, None if ctx.is_operator else ctx.tenant_id)
    return {
        "keys": [dict(r) for r in rows],
        "current_key_id": str(ctx.key_id),
        "tenant_id": ctx.tenant_id,
        "is_operator": ctx.is_operator,
    }


@router.post("/keys", status_code=201, response_model=None)
@soft_endpoint
async def create_key(
    payload: KeyRequest, request: Request, ctx: AuthContext = Depends(require_member)
) -> dict | JSONResponse:
    """Create a key. This answer is the only place where it can be read."""
    tenant_id = payload.tenant_id or ctx.tenant_id
    if tenant_id != ctx.tenant_id and not ctx.is_operator:
        return error_response(403, "OTHER_TENANT", "only the server operator can do this")
    name = payload.name.strip()
    if not name or name == BOOTSTRAP_NAME:  # startup revokes old keys of that name
        return error_response(422, "INVALID_NAME", "choose another name for this key")
    # A key for reading is personal and ends with the membership. An app keeps recording.
    owner = ctx.user_id if payload.scope == "admin" else None
    raw = await create_api_key(
        request.app.state.db, payload.scope, name, tenant_id=tenant_id, user_id=owner
    )
    return {"key": raw, "name": name, "scope": payload.scope, "tenant_id": tenant_id}


@router.delete("/keys/{key_id}", status_code=204, response_model=None)
@soft_endpoint
async def remove_key(
    key_id: UUID, request: Request, ctx: AuthContext = Depends(require_admin)
) -> Response:
    """Revoke a key. What it recorded stays."""
    if key_id == ctx.key_id:
        return error_response(409, "KEY_IN_USE", "you are signed in with this key")
    db = request.app.state.db
    name = await revoke_api_key(db, key_id, None if ctx.is_operator else ctx.tenant_id)
    if name is None:
        return error_response(404, "KEY_NOT_FOUND", "no active key with that id")
    return Response(status_code=204)
