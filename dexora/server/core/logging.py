"""Structured JSON log formatter for production. Plain text in debug mode."""

from __future__ import annotations

import logging
import re
from contextvars import ContextVar
from typing import Any

import orjson

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)


_TOKEN = re.compile(r"([?&](?:token|api_key)=)[^&\s\"]+")


class RedactTokens(logging.Filter):
    """WebSocket URLs carry the key in the query string; keep it out of the logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if "token=" in message or "api_key=" in message:
            record.msg, record.args = _TOKEN.sub(r"\1[redacted]", message), None
        return True


class JSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        req_id = request_id_var.get()
        if req_id:
            entry["request_id"] = req_id

        t_id = trace_id_var.get()
        if t_id:
            entry["trace_id"] = t_id

        if hasattr(record, "duration_ms"):
            entry["duration_ms"] = record.duration_ms

        if record.exc_info and record.exc_info[1]:
            entry["exception"] = {
                "type": type(record.exc_info[1]).__name__,
                "message": str(record.exc_info[1]),
            }

        return orjson.dumps(entry).decode()


def setup_logging(level: str = "INFO", json_logs: bool = True) -> None:
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    for h in root.handlers[:]:
        root.removeHandler(h)

    handler = logging.StreamHandler()
    handler.addFilter(RedactTokens())
    if json_logs:
        handler.setFormatter(JSONFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(handler)

    # Uvicorn installs its own handlers; route its records through the redacting one.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    # httpx logs full request URLs at INFO, which would include the webhook URL.
    logging.getLogger("httpx").setLevel(logging.WARNING)
