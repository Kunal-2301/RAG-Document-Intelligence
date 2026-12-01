"""Environment-based configuration. Every secret comes from the environment, never from code or the DB."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(ROOT / ".env"), ".env"), env_file_encoding="utf-8", extra="ignore"
    )

    # --- App ---
    app_name: str = "DocuMind AI"
    environment: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    log_json: bool = False
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:3000"])
    public_app_url: str = "http://localhost:3000"
    demo_mode_enabled: bool = True

    # --- Security ---
    secret_key: str = "dev-insecure-change-me-dev-insecure-change-me"  # noqa: S105 - overridden in prod (validated)
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 14
    password_min_length: int = 10
    rate_limit_enabled: bool = True
    rate_limit_auth_per_minute: int = 10
    rate_limit_chat_per_minute: int = 30
    cookie_secure: bool = False

    # --- Infra ---
    database_url: str = "postgresql+psycopg://documind:documind@localhost:5433/documind"
    redis_url: str = "redis://localhost:6380/0"
    celery_eager: bool = False  # run tasks inline (tests / no-worker dev)

    # --- Storage ---
    storage_backend: Literal["local", "s3"] = "local"
    storage_local_path: str = str(ROOT / "data" / "storage")
    s3_endpoint_url: str | None = None
    s3_bucket: str = "documind"
    s3_access_key: str | None = None
    s3_secret_key: str | None = None
    max_upload_mb: int = 50
    max_pages_per_document: int = 2000

    # --- Embeddings / reranking ---
    embedding_provider: Literal["fastembed", "sentence-transformers", "openai", "hash"] = "fastembed"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dimensions: int = 384
    embedding_batch_size: int = 32
    embedding_device: str = "cpu"
    reranker_provider: Literal["fastembed", "none"] = "fastembed"
    reranker_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    model_cache_dir: str = str(ROOT / "data" / "models")

    # --- LLM providers (all optional; without any the app runs in extractive mode) ---
    llm_provider: Literal["auto", "openai", "gemini", "ollama", "anthropic", "openai_compatible", "none"] = (
        "auto"
    )
    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.0-flash"
    ollama_base_url: str | None = None  # e.g. http://localhost:11434
    ollama_model: str = "llama3.2:3b"
    anthropic_api_key: str | None = None
    anthropic_model: str | None = None
    openai_compatible_base_url: str | None = None
    openai_compatible_api_key: str | None = None
    openai_compatible_model: str | None = None
    llm_timeout_seconds: float = 90.0
    llm_max_retries: int = 2
    # JSON: {"model-name": [usd_per_1M_input, usd_per_1M_output]}
    llm_pricing: dict[str, list[float]] = Field(default_factory=dict)

    # --- Observability ---
    langsmith_api_key: str | None = None
    langsmith_project: str = "documind-ai"
    otel_exporter_otlp_endpoint: str | None = None

    # --- Email (dev: logged to console) ---
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    email_from: str = "DocuMind AI <no-reply@documind.local>"

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        if isinstance(v, str) and not v.strip().startswith("["):
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    @field_validator("llm_pricing", mode="before")
    @classmethod
    def _parse_pricing(cls, v: object) -> object:
        if isinstance(v, str):
            return json.loads(v) if v.strip() else {}
        return v

    def validate_for_production(self) -> None:
        if self.environment == "production":
            if self.secret_key.startswith("dev-insecure") or len(self.secret_key) < 32:
                raise RuntimeError("SECRET_KEY must be set to a random value of 32+ chars in production")
            if not self.cookie_secure:
                raise RuntimeError("COOKIE_SECURE must be true in production")


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.validate_for_production()
    return s
