"""API key authentication. SHA256 hashed keys, scoped access, one tenant per key."""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
from dataclasses import dataclass
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import Depends, HTTPException, Request, Security
from fastapi.security import APIKeyHeader
from starlette.datastructures import Headers

from dexora.server.core.config import settings
from dexora.server.core.db import DatabasePool

log = logging.getLogger(__name__)

DEFAULT_TENANT = "default"
TENANT_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
BOOTSTRAP_NAME = "bootstrap"
SESSION_COOKIE = "dexora_session"
# Workspaces that people made themselves by signing in or by trying the demo.
SIGNUP_TENANT = re.compile(r"gh-[0-9]+|guest-[0-9a-f]{24}")

_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_api_key() -> str:
    return f"dxr_{secrets.token_urlsafe(32)}"


@dataclass(slots=True, frozen=True)
class AuthContext:
    """Who is calling: the key, what it may do and which tenant's data it may touch.

    The role limits an admin key inside its tenant: owner, member or viewer."""

    scope: str
    tenant_id: str
    key_id: UUID
    role: str = "owner"
    user_id: UUID | None = None  # the person, when they signed in or made this key for themselves

    @property
    def is_operator(self) -> bool:
        """Admin keys of the default tenant run the server. Others only see their own data."""
        return self.scope == "admin" and self.tenant_id == DEFAULT_TENANT

    @property
    def is_guest(self) -> bool:
        return self.tenant_id.startswith("guest-") and is_signup(self.tenant_id)


def is_signup(tenant_id: str) -> bool:
    """A workspace of a stranger: it has limits and never uses the server's model keys."""
    return bool(SIGNUP_TENANT.fullmatch(tenant_id))


async def authenticate(db: DatabasePool, raw_key: str) -> AuthContext | None:
    """The context of an active key, or None. Shared by HTTP requests and the WebSocket."""
    if not raw_key.startswith("dxr_"):
        return None
    row = await db.fetchrow(
        """SELECT k.id, k.scope, k.tenant_id, k.is_session, k.user_id, m.role
           FROM api_keys k LEFT JOIN workspace_members m
             ON m.tenant_id=k.tenant_id AND m.user_id=k.user_id
           WHERE k.key_hash=$1 AND k.revoked_at IS NULL
             AND (k.expires_at IS NULL OR k.expires_at > now())
             AND (k.user_id IS NULL OR m.role IS NOT NULL)""",
        hash_api_key(raw_key),
    )
    if not row:
        return None
    await db.execute(
        """UPDATE api_keys SET last_used_at=now()
           WHERE id=$1 AND (last_used_at IS NULL OR last_used_at < now() - interval '1 minute')""",
        row["id"],
    )
    # A key without a person has no say over the people of a workspace that somebody owns.
    owned = is_signup(row["tenant_id"]) and not row["is_session"]
    role = row["role"] or ("member" if owned else "owner")
    return AuthContext(row["scope"], row["tenant_id"], row["id"], role, row["user_id"])


def same_site(headers: Headers) -> bool:
    """Whether a request that carries the session cookie was sent by our own page."""
    origin = headers.get("origin")
    if origin is None:  # not a browser, or a plain navigation, which only reads
        return True
    allowed = [o.strip() for o in settings.cors_origins.split(",")]
    return urlsplit(origin).netloc == headers.get("host") or origin in allowed


READING = {"GET", "HEAD"}
VIEWER = "Viewers can read, but not change or run this."
NOT_OWNER = "Only the owner of this workspace can do this."


async def identify(
    request: Request,
    api_key: str | None = Security(_api_key_header),
) -> AuthContext:
    """Who is calling, whatever they may do."""
    if not api_key:
        api_key = request.cookies.get(SESSION_COOKIE)
        if api_key and not same_site(request.headers):
            raise HTTPException(status_code=403, detail="request from another site")
    if not api_key:
        raise HTTPException(status_code=401, detail="missing X-API-Key header")
    ctx = await authenticate(request.app.state.db, api_key)
    if ctx is None:
        raise HTTPException(status_code=401, detail="invalid API key")
    request.state.key_accepted = True  # the rate limiter gives this key its own budget
    return ctx


async def verify_api_key(request: Request, ctx: AuthContext = Depends(identify)) -> AuthContext:
    """The caller, who may do this unless they only look on."""
    if ctx.role == "viewer" and request.method not in READING:
        raise HTTPException(status_code=403, detail=VIEWER)
    return ctx


def require_scope(*allowed: str):
    async def _check(ctx: AuthContext = Depends(verify_api_key)) -> AuthContext:
        if ctx.scope not in allowed:
            raise HTTPException(status_code=403, detail=f"scope '{ctx.scope}' not permitted")
        return ctx

    return _check


