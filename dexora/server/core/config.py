"""App config from env vars. Single source of truth for all settings."""

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}

    database_url: str = "postgresql://dexora:dexora@localhost:5432/dexora"
    db_pool_min: int = 5
    db_pool_max: int = 20
    db_query_timeout: float = 5.0
    redis_url: str = "redis://localhost:6379/0"
    host: str = "0.0.0.0"
    port: int = 8000
    log_level: str = "info"
    debug: bool = False
    cors_origins: str = "http://localhost:3000,http://localhost:8000"
    auth_enabled: bool = True
    xai_default_method: str = "perturbation"
    xai_timeout_seconds: int = 30
    xai_max_segments: int = 100
    xai_max_concurrent: int = 5
    xai_llm_api_url: str = "https://api.groq.com/openai/v1/chat/completions"
    xai_llm_api_key: str = ""
    xai_llm_model: str = "qwen/qwen3.8-27b"
    xai_llm_max_tokens: int = 1024
    llm_provider: str = "groq"
    use_embeddings: bool = False
    drift_kl_threshold: float = 0.15
    drift_min_samples: int = 50
    dexora_buffer_size: int = 1024
    ws_max_connections: int = 100
    ws_max_per_ip: int = 10
    ws_ping_interval: int = 30
    rate_limit_max_keys: int = 10000


settings = Settings()
