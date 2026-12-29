"""Make decoded JSON safe to store: Postgres rejects NUL, orjson rejects huge integers."""

from __future__ import annotations

from typing import Any

MAX_DEPTH = 100


def clean_json(value: Any, depth: int = 0) -> Any:
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value if -(2**63) <= value < 2**64 else str(value)
    if depth >= MAX_DEPTH:
        return "[nested too deeply]" if isinstance(value, (dict, list)) else value
    if isinstance(value, dict):
        return {str(k).replace("\x00", ""): clean_json(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [clean_json(v, depth + 1) for v in value]
    return value
