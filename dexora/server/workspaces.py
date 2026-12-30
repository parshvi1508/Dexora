"""Who may work in a workspace. Its owner invites people with a link and gives them a role.

owner:  everything, including people, the model key and deleting the workspace
member: runs, explanations, tests and keys
viewer: reads only
"""

from __future__ import annotations

import secrets
from uuid import UUID

from dexora.server.core.auth import hash_api_key
from dexora.server.core.db import DatabasePool

INVITE_DAYS = 7
MAX_PEOPLE = 20  # members and open invites together


async def people(db: DatabasePool, tenant_id: str) -> list[dict]:
    rows = await db.fetch(
        """SELECT u.id, u.login, m.role, m.joined_at FROM workspace_members m
           JOIN users u ON u.id=m.user_id WHERE m.tenant_id=$1 ORDER BY m.joined_at, u.login""",
        tenant_id,
    )
    return [dict(r) for r in rows]


async def invites(db: DatabasePool, tenant_id: str) -> list[dict]:
    rows = await db.fetch(
        """SELECT id, role, expires_at FROM workspace_invites
           WHERE tenant_id=$1 AND expires_at > now() ORDER BY created_at""",
        tenant_id,
    )
    return [dict(r) for r in rows]


async def of_user(db: DatabasePool, user_id: UUID) -> list[dict]:
    """The workspaces that a person can open. Their own comes first."""
    rows = await db.fetch(
        """SELECT m.tenant_id, m.role, o.login AS owner FROM workspace_members m
           LEFT JOIN users o ON o.tenant_id=m.tenant_id
           WHERE m.user_id=$1 ORDER BY m.role='owner' DESC, m.joined_at""",
        user_id,
    )
    return [dict(r) for r in rows]


async def invite(db: DatabasePool, tenant_id: str, role: str) -> str | None:
    """The secret of a new invite, or None when the workspace is full."""
    token = secrets.token_urlsafe(32)
    async with db.pool.acquire() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", f"people:{tenant_id}")
        await conn.execute("DELETE FROM workspace_invites WHERE expires_at <= now()")
        count = await conn.fetchval(
            """SELECT (SELECT count(*) FROM workspace_members WHERE tenant_id=$1)
                    + (SELECT count(*) FROM workspace_invites WHERE tenant_id=$1)""",
            tenant_id,
        )
        if count >= MAX_PEOPLE:
            return None
        await conn.execute(
            """INSERT INTO workspace_invites (tenant_id, role, token_hash, expires_at)
               VALUES ($1, $2, $3, now() + $4 * interval '1 day')""",
            tenant_id,
            role,
            hash_api_key(token),
            INVITE_DAYS,
        )
    return token


async def join(db: DatabasePool, user_id: UUID, token: str) -> str | None:
    """The workspace of this invite, which the user can now open. None when it is not valid."""
    async with db.pool.acquire() as conn, conn.transaction():
        found = await conn.fetchrow(
            """SELECT id, tenant_id, role FROM workspace_invites
               WHERE token_hash=$1 AND expires_at > now() FOR UPDATE""",
            hash_api_key(token),
        )
        if found is None:
            return None
        joined = await conn.fetchval(
            """INSERT INTO workspace_members (tenant_id, user_id, role) VALUES ($1, $2, $3)
               ON CONFLICT DO NOTHING RETURNING 1""",
            found["tenant_id"],
            user_id,
            found["role"],
        )
        if joined:  # someone who is in already leaves the invite for the person it was meant for
            await conn.execute("DELETE FROM workspace_invites WHERE id=$1", found["id"])
    return found["tenant_id"]


async def set_role(db: DatabasePool, tenant_id: str, user_id: UUID, role: str) -> bool:
    return bool(
        await db.fetchval(
            """UPDATE workspace_members SET role=$3
               WHERE tenant_id=$1 AND user_id=$2 AND role<>'owner' RETURNING 1""",
            tenant_id,
            user_id,
            role,
        )
    )


async def remove(db: DatabasePool, tenant_id: str, user_id: UUID) -> bool:
    """End a membership. The owner stays: a workspace without one could not be managed."""
    return bool(
        await db.fetchval(
            """DELETE FROM workspace_members
               WHERE tenant_id=$1 AND user_id=$2 AND role<>'owner' RETURNING 1""",
            tenant_id,
            user_id,
        )
    )


async def explains_failures(db: DatabasePool, tenant_id: str) -> bool:
    return bool(
        await db.fetchval(
            "SELECT explain_failures FROM workspace_settings WHERE tenant_id=$1", tenant_id
        )
    )


async def set_explain_failures(db: DatabasePool, tenant_id: str, on: bool) -> None:
    await db.execute(
        """INSERT INTO workspace_settings (tenant_id, explain_failures) VALUES ($1, $2)
           ON CONFLICT (tenant_id) DO UPDATE SET explain_failures=EXCLUDED.explain_failures""",
        tenant_id,
        on,
    )
