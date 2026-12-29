"""Chaos fixtures: tests break app.state.db or app.state.redis on purpose."""

import pytest_asyncio

from tests.service_fixtures import app, client, needs_redis  # noqa: F401


@pytest_asyncio.fixture
async def app_client(app, client) -> tuple:  # noqa: F811
    return client, app
