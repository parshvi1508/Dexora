"""The chat client: what it repeats, and what it gives up on at once."""

from __future__ import annotations

from unittest.mock import AsyncMock

import httpx
import pytest

from dexora.server.engines import llm_client
from dexora.server.engines.llm_client import ChatError, GroqClient

OK = httpx.Response(
    200, json={"choices": [{"message": {"content": "ok"}}], "usage": {"total_tokens": 7}}
)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(llm_client, "BASE_BACKOFF", 0.0001)

    def make(*answers) -> GroqClient:
        client = GroqClient("http://test", "key")
        client._client = AsyncMock()
        client._client.post = AsyncMock(side_effect=answers)
        return client

    return make


@pytest.mark.parametrize(
    "first", [httpx.Response(429), httpx.Response(503), httpx.ReadTimeout("slow")]
)
async def test_a_passing_problem_is_retried(client, first) -> None:
    c = client(first, OK)
    answer = await c.chat("m", [], [], {})
    assert (answer["content"], answer["usage"]) == ("ok", {"total_tokens": 7})
    assert answer["seconds"] >= 0
    assert c._client.post.call_count == 2


@pytest.mark.parametrize("status", [400, 401, 403, 404, 413, 422])
async def test_a_refusal_is_not_retried(client, status) -> None:
    c = client(httpx.Response(status, json={"error": {"message": "no"}}))
    with pytest.raises(ChatError) as exc:
        await c.chat("m", [], [], {})
    assert exc.value.fatal
    assert c._client.post.call_count == 1


async def test_it_gives_up_after_some_time(client) -> None:
    c = client(*[httpx.ConnectError("down")] * llm_client.CHAT_RETRIES)
    with pytest.raises(ChatError, match="ConnectError") as exc:
        await c.chat("m", [], [], {})
    assert not exc.value.fatal
    assert c._client.post.call_count == llm_client.CHAT_RETRIES
