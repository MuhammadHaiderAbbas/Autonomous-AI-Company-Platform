"""Test fixtures. Tests run against a real PostgreSQL database (row-level security cannot be faked) that is
recreated for every test session. Set TEST_DATABASE_URL to point somewhere other than the default."""

from __future__ import annotations

import asyncio
import os
import uuid
from urllib.parse import urlparse

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://acos:acos@localhost:5432/acos_test"
)
# Set TEST_DATABASE_SCHEMA (e.g. "acos") to run everything in a dedicated schema, as on a shared Supabase project.
TEST_DATABASE_SCHEMA = os.environ.get("TEST_DATABASE_SCHEMA", "")
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["DATABASE_SCHEMA"] = TEST_DATABASE_SCHEMA
os.environ["ALLOW_REGISTRATION"] = "true"
os.environ["AI_ROUTE_STRATEGIC"] = "mock:mock-strategic"
os.environ["AI_ROUTE_ECONOMY"] = "mock:mock-economy"
os.environ["RESEARCH_PROVIDERS"] = "hackernews,github,stackexchange"
os.environ["TASK_RETRY_BACKOFF_SECONDS"] = "0"
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["CI_POLL_SECONDS"] = "0"
os.environ["PAGES_POLL_SECONDS"] = "0"
os.environ["GITHUB_API_URL"] = "http://fake-github.test"
os.environ["STRIPE_API_URL"] = "http://fake-stripe.test"
os.environ["SECRETS_KEY"] = "test-secrets-key"

import asyncpg  # noqa: E402
import httpx  # noqa: E402
import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402

from app.ai.gateway import AIGateway  # noqa: E402
from app.build import github  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.main import app  # noqa: E402
from app.orchestration.engine import Engine  # noqa: E402
from app.orchestration.worker import Worker  # noqa: E402
from app.research.sources import ResearchClient  # noqa: E402
from app.revenue import stripe  # noqa: E402
from tests import fake_stripe  # noqa: E402
from tests.fake_github import State, create_app  # noqa: E402

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _plain_dsn(url: str, database: str | None = None) -> str:
    parsed = urlparse(url.replace("+asyncpg", ""))
    if database:
        parsed = parsed._replace(path=f"/{database}")
    return parsed.geturl()


async def _recreate_database() -> None:
    name = urlparse(TEST_DATABASE_URL).path.lstrip("/")
    conn = await asyncpg.connect(_plain_dsn(TEST_DATABASE_URL, "postgres"))
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await conn.execute(f'CREATE DATABASE "{name}"')
    finally:
        await conn.close()
    if TEST_DATABASE_SCHEMA:
        conn = await asyncpg.connect(_plain_dsn(TEST_DATABASE_URL))
        try:
            await conn.execute(f"CREATE SCHEMA {TEST_DATABASE_SCHEMA}")
        finally:
            await conn.close()


