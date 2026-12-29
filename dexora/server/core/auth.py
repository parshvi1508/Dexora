"""API key authentication. SHA256 hashed keys, scoped access, constant-time comparison."""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets

from fastapi import Depends, HTTPException, Request, Security
from fastapi.security import APIKeyHeader

from dexora.server.core.db import DatabasePool

log = logging.getLogger(__name__)

_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_api_key() -> str:
    return f"dxr_{secrets.token_urlsafe(32)}"


async def _resolve_key(db: DatabasePool, key_hash: str) -> dict | None:
    row = await db.fetchrow(
        "SELECT id, scope, key_hash FROM api_keys WHERE key_hash=$1 AND revoked_at IS NULL",
        key_hash,
    )
    if not row:
        return None
    await db.execute(
        """UPDATE api_keys SET last_used_at=now()
           WHERE id=$1 AND (last_used_at IS NULL OR last_used_at < now() - interval '1 minute')""",
        row["id"],
    )
    return {"id": row["id"], "scope": row["scope"], "key_hash": row["key_hash"]}


async def verify_api_key(
    request: Request,
    api_key: str | None = Security(_api_key_header),
) -> str:
    if api_key is None:
        raise HTTPException(status_code=401, detail="missing X-API-Key header")

    if api_key and not api_key.startswith("dxr_"):
        raise HTTPException(status_code=401, detail="invalid API key format")

    db: DatabasePool = request.app.state.db
    key_hash = hash_api_key(api_key)

    record = await _resolve_key(db, key_hash)
    if record is None:
        raise HTTPException(status_code=401, detail="invalid API key")

    if not hmac.compare_digest(record["key_hash"], key_hash):
        raise HTTPException(status_code=401, detail="invalid API key")

    request.state.api_key_id = record["id"]
    return record["scope"]


def require_scope(*allowed: str):
    async def _check(scope: str = Depends(verify_api_key)) -> str:
        if scope not in allowed:
            raise HTTPException(status_code=403, detail=f"scope '{scope}' not permitted")
        return scope

    return _check


async def create_api_key(
    db: DatabasePool,
    scope: str,
    name: str,
    raw_key: str | None = None,
) -> str:
    """Store a hashed key and return the raw key. Raw key is never persisted."""
    if scope not in ("ingest", "admin"):
        raise ValueError(f"invalid scope {scope!r}")
    raw = raw_key or generate_api_key()
    if not raw.startswith("dxr_"):
        raise ValueError("API keys must start with 'dxr_'")
    await db.execute(
        """INSERT INTO api_keys (key_hash, scope, name) VALUES ($1, $2, $3)
           ON CONFLICT (key_hash) DO NOTHING""",
        hash_api_key(raw),
        scope,
        name,
    )
    return raw


async def ensure_bootstrap_key(db: DatabasePool, raw_key: str) -> bool:
    """Idempotently register DEXORA_ADMIN_KEY so a fresh deploy is reachable."""
    if not raw_key:
        return False
    try:
        await create_api_key(db, "admin", "bootstrap", raw_key)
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
