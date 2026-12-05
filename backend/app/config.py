"""Runtime configuration, read from environment variables (and an optional .env file)."""

from __future__ import annotations

import json
from functools import lru_cache

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_JWT_SECRET = "dev-only-insecure-secret-change-me-before-deploying"
DEFAULT_SECRETS_KEY = "dev-only-insecure-secrets-key-change-me-before-deploying"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: str = "development"
    database_url: str = "postgresql+asyncpg://acos:acos@localhost:5432/acos"
    # A dedicated schema for ACOS's tables (e.g. "acos" in a Supabase project shared with other apps). Empty: the
    # database role's default search path.
    database_schema: str = ""
    # Connections the app keeps open, and how many more it may open in a burst. Lower them for a database with a
    # small connection limit, such as Supabase's pooler on the free plan.
    database_pool_size: int = 5
    database_max_overflow: int = 10
    # Keep SQL parameters and task details out of logs (for runs whose logs are public, such as GitHub Actions in
    # a public repository).
    quiet_logs: bool = False

    # Auth
    jwt_secret: str = DEFAULT_JWT_SECRET
    jwt_expires_minutes: int = 60 * 12
    # The first account can always register. After that, registration is closed unless this is true.
    allow_registration: bool = False
    # When set, creating an account requires this code (protects a public deployment before the owner signs up).
    registration_code: str = ""
    cors_origins: str = "http://localhost:5173"

    # Encrypts third-party credentials (e.g. the owner's GitHub token) at rest in the database.
    secrets_key: str = DEFAULT_SECRETS_KEY

    # Row-level security does not apply to superusers or BYPASSRLS roles. The app refuses to
    # start with such a role unless this is explicitly set.
    allow_privileged_db_role: bool = False

    # AI routing. Each route is a comma-separated fallback chain of provider:model entries.
    # Providers: anthropic, openai, gemini, groq, openai_compatible, ollama, mock.
    # 'auto': every provider whose key is set (Anthropic, then Gemini, then Groq), or simulation without one.
    ai_route_strategic: str = "mock:mock-strategic"
    ai_route_economy: str = "mock:mock-economy"
    usd_to_gbp: float = 0.80
    # Extra prices, USD per million tokens: {"openai:some-model": [input, output]}
    model_prices_json: str = ""

    anthropic_api_key: str | None = None
    openai_api_key: str | None = None
    # Free tiers that need only a free key (no card): Google AI Studio (Gemini) and Groq. They are recorded at no
    # cost while AI_FREE_TIER is true; set it to false (and add prices) if you enable paid billing on those accounts.
    gemini_api_key: str | None = None
    groq_api_key: str | None = None
    ai_free_tier: bool = True
    # How long to wait and retry when a provider says "too many requests" before trying the next model in the route.
    ai_rate_limit_wait_seconds: float = 65
    openai_compatible_base_url: str | None = None
    openai_compatible_api_key: str | None = None
    ollama_base_url: str = "http://localhost:11434"
    ai_request_timeout_seconds: float = 300

    # Company memory (docs/MEMORY.md): 'local' (hashed words, free and offline) or an embedding model such as
    # 'gemini:gemini-embedding-001', 'ollama:nomic-embed-text' or 'openai:text-embedding-3-small'.
    memory_embeddings: str = "local"
    # How many memories an agent with the memory.read tool sees with each task.
    memory_prompt_items: int = 6

    # Market research sources
    research_providers: str = "hackernews,github,stackexchange,github_issues,npm"
    github_token: str | None = None
    research_timeout_seconds: float = 15
    research_results_per_query: int = 6

    # Build phase: coding agents work in GitHub repositories through pull requests.
    github_api_url: str = "https://api.github.com"
    github_timeout_seconds: float = 30
    ci_poll_seconds: float = 30
    ci_start_timeout_minutes: float = 10  # no CI run appeared on a pull request
    ci_timeout_minutes: float = 30  # CI started but did not finish
    max_files_per_change: int = 25
    max_file_bytes: int = 100_000
    repo_context_chars: int = 60_000

    # Launch phase: landing pages on GitHub Pages send waitlist signups and visits to this instance's public API.
    # The address the internet reaches this instance at (Render sets RENDER_EXTERNAL_URL). Empty: the address the
    # owner's browser used when starting the launch.
    public_url: str = Field(default="", validation_alias=AliasChoices("PUBLIC_URL", "RENDER_EXTERNAL_URL"))
    # Without an ACOS server: published pages and apps call these Supabase database functions directly instead
    # (see docs/SERVERLESS.md). Both values are public by design.
    supabase_url: str = ""
    supabase_publishable_key: str = ""
    pages_poll_seconds: float = 20
    pages_timeout_minutes: float = 15

    # Revenue phase: offers are sold through Stripe Payment Links on the owner's own Stripe account, and revenue is
    # read back from Stripe's API (docs/REVENUE.md).
    stripe_api_url: str = "https://api.stripe.com"
    stripe_timeout_seconds: float = 30
    # How often payments, refunds and disputes are read from Stripe for companies that sell something.
    revenue_sync_seconds: float = 600

    # Serving the built dashboard from the API (single-service deployments). Empty: API only.
    static_dir: str = ""
    # The deployed commit, shown by /health (Render sets RENDER_GIT_COMMIT for Git-backed services).
    git_commit: str = Field(default="", validation_alias=AliasChoices("GIT_COMMIT", "RENDER_GIT_COMMIT"))

    # Worker
    run_worker_in_api: bool = False
    worker_poll_seconds: float = 2.0
    # After a minute without runnable work the worker polls this rarely (it still wakes for scheduled tasks and,
    # when embedded in the API, as soon as the owner acts). Lets serverless databases such as Neon scale to zero.
    worker_idle_poll_seconds: float = 2.0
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
            "max_build_items": 6,
            "max_fix_attempts": 3,
            "max_tasks_per_build": 80,
            "auto_merge": False,
            "auto_publish_site": False,
            "auto_publish_app": False,
            "max_offer_price": 100,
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

    @property
    def async_database_url(self) -> str:
        return normalize_database_url(self.database_url)

    def validate_for_runtime(self) -> None:
        if self.environment == "production" and self.jwt_secret == DEFAULT_JWT_SECRET:
            raise RuntimeError("JWT_SECRET must be set to a strong random value in production.")
        if self.environment == "production" and self.secrets_key == DEFAULT_SECRETS_KEY:
            raise RuntimeError("SECRETS_KEY must be set to a strong random value in production.")


def normalize_database_url(url: str) -> str:
    """Accept the URLs hosting providers hand out (``postgres://``, ``postgresql://`` with ``sslmode``) and turn
    them into what SQLAlchemy's asyncpg driver expects."""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    parts = urlsplit(url.strip())
    scheme = parts.scheme
    if scheme in ("postgres", "postgresql"):
        scheme = "postgresql+asyncpg"
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    if scheme == "postgresql+asyncpg":
        sslmode = query.pop("sslmode", None)
        if sslmode and "ssl" not in query and sslmode != "disable":
            query["ssl"] = "require" if sslmode in ("require", "prefer", "allow") else sslmode
        for unsupported in ("channel_binding", "options", "target_session_attrs"):
            query.pop(unsupported, None)
        # PgBouncer in transaction mode (e.g. hosts with "-pooler") cannot use cached prepared statements.
        if "pooler" in (parts.hostname or "") or "pgbouncer" in query:
            query.pop("pgbouncer", None)
            query.setdefault("prepared_statement_cache_size", "0")
    return urlunsplit((scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


@lru_cache
def get_settings() -> Settings:
    return Settings()
