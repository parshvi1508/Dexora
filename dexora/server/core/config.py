"""App config from env vars. Single source of truth for all settings."""

from typing import Self
from urllib.parse import urlsplit

from pydantic import model_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}

    database_url: str = "postgresql://dexora:dexora@localhost:5432/dexora"
    db_pool_min: int = 5
    db_pool_max: int = 20
    db_query_timeout: float = 5.0
    redis_url: str = "redis://localhost:6379/0"  # empty turns Redis off
    redis_password: str = ""  # used when the server wants one and the URL has none
    host: str = "0.0.0.0"
    port: int = 8000
    log_level: str = "info"
    debug: bool = False
    cors_origins: str = "http://localhost:3000,http://localhost:8000"
    # Raw admin key (dxr_...) registered at startup.
    dexora_admin_key: str = ""
    xai_timeout_seconds: int = 30
    xai_max_concurrent: int = 5
    xai_llm_api_url: str = "https://api.groq.com/openai/v1/chat/completions"
    xai_llm_api_key: str = ""
    # Groq retired the Llama 3.x defaults on 2026-08-16.
    xai_llm_model: str = "openai/gpt-oss-20b"
    # Attribution sends span text to the LLM many times per span, so it is opt-in.
    auto_attribution_enabled: bool = False
    pipeline_max_concurrent: int = 10

    # Hallucination judge. Off by default: it sends trace text to judge_api_url.
    judge_enabled: bool = False
    judge_api_url: str = "https://api.groq.com/openai/v1/chat/completions"
    judge_api_key: str = ""
    judge_model: str = "openai/gpt-oss-120b"
    judge_timeout_seconds: float = 60.0
    judge_json_mode: bool = True
    check_max_attempts: int = 5
    check_concurrency: int = 2
    check_poll_seconds: float = 1.0
    # An idle queue is polled less and less often, up to this interval, so that a serverless
    # Postgres can suspend. New work wakes the workers at once. Lower it with several replicas.
    check_idle_poll_seconds: float = 3600.0
    alert_webhook_url: str = ""
    alert_webhook_secret: str = ""

    # Delete traces older than this many days. 0 keeps everything.
    retention_days: int = 0

    # R2 blob store for offloaded payloads
    r2_account_id: str = ""
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""
    r2_bucket: str = ""
    r2_region: str = "auto"
    blob_cache_ttl_seconds: int = 3600
    drift_kl_threshold: float = 0.15
    drift_min_samples: int = 20
    # Models the router advises for simple, medium and hard steps. Empty: say only how hard it is.
    router_small_model: str = "openai/gpt-oss-20b"
    router_medium_model: str = "openai/gpt-oss-20b"
    router_large_model: str = "openai/gpt-oss-120b"
    ws_max_connections: int = 100
    ws_max_per_workspace: int = 20
    ws_ping_interval: int = 30
    rate_limit_max_keys: int = 10000
    rate_limit_per_minute: int = 300
    ingest_rate_limit_per_minute: int = 6000
    # Only enable behind a proxy that overwrites X-Forwarded-For.
    trust_proxy_headers: bool = False
    # A header in which the host's own proxy writes the address of the visitor, replacing what
    # the visitor sent. Render sits behind Cloudflare, so it is set there by itself.
    client_ip_header: str = ""
    render: bool = False  # Render sets RENDER=true

    # Sign-in with GitHub. Off while one is empty.
    github_client_id: str = ""
    github_client_secret: str = ""
    session_days: int = 14
    # Encrypts the model keys of workspaces. Changing it makes the stored ones unreadable.
    secret_key: str = ""
    workspace_mb_per_day: int = 5  # recorded data of one signed-up workspace
    # Model calls a day that one workspace or team may repeat with Why?, what-if, model trials and
    # tests. Each click costs 3 to about 60. 0 means no limit.
    workspace_calls_per_day: int = 2000
    # The demo agent and its Why? are paid with XAI_LLM_API_KEY. Model calls a day; 0 turns it off.
    demo_calls_per_day: int = 0
    demo_calls_per_workspace: int = 120  # one explanation can take 75
    # Langfuse servers that runs may be imported from, separated by commas.
    langfuse_urls: str = (
        "https://cloud.langfuse.com,https://us.cloud.langfuse.com,"
        "https://jp.cloud.langfuse.com,https://hipaa.cloud.langfuse.com"
    )

    @model_validator(mode="after")
    def _visitor_address(self) -> Self:
        if self.render and not self.client_ip_header:
            self.client_ip_header = "cf-connecting-ip"
        return self

    @model_validator(mode="after")
    def _share_provider_key(self) -> Self:
        """One key is enough when Why? and the judge use the same provider."""
        same = urlsplit(self.xai_llm_api_url)[:2] == urlsplit(self.judge_api_url)[:2]
        if same and not self.xai_llm_api_key:
            self.xai_llm_api_key = self.judge_api_key
        return self


settings = Settings()
