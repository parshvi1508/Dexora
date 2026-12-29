"""PII scrubber: regex-based redaction of sensitive data from trace payloads."""

from __future__ import annotations

import re
from typing import Any

# Quantifiers are bounded so that no input can make a pattern run in quadratic time.
DEFAULT_PATTERNS: list[str] = [
    r"\b[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,255}\.[A-Za-z]{2,24}\b",
    # US phone. Not the digits of a decimal such as 0.1234567890.
    r"(?<!\d\.)\b\d{3}[-.]?\d{3}[-.]?\d{4}\b",
    r"\bsk-(?:[a-zA-Z0-9]{20,}|(?=[a-zA-Z_-]{0,64}\d)[a-zA-Z0-9_-]{20,})",
    r"\b(?:gsk|dxr)_[a-zA-Z0-9_-]{20,}",
    r"\bghp_[a-zA-Z0-9]{36,}\b",
    r"\bAIza[a-zA-Z0-9_-]{35}\b",
    r"""(?i)(password|api_key|apikey|access_key)["']?\s{0,8}[:=]\s{0,8}\S+""",
    r"""(?i)(secret|token)["']?\s{0,8}=\s{0,8}\S+""",
    # "Token: the smallest unit" is prose, so after a colon the value must contain a digit.
    r"""(?i)(secret|token)["']?\s{0,8}:\s{0,8}(?=\S{0,64}\d)\S{8,}""",
    # Card numbers start with 2221-2720 or 3-6. Rows of years (2019 2020 2021 2022) do not.
    r"\b(?:[3-6]\d{3}|2[2-7]\d{2})[- ]?\d{4}[- ]?\d{4}[- ]?\d{4}\b",
]

DEFAULT_REPLACEMENT = "[REDACTED]"

# A string stored under one of these keys is a credential whatever it looks like.
SENSITIVE_KEYS = frozenset(
    "password passwd secret token api_key apikey access_key access_token refresh_token "
    "client_secret secret_key private_key authorization x-api-key".split()
)


class PIIScrubber:
    __slots__ = ("_patterns", "_replacement", "_keys")

    def __init__(
        self,
        patterns: list[str] | None = None,
        replacement: str = DEFAULT_REPLACEMENT,
    ) -> None:
        raw = patterns if patterns is not None else DEFAULT_PATTERNS
        self._patterns = [re.compile(p) for p in raw]
        self._replacement = replacement
        self._keys = SENSITIVE_KEYS if patterns is None else frozenset()

    def scrub_text(self, text: str) -> str:
        for pat in self._patterns:
            text = pat.sub(lambda _: self._replacement, text)
        return text

    def scrub_dict(self, data: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in data.items():
            key = self.scrub_text(k) if isinstance(k, str) else k
            while key in out:  # two keys redacted to the same text: keep both values
                key = f"{key}_"
            if isinstance(v, str) and v and isinstance(k, str) and k.lower() in self._keys:
                out[key] = self._replacement
            else:
                out[key] = self._scrub_value(v)
        return out

    def _scrub_value(self, val: Any) -> Any:
        if isinstance(val, str):
            return self.scrub_text(val)
        if isinstance(val, dict):
            return self.scrub_dict(val)
        if isinstance(val, (list, tuple)):
            return [self._scrub_value(item) for item in val]
        return val
