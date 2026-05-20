"""
core/config.py — Central settings loader.
"""

from functools import lru_cache
from typing import List, Optional
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Anthropic ─────────────────────────────────────────────────────────────
    ANTHROPIC_API_KEY: str = ""
    ANTHROPIC_MODEL: str = "claude-sonnet-4-20250514"

    # ── OpenAI ────────────────────────────────────────────────────────────────
    OPENAI_API_KEY: str = ""

    # ── Google Gemini ─────────────────────────────────────────────────────────
    GEMINI_API_KEY: str = ""

    # ── Ollama (local) ────────────────────────────────────────────────────────
    OLLAMA_BASE_URL: str = ""   # e.g. http://localhost:11434

    # ── PostgreSQL ────────────────────────────────────────────────────────────
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: str = "sdlc_agents"
    POSTGRES_USER: str = "sdlc_user"
    POSTGRES_PASSWORD: str = "sdlc_secret"
    DATABASE_URL: str = "postgresql+asyncpg://sdlc_user:sdlc_secret@localhost:5432/sdlc_agents"

    # ── Redis ─────────────────────────────────────────────────────────────────
    REDIS_URL: str = "redis://localhost:6379/0"

    # ── FastAPI ───────────────────────────────────────────────────────────────
    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8000
    API_RELOAD: bool = True
    SECRET_KEY: str = "change-me-in-production"
    CORS_ORIGINS: str = "http://localhost:3000,http://localhost:8000"

    # ── App ───────────────────────────────────────────────────────────────────
    LOG_LEVEL: str = "INFO"
    ENVIRONMENT: str = "development"
    MAX_CONCURRENT_RUNS: int = 3
    AGENT_TIMEOUT_SECONDS: int = 300
    OUTPUT_DIR: str = "output"

    @property
    def cors_origins_list(self) -> List[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",")]

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT == "production"

    @property
    def available_providers(self) -> List[str]:
        providers = []
        if self.ANTHROPIC_API_KEY: providers.append("anthropic")
        if self.OPENAI_API_KEY:    providers.append("openai")
        if self.GEMINI_API_KEY:    providers.append("gemini")
        if self.OLLAMA_BASE_URL:   providers.append("ollama")
        return providers


@lru_cache()
def get_settings() -> Settings:
    return Settings()


settings = get_settings()