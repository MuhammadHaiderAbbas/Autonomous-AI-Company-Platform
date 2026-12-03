"""Runtime configuration, read from environment variables (and an optional .env file)."""

from __future__ import annotations

import json
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_JWT_SECRET = "dev-only-insecure-secret-change-me-before-deploying"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: str = "development"
    database_url: str = "postgresql+asyncpg://acos:acos@localhost:5432/acos"

    # Auth
    jwt_secret: str = DEFAULT_JWT_SECRET
    jwt_expires_minutes: int = 60 * 12
    # The first account can always register. After that, registration is closed unless this is true.
    allow_registration: bool = False
    cors_origins: str = "http://localhost:5173"

    # Row-level security does not apply to superusers or BYPASSRLS roles. The app refuses to
    # start with such a role unless this is explicitly set.
    allow_privileged_db_role: bool = False

    # AI routing. Each route is a comma-separated fallback chain of provider:model entries.
    # Providers: anthropic, openai, openai_compatible, ollama, mock.
    ai_route_strategic: str = "mock:mock-strategic"
    ai_route_economy: str = "mock:mock-economy"
    usd_to_gbp: float = 0.80
    # Extra prices, USD per million tokens: {"openai:some-model": [input, output]}
    model_prices_json: str = ""

    anthropic_api_key: str | None = None
    openai_api_key: str | None = None
    openai_compatible_base_url: str | None = None
    openai_compatible_api_key: str | None = None
    ollama_base_url: str = "http://localhost:11434"
    ai_request_timeout_seconds: float = 300

    # Market research sources
    research_providers: str = "hackernews,github,stackexchange"
    github_token: str | None = None
    research_timeout_seconds: float = 15
    research_results_per_query: int = 6

    # Worker
    run_worker_in_api: bool = False
    worker_poll_seconds: float = 2.0
    task_lock_timeout_seconds: int = 900
    task_retry_backoff_seconds: float = 15

    default_company_settings: dict = Field(
        default_factory=lambda: {
            "max_research_rounds": 3,
            "max_tasks_per_cycle": 30,
            "max_task_depth": 12,
            "max_task_attempts": 3,
            "min_opportunity_score": 70,
            "min_evidence_sources": 2,
            "min_evidence_providers": 2,
        }
    )

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def research_provider_list(self) -> list[str]:
        return [p.strip() for p in self.research_providers.split(",") if p.strip()]

    @property
    def extra_model_prices(self) -> dict[str, tuple[float, float]]:
        if not self.model_prices_json.strip():
            return {}
        raw = json.loads(self.model_prices_json)
        return {k: (float(v[0]), float(v[1])) for k, v in raw.items()}

    def validate_for_runtime(self) -> None:
        if self.environment == "production" and self.jwt_secret == DEFAULT_JWT_SECRET:
            raise RuntimeError("JWT_SECRET must be set to a strong random value in production.")


@lru_cache
def get_settings() -> Settings:
    return Settings()
