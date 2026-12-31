"""Tests for configuration loading."""

from dexora.server.core.config import Settings


class TestSettings:
    def test_defaults(self) -> None:
        s = Settings(
            database_url="postgresql://x:x@localhost/x",
            redis_url="redis://localhost",
            _env_file=None,
        )
        assert s.db_pool_min == 5
        assert s.db_pool_max == 20
        assert s.db_query_timeout == 5.0
        assert s.drift_kl_threshold == 0.15
        assert s.redis_password == ""

    def test_custom_values(self) -> None:
        s = Settings(
            database_url="postgresql://x:x@localhost/x",
            redis_url="redis://localhost",
            db_pool_min=10,
            db_pool_max=40,
            xai_timeout_seconds=60,
        )
        assert s.db_pool_min == 10
        assert s.db_pool_max == 40
        assert s.xai_timeout_seconds == 60

    def test_debug_default_false(self) -> None:
        s = Settings(database_url="postgresql://x:x@localhost/x", redis_url="redis://localhost")
        assert s.debug is False

    def test_why_uses_the_judge_key_only_at_the_same_provider(self) -> None:
        judge = {"judge_api_key": "j", "judge_api_url": "https://a.example/v1", "_env_file": None}
        same = Settings(xai_llm_api_url="https://a.example/other", xai_llm_api_key="", **judge)
        assert same.xai_llm_api_key == "j"
        other = Settings(xai_llm_api_url="https://b.example/v1", xai_llm_api_key="", **judge)
        assert other.xai_llm_api_key == ""
        own = Settings(xai_llm_api_url="https://a.example/v1", xai_llm_api_key="x", **judge)
        assert own.xai_llm_api_key == "x"

    def test_the_visitor_address_comes_from_the_proxy_of_render(self) -> None:
        assert Settings(_env_file=None, render=False).client_ip_header == ""
        assert Settings(_env_file=None, render=True).client_ip_header == "cf-connecting-ip"
        assert Settings(_env_file=None, render=True, client_ip_header="x-ip").client_ip_header == (
            "x-ip"
        )
