"""PII scrubber: regex-based redaction of sensitive data from trace payloads."""

from __future__ import annotations

import re
from typing import Any

DEFAULT_PATTERNS: list[str] = [
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b",
    r"\b\d{3}[-.]?\d{3}[-.]?\d{4}\b",
    r"\bsk-[a-zA-Z0-9]{20,}\b",
    r"\bghp_[a-zA-Z0-9]{36,}\b",
    r"\bAIza[a-zA-Z0-9_-]{35}\b",
    r"(?i)(password|secret|token|api_key|apikey|access_key)\s*[:=]\s*\S+",
    r"\b\d{4}[- ]?\d{4}[- ]?\d{4}[- ]?\d{4}\b",
]

DEFAULT_REPLACEMENT = "[REDACTED]"


class PIIScrubber:
    __slots__ = ("_patterns", "_replacement")

    def __init__(
        self,
        patterns: list[str] | None = None,
        replacement: str = DEFAULT_REPLACEMENT,
    ) -> None:
        raw = patterns if patterns is not None else DEFAULT_PATTERNS
        self._patterns = [re.compile(p) for p in raw]
        self._replacement = replacement

    def scrub_text(self, text: str) -> str:
        for pat in self._patterns:
            text = pat.sub(self._replacement, text)
        return text

    def scrub_dict(self, data: dict[str, Any]) -> dict[str, Any]:
        return {k: self._scrub_value(v) for k, v in data.items()}

    def _scrub_value(self, val: Any) -> Any:
        if isinstance(val, str):
            return self.scrub_text(val)
        if isinstance(val, dict):
            return self.scrub_dict(val)
        if isinstance(val, list):
            return [self._scrub_value(item) for item in val]
        return val
