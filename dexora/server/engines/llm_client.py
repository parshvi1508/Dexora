"""LLM client abstraction with provider switching and retry.

Supports: Groq (free tier), fallback (no API).
Provider selected via LLM_PROVIDER env var.
Retry with exponential backoff on timeouts, connection errors, 429 and 5xx.
Other 4xx responses raise at once: repeating a bad request cannot fix it.
"""

from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod

import httpx
import orjson

from dexora.server.core.config import settings

log = logging.getLogger(__name__)

RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MAX_RETRIES = 3
BASE_BACKOFF = 1.0


class BaseLLMClient(ABC):
    @property
    @abstractmethod
    def available(self) -> bool: ...

    @abstractmethod
    async def generate(self, prompt: str) -> str: ...

    async def close(self) -> None:
        pass


class GroqClient(BaseLLMClient):
    __slots__ = ("_client", "_url", "_model", "_max_tokens", "_headers")

    def __init__(self) -> None:
        self._url = settings.xai_llm_api_url
        self._model = settings.xai_llm_model
        self._max_tokens = settings.xai_llm_max_tokens
        self._headers = {
            "Authorization": f"Bearer {settings.xai_llm_api_key}",
            "Content-Type": "application/json",
        }
        self._client = httpx.AsyncClient(timeout=settings.xai_timeout_seconds)

    @property
    def available(self) -> bool:
        return bool(settings.xai_llm_api_key)

    async def generate(self, prompt: str) -> str:
        payload = {
            "model": self._model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": self._max_tokens,
            "temperature": 0.0,
        }
        last_exc: Exception | None = None
        for attempt in range(MAX_RETRIES):
            if attempt:
                await asyncio.sleep(BASE_BACKOFF * 2 ** (attempt - 1))
            try:
                resp = await self._client.post(self._url, headers=self._headers, json=payload)
            except httpx.TransportError as exc:
                last_exc = exc
                log.warning("LLM %s on attempt %d", type(exc).__name__, attempt + 1)
                continue
            if resp.status_code in RETRYABLE_STATUS:
                last_exc = None
                log.warning("LLM %d on attempt %d", resp.status_code, attempt + 1)
                continue
            resp.raise_for_status()
            return orjson.loads(resp.content)["choices"][0]["message"]["content"]
        raise last_exc or RuntimeError("LLM retries exhausted")

    async def close(self) -> None:
        await self._client.aclose()


class FallbackClient(BaseLLMClient):
    @property
    def available(self) -> bool:
        return False

    async def generate(self, prompt: str) -> str:
        return ""


def create_client() -> BaseLLMClient:
    provider = settings.llm_provider.lower()
    if provider == "groq":
        return GroqClient()
    if provider == "fallback":
        return FallbackClient()
    if settings.xai_llm_api_key:
        return GroqClient()
    return FallbackClient()
