"""Tests for LLM client abstraction: retry, provider switching, fallback."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import httpx
import pytest

from dexora.server.engines.llm_client import (
    FallbackClient,
    GroqClient,
    create_client,
)


class TestFallbackClient:
    def test_not_available(self) -> None:
        client = FallbackClient()
        assert client.available is False

    @pytest.mark.asyncio
    async def test_generate_returns_empty(self) -> None:
        client = FallbackClient()
        result = await client.generate("test prompt")
        assert result == ""


class TestGroqClientRetry:
    @pytest.mark.asyncio
    async def test_retry_on_429(self) -> None:
        client = GroqClient()
        resp_429 = httpx.Response(429, request=httpx.Request("POST", "http://test"))
        resp_ok = httpx.Response(
            200,
            request=httpx.Request("POST", "http://test"),
            content=b'{"choices":[{"message":{"content":"ok"}}]}',
        )
        client._client = AsyncMock()
        client._client.post = AsyncMock(side_effect=[resp_429, resp_ok])

        with patch("dexora.server.engines.llm_client.asyncio.sleep", new_callable=AsyncMock):
            result = await client.generate("test")
        assert result == "ok"
        assert client._client.post.call_count == 2

    @pytest.mark.asyncio
    async def test_retry_on_timeout(self) -> None:
        client = GroqClient()
        resp_ok = httpx.Response(
            200,
            request=httpx.Request("POST", "http://test"),
            content=b'{"choices":[{"message":{"content":"ok"}}]}',
        )
        client._client = AsyncMock()
        client._client.post = AsyncMock(side_effect=[httpx.TimeoutException("timeout"), resp_ok])

        with patch("dexora.server.engines.llm_client.asyncio.sleep", new_callable=AsyncMock):
            result = await client.generate("test")
        assert result == "ok"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [400, 401, 403, 404, 413, 422])
    async def test_non_retryable_raises(self, status) -> None:
        client = GroqClient()
        resp_401 = httpx.Response(status, request=httpx.Request("POST", "http://test"))
        client._client = AsyncMock()
        client._client.post = AsyncMock(return_value=resp_401)

        with pytest.raises(httpx.HTTPStatusError):
            await client.generate("test")
        assert client._client.post.call_count == 1

    @pytest.mark.asyncio
    async def test_exhausted_retries_raises(self) -> None:
        client = GroqClient()
        resp_503 = httpx.Response(503, request=httpx.Request("POST", "http://test"))
        client._client = AsyncMock()
        client._client.post = AsyncMock(return_value=resp_503)

        with patch("dexora.server.engines.llm_client.asyncio.sleep", new_callable=AsyncMock):
            with pytest.raises(RuntimeError, match="retries exhausted"):
                await client.generate("test")
        assert client._client.post.call_count == 3

    async def test_connection_error_is_retried(self) -> None:
        client = GroqClient()
        client._client = AsyncMock()
        client._client.post = AsyncMock(side_effect=httpx.ConnectError("down"))
        sleep = "dexora.server.engines.llm_client.asyncio.sleep"
        with patch(sleep, new_callable=AsyncMock) as slept:
            with pytest.raises(httpx.ConnectError):
                await client.generate("test")
        assert client._client.post.call_count == 3
        assert slept.call_count == 2  # no pointless wait after the last attempt


class TestCreateClient:
    def test_fallback_provider(self) -> None:
        with patch("dexora.server.engines.llm_client.settings") as mock_s:
            mock_s.llm_provider = "fallback"
            mock_s.xai_llm_api_key = ""
            client = create_client()
        assert isinstance(client, FallbackClient)

    def test_groq_provider(self) -> None:
        with patch("dexora.server.engines.llm_client.settings") as mock_s:
            mock_s.llm_provider = "groq"
            mock_s.xai_llm_api_url = "http://test"
            mock_s.xai_llm_api_key = "key"
            mock_s.xai_llm_model = "model"
            mock_s.xai_llm_max_tokens = 100
            mock_s.xai_timeout_seconds = 10
            client = create_client()
        assert isinstance(client, GroqClient)

    def test_auto_detect_with_key(self) -> None:
        with patch("dexora.server.engines.llm_client.settings") as mock_s:
            mock_s.llm_provider = "auto"
            mock_s.xai_llm_api_key = "key"
            mock_s.xai_llm_api_url = "http://test"
            mock_s.xai_llm_model = "model"
            mock_s.xai_llm_max_tokens = 100
            mock_s.xai_timeout_seconds = 10
            client = create_client()
        assert isinstance(client, GroqClient)

    def test_auto_detect_without_key(self) -> None:
        with patch("dexora.server.engines.llm_client.settings") as mock_s:
            mock_s.llm_provider = "auto"
            mock_s.xai_llm_api_key = ""
            client = create_client()
        assert isinstance(client, FallbackClient)
