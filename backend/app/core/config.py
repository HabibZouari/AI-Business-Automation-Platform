"""Environment-based configuration.

All settings come from environment variables (or a .env file in development).
Values that users configure through the Integrations screen are stored encrypted in the
database and take precedence over these defaults at runtime (see services/integrations.py).
"""
from functools import lru_cache
from typing import Annotated, List

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- application ---
    app_name: str = "Nexus AI"
    environment: str = Field("development", alias="NEXUS_ENV")
    debug: bool = Field(False, alias="NEXUS_DEBUG")
    log_level: str = Field("INFO", alias="NEXUS_LOG_LEVEL")
    api_prefix: str = "/api/v1"
    public_app_url: str = Field("http://localhost:3000", alias="NEXUS_PUBLIC_URL")
    # URL at which n8n (inside the docker network) reaches the Nexus API
    internal_api_url: str = Field("http://backend:8000", alias="NEXUS_INTERNAL_API_URL")
    cors_origins: Annotated[List[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:3000", "http://localhost:5173"], alias="NEXUS_CORS_ORIGINS")

    # --- security ---
    secret_key: str = Field("change-me-in-production-please-32b", alias="NEXUS_SECRET_KEY")
    encryption_key: str = Field("", alias="NEXUS_ENCRYPTION_KEY")
    webhook_secret: str = Field("change-me-webhook-secret", alias="NEXUS_WEBHOOK_SECRET")
    access_token_minutes: int = Field(15, alias="NEXUS_ACCESS_TOKEN_MINUTES")
    refresh_token_days: int = Field(14, alias="NEXUS_REFRESH_TOKEN_DAYS")
    secure_cookies: bool = Field(False, alias="NEXUS_SECURE_COOKIES")
    rate_limit_per_minute: int = Field(300, alias="NEXUS_RATE_LIMIT_PER_MINUTE")
    auth_rate_limit_per_minute: int = Field(10, alias="NEXUS_AUTH_RATE_LIMIT_PER_MINUTE")

    # --- infrastructure ---
    database_url: str = Field("postgresql+psycopg://nexus:nexus@localhost:5432/nexus", alias="DATABASE_URL")
    redis_url: str = Field("redis://localhost:6379/0", alias="REDIS_URL")
    upload_dir: str = Field("/data/uploads", alias="NEXUS_UPLOAD_DIR")
    max_upload_mb: int = Field(25, alias="NEXUS_MAX_UPLOAD_MB")

    # --- LLM provider defaults (overridable in Integrations) ---
    llm_provider: str = Field("openai", alias="LLM_PROVIDER")  # openai | openai_compatible
    openai_api_key: str = Field("", alias="OPENAI_API_KEY")
    openai_base_url: str = Field("", alias="OPENAI_BASE_URL")
    llm_default_model: str = Field("gpt-4o-mini", alias="LLM_DEFAULT_MODEL")
    embedding_model: str = Field("text-embedding-3-small", alias="EMBEDDING_MODEL")
    # Optional separate OpenAI-compatible endpoint for embeddings (e.g. local Ollama while
    # chat runs on a hosted provider). Empty = same endpoint as chat.
    embedding_base_url: str = Field("", alias="EMBEDDING_BASE_URL")
    llm_timeout_seconds: int = Field(120, alias="LLM_TIMEOUT_SECONDS")

    # --- n8n defaults (overridable in Integrations) ---
    n8n_base_url: str = Field("http://n8n:5678", alias="N8N_BASE_URL")
    n8n_api_key: str = Field("", alias="N8N_API_KEY")
    n8n_webhook_base_url: str = Field("", alias="N8N_WEBHOOK_BASE_URL")
    n8n_sync_interval_seconds: int = Field(60, alias="N8N_SYNC_INTERVAL_SECONDS")

    # --- email (SMTP) defaults used by Nexus' own notifications ---
    smtp_host: str = Field("", alias="SMTP_HOST")
    smtp_port: int = Field(587, alias="SMTP_PORT")
    smtp_user: str = Field("", alias="SMTP_USER")
    smtp_password: str = Field("", alias="SMTP_PASSWORD")
    smtp_from: str = Field("nexus@localhost", alias="SMTP_FROM")
    smtp_tls: bool = Field(False, alias="SMTP_TLS")

    # Embeddings are stored in a fixed-size pgvector column. Smaller vectors are
    # zero-padded (cosine similarity is unchanged by zero padding).
    embedding_store_dim: int = 1536

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v):
        if isinstance(v, str):
            v = v.strip()
            if v.startswith("["):
                import json

                return json.loads(v)
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    @property
    def is_production(self) -> bool:
        return self.environment.lower() == "production"

    def insecure_settings(self) -> list[str]:
        """Settings that must be changed before running in production."""
        problems = []
        if self.secret_key.startswith("change-me") or len(self.secret_key) < 32:
            problems.append("NEXUS_SECRET_KEY must be a random value of at least 32 characters")
        if not self.encryption_key or self.encryption_key.startswith("change-me"):
            problems.append("NEXUS_ENCRYPTION_KEY must be set (Fernet key)")
        if self.webhook_secret.startswith("change-me") or len(self.webhook_secret) < 24:
            problems.append("NEXUS_WEBHOOK_SECRET must be a random value of at least 24 characters")
        if not self.secure_cookies:
            problems.append("NEXUS_SECURE_COOKIES must be true (serve over HTTPS)")
        return problems


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