@pytest.fixture(scope="session", autouse=True)
def database() -> None:
    asyncio.run(_recreate_database())
    cfg = Config(os.path.join(BACKEND_DIR, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(BACKEND_DIR, "migrations"))
    cfg.attributes["database_url"] = TEST_DATABASE_URL
    command.upgrade(cfg, "head")


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test/api/v1") as http:
        yield http


@pytest.fixture
def fake_github():
    """Route every GitHub client to an in-memory fake; yields its state."""
    state = State()
    github.use_transport(httpx.ASGITransport(app=create_app(state)))
    yield state
    github.use_transport(None)


@pytest.fixture
def fake_stripe_state():
    """Route every Stripe client to an in-memory fake; yields its state."""
    state = fake_stripe.State()
    stripe.use_transport(httpx.ASGITransport(app=fake_stripe.create_app(state)))
    yield state
    stripe.use_transport(None)


async def register(client: httpx.AsyncClient, email: str | None = None) -> dict[str, str]:
    email = email or f"owner-{uuid.uuid4().hex[:10]}@example.com"
    r = await client.post("/auth/register", json={"email": email, "password": "correct horse battery"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def create_company(client: httpx.AsyncClient, headers: dict, **overrides) -> dict:
    body = {"name": overrides.pop("name", f"Company {uuid.uuid4().hex[:6]}"), "ai_budget_limit": "5"}
    body.update(overrides)
    r = await client.post("/companies", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


# --- Fake research APIs -------------------------------------------------------------------------------


def research_handler(providers: set[str] | None = None, fail: bool = False, inject: str | None = None):
    """httpx MockTransport handler mimicking the Hacker News, GitHub (repositories and issues), Stack Exchange and
    npm search APIs."""
    providers = providers or {"hackernews", "github", "stackexchange", "github_issues", "npm"}

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        q = request.url.params.get("query") or request.url.params.get("q") or request.url.params.get("text") or "x"
        q = q.replace(" is:issue is:open", "")
        slug = q.replace(" ", "-")[:30]
        if fail:
            return httpx.Response(503, json={"error": "unavailable"})
        if "algolia" in host:
            if "hackernews" not in providers:
                return httpx.Response(403)
            return httpx.Response(200, json={"hits": [
                {"objectID": f"{slug}-{i}", "title": inject or f"Ask HN: how do you handle {q}? ({i})",
                 "url": f"https://example.com/{slug}/{i}", "points": 120 - i, "num_comments": 80 - i,
                 "created_at_i": 1767225600} for i in range(3)]})
        if "github" in host and request.url.path == "/search/issues":
            if "github_issues" not in providers:
                return httpx.Response(403)
            return httpx.Response(200, json={"items": [
                {"html_url": f"https://github.com/example/{slug}/issues/{i + 1}",
                 "repository_url": f"https://api.github.com/repos/example/{slug}",
                 "title": f"Feature request: {q} alerts by email ({i})", "body": f"We need {q} <b>badly</b>.",
                 "comments": 30 - i, "reactions": {"total_count": 60 - i, "+1": 50 - i},
                 "created_at": "2026-06-01T00:00:00Z"} for i in range(3)]})
        if "npmjs" in host:
            if "npm" not in providers:
                return httpx.Response(403)
            return httpx.Response(200, json={"objects": [
                {"package": {"name": f"{slug}-{i}", "description": f"{q} for Node.js", "keywords": [q, "cli"],
                             "date": "2026-10-01T00:00:00.000Z", "links": {"npm": f"https://www.npmjs.com/package/{slug}-{i}"},
                             "publisher": {"username": "someone", "email": "someone@example.com"},
                             "maintainers": [{"username": "someone", "email": "someone@example.com"}]},
                 "downloads": {"monthly": 40000 - i, "weekly": 9000}, "dependents": "12",
                 "updated": "2026-11-01T00:00:00.000Z"} for i in range(3)]})
        if "github" in host:
            if "github" not in providers:
                return httpx.Response(403)
            return httpx.Response(200, json={"items": [
                {"html_url": f"https://github.com/example/{slug}-{i}", "full_name": f"example/{slug}-{i}",
                 "description": f"Open-source {q} tool", "stargazers_count": 900 - i, "forks_count": 40,
                 "open_issues_count": 12, "pushed_at": "2026-11-01T00:00:00Z",
                 "created_at": "2024-01-01T00:00:00Z"} for i in range(3)]})
        if "stackexchange" in host:
            if "stackexchange" not in providers:
                return httpx.Response(403)
            return httpx.Response(200, json={"items": [
                {"link": f"https://stackoverflow.com/q/{abs(hash(slug)) % 10000}{i}",
                 "title": f"How to monitor {q} &amp; get alerts", "tags": ["monitoring", "devops"],
                 "score": 50 - i, "answer_count": 3, "view_count": 12000, "is_answered": True,
                 "creation_date": 1700000000} for i in range(3)]})
        return httpx.Response(404)

    return handler


def make_worker(gateway: AIGateway | None = None, **handler_kwargs) -> Worker:
    research = ResearchClient(get_settings(), transport=httpx.MockTransport(research_handler(**handler_kwargs)))
    return Worker(engine=Engine(gateway or AIGateway(), research), worker_id=f"test-{uuid.uuid4().hex[:6]}")
