"""Tests for PII scrubber: email, phone, API key redaction."""

from __future__ import annotations

import time

import pytest

from dexora.sdk.scrubber import PIIScrubber


class TestEmailRedaction:
    def test_simple_email(self) -> None:
        s = PIIScrubber()
        assert "[REDACTED]" in s.scrub_text("contact user@example.com for details")

    def test_email_with_plus(self) -> None:
        s = PIIScrubber()
        assert "[REDACTED]" in s.scrub_text("send to user+tag@example.co.uk")

    def test_no_false_positive_on_at_sign(self) -> None:
        s = PIIScrubber()
        result = s.scrub_text("use @trace decorator")
        assert "@trace" in result


class TestPhoneRedaction:
    def test_us_phone(self) -> None:
        s = PIIScrubber()
        assert "[REDACTED]" in s.scrub_text("call 555-123-4567")

    def test_phone_with_dots(self) -> None:
        s = PIIScrubber()
        assert "[REDACTED]" in s.scrub_text("phone: 555.123.4567")

    def test_phone_no_separators(self) -> None:
        s = PIIScrubber()
        assert "[REDACTED]" in s.scrub_text("dial 5551234567")


class TestAPIKeyRedaction:
    def test_openai_key(self) -> None:
        s = PIIScrubber()
        result = s.scrub_text("key: sk-abcdefghij1234567890abcdef")
        assert "sk-" not in result or "[REDACTED]" in result

    def test_github_token(self) -> None:
        s = PIIScrubber()
        result = s.scrub_text("token ghp_abcdefghijklmnopqrstuvwxyz1234567890")
        assert "ghp_" not in result or "[REDACTED]" in result

    def test_google_api_key(self) -> None:
        s = PIIScrubber()
        result = s.scrub_text("AIzaSyABCDEFGHIJKLMNOPQRSTUVWXYZ1234567")
        assert "[REDACTED]" in result

    def test_password_in_key_value(self) -> None:
        s = PIIScrubber()
        result = s.scrub_text("password=mysecret123")
        assert "[REDACTED]" in result

    def test_credit_card_pattern(self) -> None:
        s = PIIScrubber()
        result = s.scrub_text("card: 4111-1111-1111-1111")
        assert "[REDACTED]" in result


class TestOrdinaryTextIsKept:
    """Quotes are matched against scrubbed documents, so prose must survive."""

    @pytest.mark.parametrize(
        "text",
        [
            "Token: the smallest unit of text a model reads.",
            "The secret: practice every day.",
            "Revenue for 2019 2020 2021 2022 grew.",
            "The ratio is 0.1234567890 exactly.",
            "Use sk-learn-compatible-estimators for this.",
            "max_tokens=512, population 1,234,567,890, ISBN 978-3-16-148410-0",
        ],
    )
    def test_prose(self, text: str) -> None:
        assert PIIScrubber().scrub_text(text) == text

    @pytest.mark.parametrize(
        "secret",
        [
            "sk-proj-abc123def456ghi789jkl",
            "gsk_abcdefghijklmnopqrstuvwx",
            "dxr_abcdefghijklmnopqrstuvwx",
            "token: abc123def456",
            '"api_key": "abc"',
            "secret=abc",
            "5555 5555 5555 4444",
        ],
    )
    def test_secrets(self, secret: str) -> None:
        assert "[REDACTED]" in PIIScrubber().scrub_text(f"see {secret} here")

    def test_no_quadratic_time(self) -> None:
        started = time.perf_counter()
        for text in ("a." * 16_000, "a@" * 16_000, "token " * 5_000, "1-" * 16_000):
            PIIScrubber().scrub_text(text)
        assert time.perf_counter() - started < 2