async def create_api_key(
    db: DatabasePool,
    scope: str,
    name: str,
    raw_key: str | None = None,
    tenant_id: str = DEFAULT_TENANT,
    user_id: UUID | None = None,
) -> str:
    """Store a hashed key and return the raw key. Raw key is never persisted."""
    if scope not in ("ingest", "admin"):
        raise ValueError(f"invalid scope {scope!r}")
    if not TENANT_ID.fullmatch(tenant_id):
        raise ValueError("a tenant is 1-64 characters: a-z, 0-9, '-' and '_'")
    raw = raw_key or generate_api_key()
    if not raw.startswith("dxr_"):
        raise ValueError("API keys must start with 'dxr_'")
    await db.execute(
        """INSERT INTO api_keys (key_hash, scope, name, tenant_id, user_id)
           VALUES ($1, $2, $3, $4, $5) ON CONFLICT (key_hash) DO NOTHING""",
        hash_api_key(raw),
        scope,
        name,
        tenant_id,
        user_id,
    )
    return raw


async def create_session(
    db: DatabasePool, tenant_id: str, hours: int, user_id: UUID | None = None
) -> str:
    """A key for one browser. It has admin scope in its tenant and expires."""
    raw = generate_api_key()
    await db.execute(
        """INSERT INTO api_keys
             (key_hash, scope, name, tenant_id, is_session, expires_at, user_id)
           VALUES ($1, 'admin', 'browser session', $2, TRUE,
                   now() + $3 * interval '1 hour', $4)""",
        hash_api_key(raw),
        tenant_id,
        hours,
        user_id,
    )
    return raw


async def list_api_keys(db: DatabasePool, tenant_id: str | None = None) -> list:
    """Keys without their secret, of one tenant or of all. Browser sessions are not listed."""
    return await db.fetch(
        """SELECT id, name, scope, tenant_id, created_at, last_used_at, revoked_at
           FROM api_keys WHERE NOT is_session AND ($1::text IS NULL OR tenant_id=$1)
           ORDER BY revoked_at IS NOT NULL, tenant_id, created_at""",
        tenant_id,
    )


async def revoke_api_key(
    db: DatabasePool, key_id: UUID, tenant_id: str | None = None
) -> str | None:
    """Revoke an active key and return its name. With a tenant, only a key of that tenant.

    The bootstrap key is replaced by changing DEXORA_ADMIN_KEY: revoked here, it would lock out
    the operator at the next start.
    """
    return await db.fetchval(
        """UPDATE api_keys SET revoked_at=now()
           WHERE id=$1 AND revoked_at IS NULL AND ($2::text IS NULL OR tenant_id=$2)
             AND NOT (name=$3 AND tenant_id=$4)
           RETURNING name""",
        key_id,
        tenant_id,
        BOOTSTRAP_NAME,
        DEFAULT_TENANT,
    )


async def ensure_bootstrap_key(db: DatabasePool, raw_key: str) -> bool:
    """Register DEXORA_ADMIN_KEY, and revoke the one it replaces when the setting changed."""
    if not raw_key:
        return False
    try:
        await create_api_key(db, "admin", BOOTSTRAP_NAME, raw_key)
        if not await db.fetchval(
            "SELECT revoked_at IS NULL FROM api_keys WHERE key_hash=$1", hash_api_key(raw_key)
        ):
            log.error("DEXORA_ADMIN_KEY was revoked earlier; set a new key")
            return False
        await db.execute(
            """UPDATE api_keys SET revoked_at=now()
               WHERE name=$1 AND scope='admin' AND tenant_id=$2 AND key_hash<>$3
                 AND revoked_at IS NULL""",
            BOOTSTRAP_NAME,
            DEFAULT_TENANT,
            hash_api_key(raw_key),
        )
    except ValueError as exc:
        log.error("DEXORA_ADMIN_KEY rejected: %s", exc)
        return False
    except Exception as exc:
        log.error("bootstrap admin key failed (migrations applied?): %s", exc)
        return False
    log.info("bootstrap admin key registered")
    return True


require_ingest = require_scope("ingest", "admin")
require_admin = require_scope("admin")


async def require_operator(ctx: AuthContext = Depends(verify_api_key)) -> AuthContext:
    """For data about the whole server, which no tenant may see."""
    if not ctx.is_operator:
        raise HTTPException(status_code=403, detail="only the server operator may do this")
    return ctx


async def require_member(ctx: AuthContext = Depends(require_admin)) -> AuthContext:
    """For what a guest of the demo may not do."""
    if ctx.is_guest:
        raise HTTPException(status_code=403, detail="Sign in with GitHub to do this.")
    return ctx


async def require_owner(ctx: AuthContext = Depends(require_member)) -> AuthContext:
    """For people, money and deleting the workspace."""
    if ctx.role != "owner":
        raise HTTPException(status_code=403, detail=NOT_OWNER)
    return ctx


async def require_person(ctx: AuthContext = Depends(identify)) -> AuthContext:
    """For what people do for themselves in any role, such as leaving a workspace."""
    if ctx.scope != "admin" or ctx.user_id is None:
        raise HTTPException(status_code=403, detail="Sign in with GitHub to do this.")
    return ctx
