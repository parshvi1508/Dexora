"""Admin CLI: `dexora create-key|list-keys|revoke-key` (or `python -m dexora.server.cli`)."""

from __future__ import annotations

import argparse
import asyncio
import sys
from uuid import UUID

from dexora.server.core.auth import create_api_key
from dexora.server.core.config import settings
from dexora.server.core.db import DatabasePool


async def _create_key(scope: str, name: str) -> int:
    db = DatabasePool(settings)
    if not await db.connect(retries=0):
        print("error: cannot connect to DATABASE_URL", file=sys.stderr)
        return 1
    try:
        raw = await create_api_key(db, scope, name)
    finally:
        await db.disconnect()
    print(raw)
    print(f"created {scope} key '{name}'. Store it now: it is not shown again.", file=sys.stderr)
    return 0


async def _list_keys() -> int:
    db = DatabasePool(settings)
    if not await db.connect(retries=0):
        print("error: cannot connect to DATABASE_URL", file=sys.stderr)
        return 1
    try:
        rows = await db.fetch(
            "SELECT id, scope, name, last_used_at, revoked_at FROM api_keys ORDER BY created_at"
        )
    finally:
        await db.disconnect()
    for r in rows:
        used = f"{r['last_used_at']:%Y-%m-%d}" if r["last_used_at"] else "never"
        state = "revoked" if r["revoked_at"] else "active"
        print(f"{r['id']}  {r['scope']:<6}  {state:<7}  last used {used:<10}  {r['name']}")
    return 0


async def _revoke_key(key_id: UUID) -> int:
    db = DatabasePool(settings)
    if not await db.connect(retries=0):
        print("error: cannot connect to DATABASE_URL", file=sys.stderr)
        return 1
    try:
        name = await db.fetchval(
            """UPDATE api_keys SET revoked_at=now()
               WHERE id=$1 AND revoked_at IS NULL RETURNING name""",
            key_id,
        )
    finally:
        await db.disconnect()
    if name is None:
        print("error: no active key with that id", file=sys.stderr)
        return 1
    print(f"revoked key '{name}'")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dexora")
    sub = parser.add_subparsers(dest="cmd", required=True)
    ck = sub.add_parser("create-key", help="create an API key")
    ck.add_argument("--scope", choices=["ingest", "admin"], default="ingest")
    ck.add_argument("--name", required=True)
    sub.add_parser("list-keys", help="list API keys (never shows the key itself)")
    rk = sub.add_parser("revoke-key", help="revoke an API key by id")
    rk.add_argument("id", type=UUID)
    args = parser.parse_args(argv)
    if args.cmd == "create-key":
        return asyncio.run(_create_key(args.scope, args.name))
    if args.cmd == "list-keys":
        return asyncio.run(_list_keys())
    return asyncio.run(_revoke_key(args.id))


if __name__ == "__main__":
    sys.exit(main())
