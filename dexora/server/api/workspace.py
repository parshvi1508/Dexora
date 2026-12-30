"""People, roles and settings of a workspace (ADR-074)."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from dexora.server import accounts, workspaces
from dexora.server.api.account import start_session
from dexora.server.core.auth import (
    NOT_OWNER,
    AuthContext,
    is_signup,
    require_admin,
    require_owner,
    require_person,
)
from dexora.server.core.errors import error_response, soft_endpoint

router = APIRouter()


class InviteRequest(BaseModel):
    role: Literal["member", "viewer"] = "member"


class JoinRequest(BaseModel):
    token: str = Field(min_length=20, max_length=100)


class SwitchRequest(BaseModel):
    tenant_id: str = Field(max_length=64)


class SettingsRequest(BaseModel):
    explain_failures: bool


@router.get("/workspace", response_model=None)
@soft_endpoint
async def read_workspace(request: Request, ctx: AuthContext = Depends(require_admin)) -> dict:
    db = request.app.state.db
    return {
        "role": ctx.role,
        "user_id": ctx.user_id,
        "people": await workspaces.people(db, ctx.tenant_id),
        "invites": await workspaces.invites(db, ctx.tenant_id) if ctx.role == "owner" else [],
        "can_invite": ctx.role == "owner" and is_signup(ctx.tenant_id) and not ctx.is_guest,
        "explain_failures": await workspaces.explains_failures(db, ctx.tenant_id),
    }


@router.put("/workspace/settings", response_model=None)
@soft_endpoint
async def change_settings(
    payload: SettingsRequest, request: Request, ctx: AuthContext = Depends(require_owner)
) -> Any:
    db = request.app.state.db
    if payload.explain_failures:
        who = await accounts.payer(db, ctx.tenant_id, False)
        if who.kind == "nobody":
            return error_response(409, "NO_MODEL_KEY", who.reason)
    await workspaces.set_explain_failures(db, ctx.tenant_id, payload.explain_failures)
    return {"explain_failures": payload.explain_failures}


@router.post("/workspace/invites", status_code=201, response_model=None)
@soft_endpoint
async def create_invite(
    payload: InviteRequest, request: Request, ctx: AuthContext = Depends(require_owner)
) -> Any:
    """Make an invite. This answer is the only place where its secret can be read."""
    if not is_signup(ctx.tenant_id):
        return error_response(409, "USE_KEYS", "give each person a key; this team has no sign-in")
    token = await workspaces.invite(request.app.state.db, ctx.tenant_id, payload.role)
    if token is None:
        message = f"A workspace has at most {workspaces.MAX_PEOPLE} people and open invites."
        return error_response(409, "WORKSPACE_FULL", message)
    return {"token": token, "role": payload.role, "days": workspaces.INVITE_DAYS}


@router.delete("/workspace/invites/{invite_id}", status_code=204, response_model=None)
@soft_endpoint
async def delete_invite(
    invite_id: UUID, request: Request, ctx: AuthContext = Depends(require_owner)
) -> Response:
    await request.app.state.db.execute(
        "DELETE FROM workspace_invites WHERE id=$1 AND tenant_id=$2", invite_id, ctx.tenant_id
    )
    return Response(status_code=204)


@router.post("/workspace/join", response_model=None)
@soft_endpoint
async def join_workspace(
    payload: JoinRequest,
    request: Request,
    response: Response,
    ctx: AuthContext = Depends(require_person),
) -> Any:
    assert ctx.user_id
    tenant_id = await workspaces.join(request.app.state.db, ctx.user_id, payload.token)
    if tenant_id is None:
        message = "This invite was used, withdrawn or is too old. Ask for a new one."
        return error_response(404, "INVITE_NOT_VALID", message)
    await start_session(request, response, tenant_id, ctx.user_id)
    return {"tenant_id": tenant_id}


@router.post("/workspace/switch", response_model=None)
@soft_endpoint
async def switch_workspace(
    payload: SwitchRequest,
    request: Request,
    response: Response,
    ctx: AuthContext = Depends(require_person),
) -> Any:
    assert ctx.user_id
    mine = await workspaces.of_user(request.app.state.db, ctx.user_id)
    if payload.tenant_id not in {w["tenant_id"] for w in mine}:
        return error_response(404, "WORKSPACE_NOT_FOUND", "you are not in this workspace")
    await start_session(request, response, payload.tenant_id, ctx.user_id)
    return {"tenant_id": payload.tenant_id}


@router.put("/workspace/people/{user_id}", status_code=204, response_model=None)
@soft_endpoint
async def change_role(
    user_id: UUID,
    payload: InviteRequest,
    request: Request,
    ctx: AuthContext = Depends(require_owner),
) -> Response:
    if not await workspaces.set_role(request.app.state.db, ctx.tenant_id, user_id, payload.role):
        return error_response(404, "PERSON_NOT_FOUND", "nobody whose role can be changed")
    return Response(status_code=204)


@router.delete("/workspace/people/{user_id}", status_code=204, response_model=None)
@soft_endpoint
async def remove_person(
    user_id: UUID, request: Request, ctx: AuthContext = Depends(require_person)
) -> Response:
    """The owner removes a person, or a person leaves. Their sessions and keys stop at once."""
    if ctx.role != "owner" and user_id != ctx.user_id:
        return error_response(403, "NOT_OWNER", NOT_OWNER)
    if not await workspaces.remove(request.app.state.db, ctx.tenant_id, user_id):
        return error_response(404, "PERSON_NOT_FOUND", "nobody who can be removed")
    return Response(status_code=204)
