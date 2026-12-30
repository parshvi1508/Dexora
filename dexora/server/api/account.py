"""Sign-in with GitHub, the demo, and a workspace's own model key (ADR-069)."""

from __future__ import annotations

import base64
import hashlib
import logging
import secrets
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from dexora.server import workspaces
from dexora.server.accounts import (
    DEMO_CALLS,
    DEMO_USED_UP,
    EVERYONE,
    GUEST_HOURS,
    GUESTS,
    GUESTS_PER_DAY,
    PROVIDERS,
    DemoClient,
    delete_old_guests,
    delete_workspace,
    demo_calls_left,
    demo_model,
    judge_key,
    new_guest,
    save_model_key,
    sign_in,
    spend,
)
from dexora.server.api.traces import TraceConflict, record_trace
from dexora.server.checks import judge_ready
from dexora.server.core.auth import (
    NOT_OWNER,
    SESSION_COOKIE,
    VIEWER,
    AuthContext,
    authenticate,
    create_session,
    hash_api_key,
    identify,
    is_signup,
    require_admin,
    same_site,
)
from dexora.server.core.config import settings
from dexora.server.core.errors import error_response, soft_endpoint
from dexora.server.demo import recorded_run, run_agent
from dexora.server.engines import why
from dexora.server.engines.llm_client import ChatError
from dexora.server.models.trace import TraceIngest

log = logging.getLogger(__name__)
router = APIRouter()

AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
TOKEN_URL = "https://github.com/login/oauth/access_token"
USER_URL = "https://api.github.com/user"
STATE_COOKIE = "dexora_oauth"
STATE_PATH = "/api/v1/auth/github"
MIN_DEMO_CALLS = 20  # one agent run and its explanation
DEMO_OFF = ("DEMO_OFF", "the demo is not switched on here")


def github_ready() -> bool:
    return bool(settings.github_client_id and settings.github_client_secret)


def live_demo_ready() -> bool:
    return settings.demo_calls_per_day > 0 and why._llm.configured


def _https(request: Request) -> bool:
    # A client that forges this header only changes its own cookie.
    forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
    return "https" in (request.url.scheme, forwarded)


def _set_session(response: Response, request: Request, raw: str, hours: int) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        raw,
        max_age=hours * 3600,
        httponly=True,
        secure=_https(request),
        samesite="lax",
        path="/",
    )


async def _end_session(request: Request) -> None:
    if raw := request.cookies.get(SESSION_COOKIE):
        await request.app.state.db.execute(
            """UPDATE api_keys SET revoked_at=now()
               WHERE key_hash=$1 AND is_session AND revoked_at IS NULL""",
            hash_api_key(raw),
        )


async def start_session(
    request: Request, response: Response, tenant_id: str, user_id: UUID
) -> None:
    """Sign this browser in to one workspace, in place of the one it was in."""
    db, hours = request.app.state.db, settings.session_days * 24
    raw = await create_session(db, tenant_id, hours, user_id)
    await _end_session(request)
    _set_session(response, request, raw, hours)


# --- who am I -----------------------------------------------------------------


@router.get("/auth/session", response_model=None)
@soft_endpoint
async def session(request: Request) -> dict:
    """What the first page needs: ways in, and who is signed in. Never 401."""
    db = request.app.state.db
    options = {"github": github_ready(), "demo": settings.demo_calls_per_day > 0}
    raw = request.headers.get("x-api-key") or request.cookies.get(SESSION_COOKIE)
    ctx = await authenticate(db, raw) if raw else None
    if ctx is None or ctx.scope != "admin":
        return {**options, "workspace": None}
    login = await db.fetchval(
        "SELECT login FROM users WHERE id=$1 OR $1 IS NULL AND tenant_id=$2",
        ctx.user_id,
        ctx.tenant_id,
    )
    row = await db.fetchrow(
        "SELECT provider, key_hint, updated_at FROM model_keys WHERE tenant_id=$1", ctx.tenant_id
    )
    return {
        **options,
        "workspace": {
            "tenant_id": ctx.tenant_id,
            "login": login,
            "role": ctx.role,
            "others": await workspaces.of_user(db, ctx.user_id) if ctx.user_id else [],
            "kind": "guest" if ctx.is_guest else "github" if is_signup(ctx.tenant_id) else "team",
            "model_key": dict(row) if row else None,
            "can_store_model_key": bool(settings.secret_key),
            "checks": judge_ready() and await judge_key(db, ctx.tenant_id) is not None,
        },
        "providers": [{"id": k, "name": name} for k, (name, _) in PROVIDERS.items()],
    }


