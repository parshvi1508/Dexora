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
    await db.execute("UPDATE api_keys SET last_used_at=now() WHERE id=$1", row["id"])
    return {"id": row["id"], "scope": row["scope"], "key_hash": row["key_hash"]}


async def verify_api_key(
    request: Request, api_key: str | None = Security(_api_key_header),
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

    return record["scope"]


def require_scope(*allowed: str):
    async def _check(scope: str = Depends(verify_api_key)) -> str:
        if scope not in allowed:
            raise HTTPException(status_code=403, detail=f"scope '{scope}' not permitted")
        return scope
    return _check


require_ingest = require_scope("ingest", "admin")
require_admin = require_scope("admin")
