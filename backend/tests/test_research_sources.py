"""The GitHub issues and npm research sources, and how independent evidence is counted."""

from __future__ import annotations

import uuid

import httpx

from app.ai.gateway import AIGateway
from app.config import Settings
from app.orchestration.engine import Engine
from app.orchestration.worker import Worker
from app.research.sources import ResearchClient, site
from tests.conftest import create_company, register, research_handler

ALL = "hackernews,github,stackexchange,github_issues,npm"


def _client(providers: str = ALL, seen: list[httpx.Request] | None = None) -> ResearchClient:
    handler = research_handler(providers=set(providers.split(",")))

    def recording(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return handler(request)

    return ResearchClient(Settings(research_providers=providers), transport=httpx.MockTransport(recording))


async def test_github_issues_are_open_issues_ranked_by_thumbs_up():
    seen: list[httpx.Request] = []
    hits = await _client(seen=seen).search("github_issues", "cron monitoring")
    params = seen[0].url.params
    assert seen[0].url.path == "/search/issues"
    assert params["q"] == "cron monitoring is:issue is:open" and params["sort"] == "reactions-+1"
    assert len(hits) == 3 and {h.provider for h in hits} == {"github_issues"}
    first = hits[0]
    assert first.url == "https://github.com/example/cron-monitoring/issues/1"
    assert first.metrics == {"thumbs_up": 50, "reactions": 60, "comments": 30, "repository": "example/cron-monitoring"}
    assert first.snippet == "example/cron-monitoring: We need cron monitoring badly ."
    assert first.published_at is not None


async def test_npm_packages_keep_usage_but_no_personal_data():
    seen: list[httpx.Request] = []
    hits = await _client(seen=seen).search("npm", "cron monitoring")
    assert seen[0].url.host == "registry.npmjs.org" and seen[0].url.params["text"] == "cron monitoring"
    first = hits[0]
    assert first.title == "cron-monitoring-0" and first.url == "https://www.npmjs.com/package/cron-monitoring-0"
    assert first.metrics["monthly_downloads"] == 40000 and first.metrics["dependents"] == 12
    assert "keywords: cron monitoring, cli" in first.snippet
    assert all("@" not in repr(hit) and "someone" not in repr(hit) for hit in hits)  # no maintainer or publisher


async def test_new_sources_can_be_switched_off():
    client = _client("hackernews,github")
    assert client.enabled_providers() == ["hackernews", "github"]
    assert site("github_issues") == site("github") == "github" and site("npm") == "npm"


async def _run(client: httpx.AsyncClient, providers: str, **company) -> tuple[dict, str, dict]:
    owner = await register(client)
    cid = (await create_company(client, owner, **company))["id"]
    await client.post(f"/companies/{cid}/start", headers=owner, json={})
    worker = Worker(engine=Engine(AIGateway(), _client(providers)), worker_id=f"test-{uuid.uuid4().hex[:6]}")
    await worker.drain()
    return owner, cid, (await client.get(f"/companies/{cid}", headers=owner)).json()


async def test_github_repositories_and_issues_are_one_independent_source(client):
    owner, cid, company = await _run(client, "github,github_issues", settings={"max_research_rounds": 1})
    assert company["pause_reason"] == "awaiting_owner" and company["stage"] != "build_ready"
    opportunities = (await client.get(f"/companies/{cid}/opportunities", headers=owner)).json()
    assert opportunities and all(o["distinct_providers"] == 1 and not o["qualifies"] for o in opportunities)
    cited = {e["provider"] for o in opportunities for e in o["evidence"]}
    assert cited == {"github", "github_issues"}  # both cited, still one site


async def test_issues_and_npm_together_are_enough_evidence(client):
    owner, cid, company = await _run(client, "github_issues,npm")
    assert company["stage"] == "build_ready"
    sources = (await client.get(f"/companies/{cid}/sources", headers=owner)).json()
    assert {s["provider"] for s in sources} == {"github_issues", "npm"}
