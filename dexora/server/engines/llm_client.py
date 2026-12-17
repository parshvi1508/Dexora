"""LLM client abstraction with provider switching and retry.

Supports: Groq (free tier), fallback (no API).
Provider selected via LLM_PROVIDER env var.
Retry with exponential backoff on transient errors (429, 500, 502, 503).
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
            try:
                resp = await self._client.post(
                    self._url, headers=self._headers, json=payload
                )
                if resp.status_code in RETRYABLE_STATUS:
                    wait = BASE_BACKOFF * (2**attempt)
                    log.warning(
                        "LLM %d on attempt %d, retry in %.1fs",
                        resp.status_code, attempt + 1, wait,
                    )
                    await asyncio.sleep(wait)
                    continue
                resp.raise_for_status()
                data = orjson.loads(resp.content)
                return data["choices"][0]["message"]["content"]
            except httpx.TimeoutException as exc:
                last_exc = exc
                wait = BASE_BACKOFF * (2**attempt)
                log.warning("LLM timeout attempt %d, retry in %.1fs", attempt + 1, wait)
                await asyncio.sleep(wait)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in RETRYABLE_STATUS:
                    last_exc = exc
                    wait = BASE_BACKOFF * (2**attempt)
                    await asyncio.sleep(wait)
                    continue
                raise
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
