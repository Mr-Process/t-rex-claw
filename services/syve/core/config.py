"""Typed, validated configuration for the Syve agent runtime."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import AnyHttpUrl, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables.

    The service is deliberately safe by default: production mode refuses to
    start without an API key and persistent state is written to ``/data``.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "T-Rex Claw OS"
    app_version: str = "2.1.0"
    environment: Literal["development", "staging", "production"] = "development"
    log_level: str = "INFO"

    api_key: str | None = Field(default=None, min_length=32)
    cors_origins: list[AnyHttpUrl] = Field(default_factory=list)
    max_prompt_chars: int = Field(default=12_000, ge=256, le=100_000)
    max_concurrent_runs: int = Field(default=4, ge=1, le=32)
    request_timeout_seconds: float = Field(default=90.0, ge=5, le=300)
    rate_limit_per_minute: int = Field(default=30, ge=1, le=1_000)

    ollama_host: AnyHttpUrl = "http://ollama:11434"
    messaging_model: str = "qwen2.5:7b"
    code_model: str = "deepseek-coder-v2"
    research_model: str = "llama3:8b"
    task_model: str = "mistral-nemo"
    embedding_model: str = "nomic-embed-text"
    model_temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    model_max_tokens: int = Field(default=1_024, ge=64, le=8_192)

    qdrant_host: str = "qdrant"
    qdrant_port: int = Field(default=6333, ge=1, le=65535)
    qdrant_api_key: str | None = None
    memory_collection: str = "trex_agent_memory"
    memory_top_k: int = Field(default=5, ge=1, le=20)
    memory_enabled: bool = True
    memory_max_item_chars: int = Field(default=4_000, ge=128, le=20_000)

    telemetry_enabled: bool = False
    otel_exporter_otlp_endpoint: AnyHttpUrl | None = None
    capture_prompt_content: bool = False

    platform_enabled: bool = True
    platform_database_path: str = "/data/trexclaw-platform.db"
    event_stream_poll_seconds: float = Field(default=0.5, ge=0.1, le=10.0)
    approval_ttl_minutes: int = Field(default=30, ge=1, le=1_440)
    max_event_payload_chars: int = Field(default=20_000, ge=512, le=100_000)

    @field_validator(
        "api_key", "qdrant_api_key", "otel_exporter_otlp_endpoint", mode="before"
    )
    @classmethod
    def empty_optional_values_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: object) -> object:
        if value in (None, "", []):
            return []
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @model_validator(mode="after")
    def validate_security_requirements(self) -> Settings:
        if self.environment == "production" and not self.api_key:
            raise ValueError("API_KEY must be set when ENVIRONMENT=production")
        if self.capture_prompt_content and not self.telemetry_enabled:
            raise ValueError("CAPTURE_PROMPT_CONTENT requires TELEMETRY_ENABLED=true")
        return self

    @property
    def ollama_base_url(self) -> str:
        return str(self.ollama_host).rstrip("/")


@lru_cache
def get_settings() -> Settings:
    """Return a process-wide immutable settings instance."""

    return Settings()
