"""Standardized error responses per spec."""

from __future__ import annotations

import functools
import logging
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi.responses import JSONResponse

from dexora.server.core.db import is_outage
from dexora.server.core.redis import RedisUnavailable

log = logging.getLogger(__name__)


def error_response(
    status: int, code: str, message: str, detail: dict | None = None
) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message, "detail": detail or {}}},
    )


def database_down() -> JSONResponse:
    return error_response(503, "SERVICE_DEGRADED", "database unavailable, try again later")


def soft_endpoint(fn: Callable[..., Coroutine]) -> Callable:
    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return await fn(*args, **kwargs)
        except RedisUnavailable:
            log.warning("endpoint %s: redis unavailable", fn.__name__)
            return error_response(503, "SERVICE_DEGRADED", "cache unavailable, try again later")
        except Exception as exc:
            if is_outage(exc):
                log.warning("endpoint %s: database unavailable: %s", fn.__name__, exc)
                return database_down()
            log.error("endpoint %s unhandled: %s", fn.__name__, exc, exc_info=True)
            return error_response(500, "INTERNAL_ERROR", "internal server error")

    return wrapper
