"""LLM client abstraction with provider switching and retry.

Supports: Groq (free tier), fallback (no API).
Provider selected via LLM_PROVIDER env var.
Retry with exponential backoff on timeouts, connection errors, 429 and 5xx.
Other 4xx responses raise at once: repeating a bad request cannot fix it.
"""

from __future__ import annotations

import asyncio
import logging
import time
from abc import ABC, abstractmethod

import httpx
import orjson

from dexora.server.core.config import settings

log = logging.getLogger(__name__)

RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MAX_RETRIES = 3
BASE_BACKOFF = 1.0
CHAT_RETRIES = 8
MAX_WAIT = 60.0  # a longer rate limit is reported instead of waited for


class ChatError(Exception):
    """A chat call failed. `fatal` means that repeating it cannot help.

    `wait` is the number of seconds a rate limit lasts, when that is too long to wait for."""

    def __init__(self, message: str, fatal: bool = False, wait: float = 0.0) -> None:
        super().__init__(message)
        self.fatal, self.wait = fatal, wait


class BaseLLMClient(ABC):
    @property
    @abstractmethod
    def available(self) -> bool: ...

    @abstractmethod
    async def generate(self, prompt: str) -> str: ...

    async def close(self) -> None:
        pass


class GroqClient(BaseLLMClient):
    """Any OpenAI-compatible endpoint: the server's own, or a provider with someone's key."""

    __slots__ = (
        "_client", "_url", "_key", "_model", "_max_tokens", "_headers", "_resume_at",
        "_no_temperature",
    )  # fmt: skip

    def __init__(self, url: str = "", key: str = "") -> None:
        self._url = url or settings.xai_llm_api_url
        self._key = key
        self._no_temperature = False
        self._resume_at = 0.0
        self._model = settings.xai_llm_model
        self._max_tokens = settings.xai_llm_max_tokens
        self._headers = {"Content-Type": "application/json"}
        if key or settings.xai_llm_api_key:
            self._headers["Authorization"] = f"Bearer {key or settings.xai_llm_api_key}"
        self._client = httpx.AsyncClient(timeout=settings.xai_timeout_seconds)

    @property
    def available(self) -> bool:
        return bool(self._key or settings.xai_llm_api_key)

    @property
    def configured(self) -> bool:
        """A local OpenAI-compatible server needs no key; the default host does."""
        host = httpx.URL(self._url).host if self._url else ""
        return self.available or bool(host) and host != "api.groq.com"

    async def chat(
        self, model: str, messages: list[dict], tools: list[dict], params: dict
    ) -> dict:
        """The message a model answers with. Raises ChatError."""
        payload = {**params, "model": model, "messages": messages}
        if not self._no_temperature:
            payload.setdefault("temperature", 0.0)
        if tools:
            payload["tools"] = tools
        else:
            payload.pop("tool_choice", None)
            payload.pop("parallel_tool_calls", None)
        problem = "no answer"
        for attempt in range(CHAT_RETRIES):
            wait = BASE_BACKOFF * 2**attempt
            # After a rate limit every call waits, or the others would use up their retries.
            while (pause := self._resume_at - time.monotonic()) > 0:
                await asyncio.sleep(pause)
            try:
                resp = await self._client.post(self._url, headers=self._headers, json=payload)
            except httpx.TransportError as exc:
                problem = f"{type(exc).__name__} from the model endpoint"
            else:
                if resp.status_code == 200:
                    try:
                        return orjson.loads(resp.content)["choices"][0]["message"]
                    except (orjson.JSONDecodeError, LookupError, TypeError):
                        raise ChatError("the model endpoint sent an unreadable answer") from None
                problem = f"HTTP {resp.status_code} from the model endpoint"
                if resp.status_code not in RETRYABLE_STATUS:
                    code, text = _error(resp)
                    # Some models accept only their own temperature. Ours is just a default.
                    ours = "temperature" in payload and "temperature" not in params
                    if ours and "temperature" in text:
                        self._no_temperature = True
                        del payload["temperature"]
                        continue
                    if resp.status_code == 404 or "model" in code:
                        raise ChatError(
                            f"The model endpoint does not serve {model!r}, the model of this "
                            + (
                                f"step. Add a key of a provider that does. ({text})"
                                if self._key
                                else f"step. Set XAI_LLM_API_URL to one that does. ({text})"
                            ),
                            fatal=True,
                        )
                    # A model can fail to write a valid tool call once and succeed the next time.
                    raise ChatError(f"{problem}: {text}", fatal=code != "tool_use_failed")
                try:
                    wait = max(wait, float(resp.headers.get("retry-after", 0)))
                except ValueError:
                    pass
            if wait > MAX_WAIT:
                raise ChatError(
                    f"The model endpoint is rate limited for another {wait:.0f} seconds.",
                    fatal=True,
                    wait=wait,
                )
            if attempt < CHAT_RETRIES - 1:
                self._resume_at = max(self._resume_at, time.monotonic() + wait)
        raise ChatError(problem)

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


def _error(resp: httpx.Response) -> tuple[str, str]:
    try:
        error = orjson.loads(resp.content)["error"]
        return str(error.get("code") or ""), str(error.get("message") or "")[:300]
    except (orjson.JSONDecodeError, LookupError, TypeError, AttributeError):
        return "", "no reason given"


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
