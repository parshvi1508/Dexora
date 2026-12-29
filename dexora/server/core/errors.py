"""Standardized error responses per spec."""

from __future__ import annotations

import functools
import logging
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi.responses import JSONResponse

from dexora.server.core.db import DatabaseUnavailable
from dexora.server.core.redis import RedisUnavailable

log = logging.getLogger(__name__)


def error_response(
    status: int, code: str, message: str, detail: dict | None = None
) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message, "detail": detail or {}}},
    )


def soft_endpoint(fn: Callable[..., Coroutine]) -> Callable:
    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return await fn(*args, **kwargs)
        except DatabaseUnavailable:
            log.warning("endpoint %s: database unavailable", fn.__name__)
            return error_response(503, "SERVICE_DEGRADED", "database unavailable, try again later")
        except RedisUnavailable:
            log.warning("endpoint %s: redis unavailable", fn.__name__)
            return error_response(503, "SERVICE_DEGRADED", "cache unavailable, try again later")
        except Exception as exc:
            log.error("endpoint %s unhandled: %s", fn.__name__, exc, exc_info=True)
            return error_response(500, "INTERNAL_ERROR", "internal server error")

    return wrapper