class TestDictScrubbing:
    def test_sensitive_keys_and_tuples(self) -> None:
        data = {"password": "hunter2", "a@example.com": ("b@example.com", {"token": "x"})}
        result = PIIScrubber().scrub_dict(data)
        assert result == {
            "password": "[REDACTED]",
            "[REDACTED]": ["[REDACTED]", {"token": "[REDACTED]"}],
        }

    def test_nested_dict(self) -> None:
        s = PIIScrubber()
        data = {"user": {"email": "test@example.com", "name": "Alice"}}
        result = s.scrub_dict(data)
        assert "[REDACTED]" in result["user"]["email"]
        assert result["user"]["name"] == "Alice"

    def test_list_in_dict(self) -> None:
        s = PIIScrubber()
        data = {"contacts": ["user1@test.com", "not an email"]}
        result = s.scrub_dict(data)
        assert "[REDACTED]" in result["contacts"][0]
        assert result["contacts"][1] == "not an email"

    def test_non_string_passthrough(self) -> None:
        s = PIIScrubber()
        data = {"count": 42, "flag": True, "items": None}
        result = s.scrub_dict(data)
        assert result["count"] == 42
        assert result["flag"] is True


class TestCustomPatterns:
    def test_custom_pattern(self) -> None:
        s = PIIScrubber(patterns=[r"SSN-\d{3}-\d{2}-\d{4}"])
        result = s.scrub_text("id: SSN-123-45-6789")
        assert "[REDACTED]" in result

    def test_custom_replacement(self) -> None:
        s = PIIScrubber(replacement="***")
        result = s.scrub_text("email: test@example.com")
        assert "***" in result

    def test_empty_patterns(self) -> None:
        s = PIIScrubber(patterns=[])
        result = s.scrub_text("test@example.com stays")
        assert "test@example.com" in result


class TestNumbersAreFacts:
    @pytest.mark.parametrize(
        "text",
        [
            "Revenue was 1234567890 dollars.",
            "Unix time 1735689600",
            "Rows: 100 200 3000 400 500 6000",
        ],
    )
    def test_plain_numbers_stay(self, text: str) -> None:
        assert PIIScrubber().scrub_text(text) == text

    @pytest.mark.parametrize(
        "text",
        [
            "(555) 123-4567",
            "+91 98765 43210",
            "+15551234567",
            "Phone number: 5551234567",
            "SSN 123-45-6789",
        ],
    )
    def test_personal_numbers_go(self, text: str) -> None:
        assert "[REDACTED]" in PIIScrubber().scrub_text(text)


class TestCredentials:
    @pytest.mark.parametrize(
        ("text", "secret"),
        [
            ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abcdefghijk", "eyJzdWIi"),
            ("Authorization: Bearer abcdef0123456789abcdef", "abcdef0123456789"),
            ("id AKIAIOSFODNN7EXAMPLE", "AKIAIOS"),
            ("postgres://bob:hunter2@db/x", "hunter2"),
            ("-----BEGIN RSA PRIVATE KEY-----\nMIIEabc\n-----END RSA PRIVATE KEY-----", "MIIE"),
        ],
    )
    def test_formats(self, text: str, secret: str) -> None:
        assert secret not in PIIScrubber().scrub_text(text)

    @pytest.mark.parametrize(
        "key",
        [
            "db_password",
            "DB_PASSWORD",
            "dbPassword",
            "openai_api_key",
            "x-api-key",
            "client-secret",
            "Cookie",
        ],
    )
    @pytest.mark.parametrize("value", ["hunter2", 12345678, ["hunter2"]])
    def test_key_endings(self, key: str, value: object) -> None:
        assert "[REDACTED]" in str(PIIScrubber().scrub_dict({key: value})[key])

    def test_ordinary_keys_stay(self) -> None:
        data = {
            "token": 15,
            "max_tokens": 512,
            "eos_token": "</s>",
            "next_page_token": "abc",
            "phone": "Pixel 9",
            "password": {"type": "string"},  # a JSON schema
            "has_password": True,
        }
        assert PIIScrubber().scrub_dict(data) == data

    def test_phone_key(self) -> None:
        assert PIIScrubber().scrub_dict({"phone": "5551234567"}) == {"phone": "[REDACTED]"}

    def test_new_patterns_are_not_quadratic(self) -> None:
        started = time.perf_counter()
        for text in ("eyJ-" * 50_000, "://" * 60_000, "+1 " * 60_000, "bearer " * 30_000,
                     "-----BEGIN PRIVATE KEY-----" * 7_000, "call " * 40_000):  # fmt: skip
            PIIScrubber().scrub_text(text)
        assert time.perf_counter() - started < 5
