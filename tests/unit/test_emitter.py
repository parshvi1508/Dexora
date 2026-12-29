"""Tests for trace emitters."""

from unittest.mock import AsyncMock

import httpx
import pytest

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


class TestBlockingSend:
    @pytest.mark.parametrize(
        ("status", "ok", "retryable"),
        [
            (201, True, True),
            (307, False, False),
            (400, False, False),
            (401, False, False),
            (408, False, True),
            (413, False, False),
            (422, False, False),
            (429, False, True),
            (500, False, True),
            (503, False, True),
        ],
    )
    def test_status(self, status: int, ok: bool, retryable: bool) -> None:
        body = {"error": {"code": "X", "message": "told you"}}
        emitter = HttpEmitter(endpoint="http://x")
        emitter._sync_client = httpx.Client(
            transport=httpx.MockTransport(lambda r: httpx.Response(status, json=body))
        )
        result = emitter.send({"id": "1"})
        assert (result.ok, result.status) == (ok, status)
        if not ok:
            assert result.retryable is retryable
        if status == 422:
            assert result.reason == "told you"

    def test_network_error_is_retryable(self) -> None:
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        emitter = HttpEmitter(endpoint="http://x")
        emitter._sync_client = httpx.Client(transport=httpx.MockTransport(refuse))
        result = emitter.send({"id": "1"})
        assert not result.ok and result.retryable and "refused" in result.reason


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
