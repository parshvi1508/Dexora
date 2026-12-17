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
        assert s.xai_default_method == "perturbation"
        assert s.drift_kl_threshold == 0.15
        assert s.dexora_buffer_size == 1024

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
