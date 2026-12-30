"""Shared test database rules. These suites delete every row, so never guess the database."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit

import asyncpg
import pytest

TEST_DB_ENV = "DEXORA_TEST_DATABASE_URL"
MIGRATIONS = Path(__file__).parent.parent / "migrations"


def test_database_url() -> str:
    url = os.getenv(TEST_DB_ENV)
    if not url:
        pytest.skip(f"set {TEST_DB_ENV} to a disposable database whose name contains 'test'")
    if "test" not in urlsplit(url).path:
        pytest.exit(f"{TEST_DB_ENV} must name a database containing 'test'; its rows are deleted")
    return url


test_database_url.__test__ = False  # type: ignore[attr-defined]


async def migrate_and_clean(url: str) -> None:
    from migrations.migrate import run_migrations

    await run_migrations(url)
    conn = await asyncpg.connect(url)
    try:
        await conn.execute(
            "TRUNCATE traces, api_keys, drift_alerts, drift_baselines, users, model_keys,"
            " daily_usage, decision_tests, demo_recording,"
            " workspace_invites, workspace_settings CASCADE"
        )
    finally:
        await conn.close()
