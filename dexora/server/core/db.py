"""Async PG pool with query timeout and batch operations."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import asyncpg

from dexora.server.core.config import Settings
from dexora.server.core.dsn import asyncpg_dsn

log = logging.getLogger(__name__)


class DatabaseUnavailable(Exception):
    """Raised when DB pool not connected and operation attempted."""


OUTAGE_ERRORS: tuple[type[Exception], ...] = (
    DatabaseUnavailable,
    OSError,  # includes TimeoutError and refused connections
    asyncpg.PostgresConnectionError,
    asyncpg.CannotConnectNowError,
    asyncpg.AdminShutdownError,
    asyncpg.CrashShutdownError,
    asyncpg.TooManyConnectionsError,
)


def is_outage(exc: Exception) -> bool:
    """The database is unreachable or overloaded, as opposed to a bug in a query."""
    if isinstance(exc, asyncpg.InterfaceError):
        return "clos" in str(exc)  # "connection is closed", "pool is closing"
    return isinstance(exc, OUTAGE_ERRORS)


class DatabasePool:
    __slots__ = ("_settings", "_pool")

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._pool: asyncpg.Pool | None = None

    @property
    def available(self) -> bool:
        return self._pool is not None

    @property
    def pool(self) -> asyncpg.Pool:
        if self._pool is None:
            raise DatabaseUnavailable("DB pool not connected")
        return self._pool

    async def connect(self, retries: int = 3, backoff: float = 1.0) -> bool:
        for attempt in range(retries + 1):
            try:
                self._pool = await asyncpg.create_pool(
                    asyncpg_dsn(self._settings.database_url),
                    min_size=self._settings.db_pool_min,
                    max_size=self._settings.db_pool_max,
                    command_timeout=self._settings.db_query_timeout,
                    # Neon's "-pooler" host is PgBouncer, which moves clients between sessions.
                    statement_cache_size=0 if "-pooler." in self._settings.database_url else 100,
                )
                log.info(
                    "db pool up (min=%d max=%d timeout=%.1fs)",
                    self._settings.db_pool_min,
                    self._settings.db_pool_max,
                    self._settings.db_query_timeout,
                )
                return True
            except Exception as exc:
                if attempt < retries:
                    wait = backoff * (2**attempt)
                    log.warning(
                        "db connect attempt %d/%d failed: %s (retry in %.1fs)",
                        attempt + 1,
                        retries + 1,
                        exc,
                        wait,
                    )
                    await asyncio.sleep(wait)
                else:
                    log.error("db connect failed after %d attempts: %s", retries + 1, exc)
        return False

    async def disconnect(self) -> None:
        if self._pool:
            log.info("db pool closing")
            await self._pool.close()
            self._pool = None

    async def execute(self, query: str, *args: Any) -> str:
        return await self.pool.execute(query, *args)

    async def fetch(self, query: str, *args: Any) -> list[asyncpg.Record]:
        return await self.pool.fetch(query, *args)

    async def fetchrow(self, query: str, *args: Any) -> asyncpg.Record | None:
        return await self.pool.fetchrow(query, *args)

    async def fetchval(self, query: str, *args: Any) -> Any:
        return await self.pool.fetchval(query, *args)

    async def executemany(self, query: str, args: list[tuple]) -> None:
        async with self.pool.acquire() as conn:
            await conn.executemany(query, args)

    async def health_check(self) -> bool:
        if not self.available:
            return False
        try:
            return await self.fetchval("SELECT 1") == 1
        except Exception:
            return False

    def pool_stats(self) -> dict[str, int] | None:
        """Connection pool occupancy, for the operator."""
        if not self.available:
            return None
        return {
            "size": self.pool.get_size(),
            "min_size": self.pool.get_min_size(),
            "max_size": self.pool.get_max_size(),
            "idle": self.pool.get_idle_size(),
        }
