"""PII scrubber: regex-based redaction of sensitive data from trace payloads."""

from __future__ import annotations

import re
from typing import Any

# Quantifiers are bounded so that no input can make a pattern run in quadratic time.
DEFAULT_PATTERNS: list[str] = [
    r"\b[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,255}\.[A-Za-z]{2,24}\b",
    # Phone numbers. Ten bare digits can be any amount or id, and hiding those would make different
    # facts look equal to the judge, so they need a separator, a "+" or a word such as "call".
    r"(?<!\d\.)\b(?:\d{3}[-.]\d{3}[-.]?|\d{6}[-.])\d{4}\b",
    r"\(\d{3}\)\s?\d{3}[-. ]?\d{4}\b",
    r"(?<!\w)\+\d{1,3}(?:[ .-]?\d){8,12}\b",
    r"(?i)\b(?:phone|telephone|tel|mobile|cell|fax|whatsapp|call|dial)(?: number| no)?"
    r"\W{1,4}(?:at |is )?\d{10}\b",
    r"\b\d{3}-\d{2}-\d{4}\b",  # US social security number
    r"(?<![\w-])eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*",  # JWT
    r"(?i)\bbearer\s{1,8}(?=\S{0,64}\d)[a-z0-9._~+/=-]{16,}",
    r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",
    r"-----BEGIN [A-Z ]{0,32}PRIVATE KEY-----[^-]{0,8192}",
    r"(?<=://)[^\s/:@]{0,128}:[^\s/@]{1,256}@",  # user:password in a URL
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
    r"\b[A-Z]{5}\d{4}[A-Z]\b",  # Indian tax number (PAN)
    # Aadhaar: 4-4-4 digits, but not a row of years. Bare digits only after the word.
    r"(?<![\d-])(?!(?:19|20)\d\d[ -](?:19|20)\d\d)[2-9]\d{3}([ -])\d{4}\1\d{4}\b(?![ -]?\d)",
    r"(?i)\baadhaa?r(?: number| no)?\W{1,4}(?:is )?\d{12}\b",
    r"(?i)\b[\w.-]{2,64}@(?:ok(?:hdfcbank|icici|sbi|axis)|ybl|ibl|axl|apl|paytm|upi)\b",  # UPI id
]

# Text that a default pattern cannot match without, casefolded; "0" stands for any digit. Looking
# for it first is much cheaper than running the pattern.
_NEEDLES: list[tuple[str, ...]] = [
    ("@",),
    ("0",),
    ("0",),
    ("+",),
    ("0",),
    ("0",),
    ("eyj",),
    ("bearer",),
    ("akia", "asia"),
    ("-----begin",),
    ("://",),
    ("sk-",),
    ("gsk_", "dxr_"),
    ("ghp_",),
    ("aiza",),
    ("password", "key"),
    ("secret", "token"),
    ("secret", "token"),
    ("0",),
    ("0",),
    ("0",),
    ("aadha",),
    ("@",),
]
_DIGIT = re.compile(r"\d")

DEFAULT_REPLACEMENT = "[REDACTED]"

# A value stored under a key that ends like this is a credential whatever it looks like:
# db_password, openai_api_key, clientSecret. Compared without "_" and "-". Not every "...token":
# eos_token and next_page_token are ordinary data.
_CREDENTIAL_ENDINGS = (
    "password passwd secret apikey accesskey secretkey privatekey accesstoken refreshtoken "
    "authtoken bearertoken sessiontoken authorization cookie"
).split()
_CREDENTIAL_KEY = re.compile(rf"(?:{'|'.join(_CREDENTIAL_ENDINGS)})$|^token$")
_PHONE_KEY = re.compile(r"(?:phone|phonenumber|mobile|fax)$")


class PIIScrubber:
    __slots__ = ("_patterns", "_replacement", "_keys")

    def __init__(
        self,
        patterns: list[str] | None = None,
        replacement: str = DEFAULT_REPLACEMENT,
    ) -> None:
        raw = patterns if patterns is not None else DEFAULT_PATTERNS
        needles = _NEEDLES if patterns is None else [("",)] * len(raw)
        self._patterns = [(re.compile(p), n) for p, n in zip(raw, needles, strict=True)]
        self._replacement = replacement
        self._keys = patterns is None

    def scrub_text(self, text: str) -> str:
        folded = text.casefold()
        if _DIGIT.search(text):
            folded += "0"
        for pat, needles in self._patterns:
            if any(n in folded for n in needles):
                text = pat.sub(lambda _: self._replacement, text)
        return text

    def scrub_dict(self, data: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in data.items():
            key = self.scrub_text(k) if isinstance(k, str) else k
            while key in out:  # two keys redacted to the same text: keep both values
                key = f"{key}_"
            out[key] = self._scrub_keyed(k, v) if self._keys else self._scrub_value(v)
        return out

    def _scrub_keyed(self, key: Any, val: Any) -> Any:
        name = key.lower().replace("_", "").replace("-", "") if isinstance(key, str) else ""
        if _CREDENTIAL_KEY.search(name):
            # "token": 15 is a count.
            number = type(val) in (int, float) and name != "token"
            if number or (isinstance(val, str) and val):
                return self._replacement
            if isinstance(val, (list, tuple)):
                return [
                    self._replacement if isinstance(v, str) else self._scrub_value(v) for v in val
                ]
        elif _PHONE_KEY.search(name) and re.fullmatch(r"\d{7,15}", str(val)):
            return self._replacement
        return self._scrub_value(val)

    def _scrub_value(self, val: Any) -> Any:
        if isinstance(val, str):
            return self.scrub_text(val)
        if isinstance(val, dict):
            return self.scrub_dict(val)
        if isinstance(val, (list, tuple)):
            return [self._scrub_value(item) for item in val]
        return val
