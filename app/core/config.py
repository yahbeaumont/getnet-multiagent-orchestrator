"""Typed configuration. Every value comes from the environment; nothing secret is stored in code."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="", env_file=".env", extra="ignore")

    app_name: str = "getnet-multiagent-orchestrator"
    environment: str = Field(default="local", validation_alias="APP_ENV")
    log_level: str = "INFO"
    debug: bool = False

    # LLM gateway (OpenAI-compatible). `none` switches to the extractive fallback.
    llm_provider: str = Field(default="openai", validation_alias="LLM_PROVIDER")
    llm_api_key: str | None = Field(default=None, validation_alias="LLM_API_KEY")
    llm_base_url: str | None = Field(default=None, validation_alias="LLM_BASE_URL")
    llm_model: str = Field(default="gpt-5-mini", validation_alias="LLM_MODEL")
    llm_timeout_s: float = 30.0
    llm_max_retries: int = 2
    llm_max_output_tokens: int = 900
    llm_reasoning_effort: str | None = Field(default="low", validation_alias="LLM_REASONING_EFFORT")

    # Orchestration thresholds
    router_confidence_threshold: float = 0.45
    rag_min_score: float = 0.33
    rag_top_k: int = 6
    max_tool_steps: int = 3

    # Retrieval
    index_dir: Path = ROOT_DIR / "data" / "index"
    raw_dir: Path = ROOT_DIR / "data" / "raw"
    embeddings_backend: str = Field(default="hashing", validation_alias="EMBEDDINGS_BACKEND")
    embeddings_dim: int = 512

    # Web search tool
    web_search_provider: str = Field(default="bing", validation_alias="WEB_SEARCH_PROVIDER")
    tavily_api_key: str | None = Field(default=None, validation_alias="TAVILY_API_KEY")
    web_search_timeout_s: float = 8.0

    # Storage
    db_path: Path = ROOT_DIR / "data" / "getnet.sqlite3"

    # API behaviour
    max_message_chars: int = 2000
    rate_limit_per_minute: int = 30
    trace_buffer_size: int = 500
    cors_origins: list[str] = ["*"]

    @field_validator("llm_provider")
    @classmethod
    def _known_provider(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"openai", "none"}:
            raise ValueError("LLM_PROVIDER must be 'openai' or 'none'")
        return normalized

    @field_validator("embeddings_backend")
    @classmethod
    def _known_embedding(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"none", "hashing"}:
            raise ValueError("EMBEDDINGS_BACKEND must be 'none' or 'hashing'")
        return normalized

    @property
    def llm_enabled(self) -> bool:
        return self.llm_provider == "openai" and bool(self.llm_api_key)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
