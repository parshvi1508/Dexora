"""Make decoded JSON safe to store: no NUL, no huge integers, no lone surrogates."""

from __future__ import annotations

from typing import Any

import orjson

MAX_DEPTH = 100


def loads(value: Any) -> Any:
    """A JSONB column, which asyncpg returns as text, as Python values."""
    return orjson.loads(value) if isinstance(value, (str, bytes)) else value


def _clean_str(value: str) -> str:
    try:
        value.encode()
    except UnicodeEncodeError:  # half of an emoji, for example from text cut in JavaScript
        value = value.encode(errors="replace").decode()
    return value.replace("\x00", "")


def clean_json(value: Any, depth: int = 0) -> Any:
    if isinstance(value, str):
        return _clean_str(value)
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value if -(2**63) <= value < 2**64 else str(value)
    if depth >= MAX_DEPTH:
        return "[nested too deeply]" if isinstance(value, (dict, list)) else value
    if isinstance(value, dict):
        return {_clean_str(str(k)): clean_json(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [clean_json(v, depth + 1) for v in value]
    return value
