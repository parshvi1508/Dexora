"""Tests for PII scrubber: email, phone, API key redaction."""

from __future__ import annotations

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


class TestDictScrubbing:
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