@router.post("/auth/logout", status_code=204, response_model=None)
@soft_endpoint
async def logout(request: Request) -> Response:
    if not same_site(request.headers):
        return error_response(403, "OTHER_SITE", "request from another site")
    await _end_session(request)
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


@router.delete("/auth/workspace", status_code=204, response_model=None)
@soft_endpoint
async def remove_workspace(
    request: Request, ctx: AuthContext = Depends(require_admin)
) -> Response:
    """Delete the caller's workspace with all runs, keys and tests."""
    if ctx.role != "owner":
        return error_response(403, "NOT_OWNER", NOT_OWNER)
    if not is_signup(ctx.tenant_id):
        return error_response(409, "NOT_YOURS", "a team made by the server operator stays")
    await delete_workspace(request.app.state.db, request.app.state.blob, ctx.tenant_id)
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


# --- GitHub -------------------------------------------------------------------


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


@router.get("/auth/github", response_model=None)
async def github_start(request: Request) -> Response:
    if not github_ready():
        return error_response(404, "SIGN_IN_OFF", "sign-in with GitHub is not set up here")
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    # No redirect_uri: GitHub uses the one registered for the app.
    query = {
        "client_id": settings.github_client_id,
        "state": state,
        "code_challenge": _challenge(verifier),
        "code_challenge_method": "S256",
    }
    response = RedirectResponse(f"{AUTHORIZE_URL}?{urlencode(query)}", status_code=302)
    response.set_cookie(
        STATE_COOKIE,
        f"{state}.{verifier}",
        max_age=600,
        httponly=True,
        secure=_https(request),
        samesite="lax",
        path=STATE_PATH,
    )
    return response


async def _github_user(code: str, verifier: str) -> tuple[int, str]:
    """(id, login). The access token is used once and not stored."""
    headers = {"Accept": "application/json", "User-Agent": "dexora"}
    async with httpx.AsyncClient(timeout=15, headers=headers) as client:
        resp = await client.post(
            TOKEN_URL,
            data={
                "client_id": settings.github_client_id,
                "client_secret": settings.github_client_secret,
                "code": code,
                "code_verifier": verifier,
            },
        )
        token = resp.json().get("access_token")
        if not token:
            raise ValueError("GitHub gave no access token")
        resp = await client.get(USER_URL, headers={"Authorization": f"Bearer {token}"})
        resp.raise_for_status()
        user = resp.json()
        return int(user["id"]), str(user["login"])


@router.get("/auth/github/callback", response_model=None)
async def github_callback(request: Request, code: str = "", state: str = "") -> Response:
    """GitHub sends the browser back here. Every failure returns to the page with a reason."""

    def back(problem: str = "") -> Response:
        response = RedirectResponse(f"/?signin={problem}" if problem else "/", status_code=302)
        response.delete_cookie(STATE_COOKIE, path=STATE_PATH)
        return response

    expected, _, verifier = request.cookies.get(STATE_COOKIE, "").partition(".")
    if not github_ready() or not code:
        return back("cancelled")
    if not expected or not secrets.compare_digest(expected.encode(), state.encode()):
        return back("expired")
    try:
        github_id, login = await _github_user(code, verifier)
    except (httpx.HTTPError, ValueError, LookupError, TypeError, AttributeError) as exc:
        log.warning("github sign-in failed: %s", type(exc).__name__)
        return back("failed")
    response = back()
    await start_session(request, response, *await sign_in(request.app.state.db, github_id, login))
    return response


# --- demo ---------------------------------------------------------------------


