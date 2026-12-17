"""Tests for trace emitters."""

import pytest
from unittest.mock import AsyncMock, patch

from dexora.sdk.emitter import HttpEmitter, RedisEmitter


class TestHttpEmitter:
    @pytest.mark.asyncio
    async def test_emit_success(self) -> None:
        emitter = HttpEmitter(endpoint="http://localhost:8000")
        mock_resp = AsyncMock()
        mock_resp.status_code = 201

        mock_client = AsyncMock()
        mock_client.post.return_value = mock_resp
        emitter._client = mock_client

        result = await emitter.emit({"id": "test"})
        assert result is True
        mock_client.post.assert_called_once()

    @pytest.mark.asyncio
    async def test_emit_failure(self) -> None:
        emitter = HttpEmitter(endpoint="http://localhost:8000")
        mock_client = AsyncMock()
        mock_client.post.side_effect = ConnectionError("refused")
        emitter._client = mock_client

        result = await emitter.emit({"id": "test"})
        assert result is False

    @pytest.mark.asyncio
    async def test_emit_batch(self) -> None:
        emitter = HttpEmitter(endpoint="http://localhost:8000")
        mock_resp = AsyncMock()
        mock_resp.status_code = 201
        mock_client = AsyncMock()
        mock_client.post.return_value = mock_resp
        emitter._client = mock_client

        sent = await emitter.emit_batch([{"id": "1"}, {"id": "2"}])
        assert sent == 2

    @pytest.mark.asyncio
    async def test_close(self) -> None:
        emitter = HttpEmitter(endpoint="http://localhost:8000")
        mock_client = AsyncMock()
        emitter._client = mock_client
        await emitter.close()
        mock_client.aclose.assert_called_once()
        assert emitter._client is None


class TestRedisEmitter:
    @pytest.mark.asyncio
    async def test_emit_success(self) -> None:
        emitter = RedisEmitter(redis_url="redis://localhost:6379")
        mock_client = AsyncMock()
        emitter._client = mock_client

        result = await emitter.emit({"id": "test"})
        assert result is True
        mock_client.publish.assert_called_once()

    @pytest.mark.asyncio
    async def test_emit_failure(self) -> None:
        emitter = RedisEmitter(redis_url="redis://localhost:6379")
        mock_client = AsyncMock()
        mock_client.publish.side_effect = ConnectionError("refused")
        emitter._client = mock_client

        result = await emitter.emit({"id": "test"})
        assert result is False
