"""Upstash shows the address and the password apart. Both ways of entering them must work."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from redis.exceptions import AuthenticationError

from dexora.server.core.config import Settings
from dexora.server.core.redis import RedisClient


@pytest.mark.parametrize(("password", "connects"), [("secret", True), ("", False)])
async def test_the_separate_password_is_used_when_the_server_asks(password, connects) -> None:
    used = []

    def from_url(url: str, **options) -> AsyncMock:
        used.append(options.get("password"))
        client = AsyncMock()
        if options.get("password") != "secret":
            client.ping.side_effect = AuthenticationError("Authentication required.")
        return client

    settings = Settings(redis_url="rediss://x.example:6379", redis_password=password)
    with patch("dexora.server.core.redis.aioredis.from_url", from_url):
        assert await RedisClient(settings).connect(retries=0) is connects
    assert used == ([None, "secret"] if connects else [None])