@router.post("/demo", status_code=201, response_model=None)
@soft_endpoint
async def run_demo(
    request: Request, response: Response, live: bool = False
) -> dict | JSONResponse:
    """Show the last recorded run with its explanation, or run the agent now.

    A visitor who is not signed in gets a workspace for a day."""
    if settings.demo_calls_per_day <= 0:
        return error_response(404, *DEMO_OFF)
    if not same_site(request.headers):
        return error_response(403, "OTHER_SITE", "request from another site")
    db, guest = request.app.state.db, None
    try:
        ctx = await identify(request, request.headers.get("x-api-key"))
        if ctx.scope != "admin":
            return error_response(403, "NOT_ADMIN", "this key only sends runs")
        if ctx.role == "viewer":
            return error_response(403, "VIEWER", VIEWER)
    except HTTPException:  # no key, or one that no longer works
        ctx, guest = None, new_guest()
    tenant_id = ctx.tenant_id if ctx else str(guest)

    recorded = None if live else await recorded_run(db, tenant_id)
    if recorded:
        run = recorded[0]
    elif not live_demo_ready():
        return error_response(404, *DEMO_OFF)
    elif await demo_calls_left(db, tenant_id) < MIN_DEMO_CALLS:
        return error_response(429, "DEMO_USED_UP", DEMO_USED_UP)
    else:
        try:
            model = await demo_model(db, tenant_id)
            run = await run_agent(DemoClient(why._llm, db, tenant_id), model)
        except ChatError as exc:
            return error_response(502, "DEMO_FAILED", f"The model did not answer: {exc}")
    payload = TraceIngest(**run)
    if ctx is None:
        if not await spend(db, EVERYONE, GUESTS, 1, GUESTS_PER_DAY):
            return error_response(429, "TOO_MANY_GUESTS", "Too many visitors today. Try tomorrow.")
        await delete_old_guests(db, request.app.state.blob)
        raw = await create_session(db, tenant_id, GUEST_HOURS)
        ctx = await authenticate(db, raw)
        assert ctx is not None
        _set_session(response, request, raw, GUEST_HOURS)
    step = next(s for s in payload.spans if s.span_type == "llm_call")
    found = {"trace_id": str(payload.id), "span_id": str(step.id), "recorded": bool(recorded)}
    # The recorded run has the same ids each time, so a second click opens the same copy.
    if recorded and await db.fetchval("SELECT 1 FROM attributions WHERE span_id=$1", step.id):
        return found
    try:
        await record_trace(request, payload, ctx, is_demo=True)
    except TraceConflict:
        if not recorded:
            raise
    if recorded:
        await why.store(db, step.id, recorded[1], recorded[2])
    return found


@router.get("/demo/usage", response_model=None)
@soft_endpoint
async def demo_usage(request: Request, ctx: AuthContext = Depends(require_admin)) -> dict:
    used = await request.app.state.db.fetchval(
        """SELECT sum(amount)::int FROM daily_usage
           WHERE day=current_date AND tenant_id=$1 AND starts_with(kind, $2)""",
        EVERYONE,
        DEMO_CALLS,
    )
    left = await demo_calls_left(request.app.state.db, ctx.tenant_id)
    return {"calls_left": left, **({"used_by_all": used or 0} if ctx.is_operator else {})}


# --- model key ----------------------------------------------------------------


async def key_owner(ctx: AuthContext = Depends(require_admin)) -> AuthContext:
    """Who may set the model key: the owner, or a guest, whose workspace is gone after a day."""
    if not ctx.is_guest and ctx.role != "owner":
        raise HTTPException(status_code=403, detail=NOT_OWNER)
    return ctx


class ModelKeyRequest(BaseModel):
    provider: str
    key: str = Field(min_length=8, max_length=512, pattern=r"^[\x21-\x7e]+$")


async def _accepted(provider: str, key: str) -> bool:
    """Ask the provider for its models, which costs nothing. Only a clear refusal is a no."""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                f"{PROVIDERS[provider][1]}/models", headers={"Authorization": f"Bearer {key}"}
            )
    except httpx.HTTPError as exc:
        log.warning("model key check failed: %s", type(exc).__name__)
        return True
    return resp.status_code not in (400, 401, 403)


@router.put("/model-key", response_model=None)
@soft_endpoint
async def put_model_key(
    payload: ModelKeyRequest, request: Request, ctx: AuthContext = Depends(key_owner)
) -> Any:
    if payload.provider not in PROVIDERS:
        return error_response(422, "UNKNOWN_PROVIDER", "choose a provider from the list")
    if not settings.secret_key:
        return error_response(
            409, "NO_SECRET_KEY", "the operator of this server must set SECRET_KEY first"
        )
    if not await _accepted(payload.provider, payload.key):
        name = PROVIDERS[payload.provider][0]
        return error_response(422, "KEY_REFUSED", f"{name} did not accept this key.")
    await save_model_key(request.app.state.db, ctx.tenant_id, payload.provider, payload.key)
    return {"provider": payload.provider, "key_hint": payload.key[-4:]}


@router.delete("/model-key", status_code=204, response_model=None)
@soft_endpoint
async def delete_model_key(request: Request, ctx: AuthContext = Depends(key_owner)) -> Response:
    await request.app.state.db.execute("DELETE FROM model_keys WHERE tenant_id=$1", ctx.tenant_id)
    return Response(status_code=204)
