"""The scrubber skips patterns that cannot match. That must never change its result."""

from __future__ import annotations

import random
import re

from dexora.sdk.scrubber import DEFAULT_PATTERNS, DEFAULT_REPLACEMENT, PIIScrubber

PIECES = [
    "a.b@example.com", "555-123-4567", "(555) 123-4567", "+91 98765 43210", "Call 9876543210",
    "WhatsApp: 9876543210", "123-45-6789", "eyJhbGciOiJI.eyJzdWIiOi.sig", "BEARER abcdefgh12345678",
    "AKIAABCDEFGHIJKLMNOP", "ASIAABCDEFGHIJKLMNOP", "-----BEGIN RSA PRIVATE KEY-----abc",
    "postgres://user:pw@host/db", "sk-abcdefghij0123456789", "gsk_abcdefghij0123456789",
    "dxr_abcdefghij0123456789", "ghp_" + "a1" * 18, "AIza" + "b" * 35, "PassWord = x",
    "api_KEY: y", "Access_Key=z", "SECRET=abc", "ToKen: abcdefg1", "\u017fecret=x", "to\u212aen=x",
    "4111 1111 1111 1111", "ABCDE1234F", "2345 6789 0123", "Aadhaar no: 234567890123", "ravi@okhdfcbank", "2019 2020 2021 2022", "\u0663\u0664\u0665-123-4567", "plain words",
    "the token is small", "\u00df\u0130\u0131", "@", "0", "\n", " ",
]  # fmt: skip


def test_same_result_as_running_every_pattern() -> None:
    compiled = [re.compile(p) for p in DEFAULT_PATTERNS]
    scrubber, rng = PIIScrubber(), random.Random(7)
    texts = PIECES + [
        rng.choice(["", " ", "\n", "x"]).join(rng.choices(PIECES, k=rng.randint(1, 5)))
        for _ in range(3000)
    ]
    for text in texts:
        want = text
        for pattern in compiled:
            want = pattern.sub(DEFAULT_REPLACEMENT, want)
        assert scrubber.scrub_text(text) == want, repr(text)


def test_every_pattern_is_exercised() -> None:
    for pattern in DEFAULT_PATTERNS:
        assert any(re.search(pattern, p) for p in PIECES), pattern
