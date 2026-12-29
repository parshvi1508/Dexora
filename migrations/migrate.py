"""Simple SQL migration runner. Applies .sql files in sorted order."""

import asyncio
import sys
from pathlib import Path

import asyncpg

from dexora.server.core.config import settings
from dexora.server.core.dsn import asyncpg_dsn

MIGRATIONS_DIR = Path(__file__).parent
TRACKING_TABLE = "_migrations"
MIGRATION_LOCK_ID = 7_243_001


async def ensure_tracking_table(conn: asyncpg.Connection) -> None:
    await conn.execute(f"""
        CREATE TABLE IF NOT EXISTS {TRACKING_TABLE} (
            name TEXT PRIMARY KEY,
            applied_at TIMESTAMPTZ DEFAULT now()
        )
    """)


async def get_applied(conn: asyncpg.Connection) -> set[str]:
    rows = await conn.fetch(f"SELECT name FROM {TRACKING_TABLE}")
    return {row["name"] for row in rows}


async def run_migrations(database_url: str) -> None:
    # The advisory lock needs one session, which Neon's "-pooler" host does not give.
    conn = await asyncpg.connect(asyncpg_dsn(database_url).replace("-pooler.", ".", 1))
    try:
        # Serialize concurrent boots (e.g. two replicas starting at once).
        await conn.execute("SELECT pg_advisory_lock($1)", MIGRATION_LOCK_ID)
        await ensure_tracking_table(conn)
        applied = await get_applied(conn)

        sql_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
        for sql_file in sql_files:
            if sql_file.name in applied:
                print(f"  skip: {sql_file.name}")
                continue

            sql = sql_file.read_text(encoding="utf-8")
            async with conn.transaction():
                await conn.execute(sql)
                await conn.execute(
                    f"INSERT INTO {TRACKING_TABLE} (name) VALUES ($1)",
                    sql_file.name,
                )
            print(f"  applied: {sql_file.name}")

        print("migrations complete")
    finally:
        await conn.close()


if __name__ == "__main__":
    # The same settings as the server, so a DATABASE_URL in .env counts here too.
    asyncio.run(run_migrations(sys.argv[1] if len(sys.argv) > 1 else settings.database_url))
