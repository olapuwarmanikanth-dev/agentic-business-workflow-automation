"""Application settings, loaded from environment variables (see .env.example)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_JWT_SECRET = "change-me-in-env"  # noqa: S105 - placeholder, rejected in production
DEFAULT_WEBHOOK_SECRET = "change-me-webhook-master"  # noqa: S105 - placeholder, rejected in production


class Settings(BaseSettings):
    # Empty values (e.g. "ANTHROPIC_API_KEY=" copied from .env.example) mean "not set".
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", env_ignore_empty=True
    )

    app_env: Literal["development", "test", "production"] = "development"
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/wfauto"
    test_database_url: str | None = None

    jwt_secret: SecretStr = SecretStr(DEFAULT_JWT_SECRET)
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = Field(default=30, ge=1, le=24 * 60)
    cors_origins: list[str] = ["http://localhost:5173"]

    # Execution
    execution_paused: bool = False  # global emergency kill switch
    worker_poll_seconds: float = Field(default=1.0, gt=0, le=60)
    worker_lease_seconds: int = Field(default=120, ge=10, le=3600)
    max_backoff_seconds: int = Field(default=300, ge=1)
    # Failed and successful logins per client IP per minute (in-memory, per instance).
    login_rate_limit_per_minute: int = Field(default=5, ge=1, le=1000)
    # Proxies in front of the API that append to X-Forwarded-For (see app/core/client_ip.py).
    # 0 ignores the header. Set it only to the number of proxies the deployment really has.
    trusted_proxy_hops: int = Field(default=0, ge=0, le=5)

    # Read-only guest access for a public demo (off by default). The guest signs in as an
    # existing member whose only role is viewer, and every write is refused.
    guest_demo_enabled: bool = False
    guest_demo_email: str = "viewer@demo.local"
    guest_rate_limit_per_minute: int = Field(default=20, ge=1, le=1000)
    allow_self_approval: bool = False  # approvers may not approve runs they started

    # Webhooks: per-workflow signing keys are derived from this; nothing is stored.
    webhook_master_secret: SecretStr = SecretStr(DEFAULT_WEBHOOK_SECRET)
    webhook_tolerance_seconds: int = Field(default=300, ge=30, le=3600)

    # LLM
    llm_provider: Literal["mock", "anthropic"] = "mock"
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-opus-5-5"
    anthropic_max_tokens: int = Field(default=4096, ge=256, le=16000)
    llm_log_content: bool = False  # log task inputs (redacted); off by default
    # Optional, for cost estimates in usage_records. Leave unset to record tokens only.
    llm_input_usd_per_mtok: float | None = None
    llm_output_usd_per_mtok: float | None = None

    retention_days: int = Field(default=90, ge=1)
    metrics_token: SecretStr | None = None  # GET /metrics is disabled (404) when unset
    demo_password: SecretStr | None = None
    log_level: str = "INFO"

    @field_validator("database_url", "test_database_url")
    @classmethod
    def _psycopg_driver(cls, url: str | None) -> str | None:
        """Hosted Postgres (e.g. Neon) hands out postgres:// URLs; use the psycopg 3 driver."""
        if url is None:
            return None
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix) :]
        return url

    @model_validator(mode="after")
    def _production_guard(self) -> "Settings":
        """Refuse to start a production instance with development-grade settings."""
        if self.app_env == "production":
            for name, secret, default in (
                ("JWT_SECRET", self.jwt_secret, DEFAULT_JWT_SECRET),
                ("WEBHOOK_MASTER_SECRET", self.webhook_master_secret, DEFAULT_WEBHOOK_SECRET),
            ):
                value = secret.get_secret_value()
                if value == default or len(value) < 32:
                    raise ValueError(
                        f"{name} must be a random value of at least 32 characters in production"
                    )
            if "*" in self.cors_origins:
                raise ValueError("CORS_ORIGINS must list explicit origins in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
