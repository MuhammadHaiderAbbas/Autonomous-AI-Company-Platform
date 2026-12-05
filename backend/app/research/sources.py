"""Market research sources.

Agents never browse freely. They propose search queries, and the platform runs them against a fixed set
of free public APIs. Every result is stored as a ``research_source`` row before an agent may cite it,
so evidence behind an opportunity always points to something the platform actually retrieved.

* Hacker News (Algolia search API): developer and founder discussions, launches, complaints.
* GitHub search API: existing open-source tools and how much traction they have (competition signal).
* Stack Exchange API: recurring technical problems people ask about (pain signal).
* GitHub issue search (``github_issues``): open feature requests and bug reports with the most thumbs-up, i.e. what
  users of existing tools ask for and do not get (pain signal, and a gap in the competition).
* npm registry search (``npm``): JavaScript packages in the space and how widely they are used (competition and
  demand signal). Only package data is kept: never maintainers' or publishers' names or email addresses.

GitHub repositories and GitHub issues are one site, so evidence from both counts as one independent provider.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

from app.config import Settings

_TAG_RE = re.compile(r"<[^>]+>")


@dataclass
class SourceHit:
    provider: str
    url: str
    title: str
    snippet: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)
    published_at: datetime | None = None


class ResearchError(Exception):
    pass


def clean_text(value: str | None, limit: int = 500) -> str:
    text = html.unescape(_TAG_RE.sub(" ", value or ""))
    return " ".join(text.split())[:limit]


# Providers that read the same site: their evidence is not independent.
SITES = {"github_issues": "github"}


def site(provider: str) -> str:
    """The site a provider reads, for counting independent evidence."""
    return SITES.get(provider, provider)


class ResearchClient:
    PROVIDERS = ("hackernews", "github", "stackexchange", "github_issues", "npm")

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self._transport = transport

    def enabled_providers(self) -> list[str]:
        return [p for p in self.settings.research_provider_list if p in self.PROVIDERS]

    async def search(self, provider: str, query: str) -> list[SourceHit]:
        if provider not in self.enabled_providers():
            raise ResearchError(f"research provider '{provider}' is not enabled")
        limit = self.settings.research_results_per_query
        headers = {"User-Agent": "acos-research/0.1"}
        if provider in ("github", "github_issues") and self.settings.github_token:
            headers["Authorization"] = f"Bearer {self.settings.github_token}"
        async with httpx.AsyncClient(
            timeout=self.settings.research_timeout_seconds, headers=headers, transport=self._transport
        ) as http:
            try:
                if provider == "hackernews":
                    return await self._hackernews(http, query, limit)
                if provider == "github":
                    return await self._github(http, query, limit)
                if provider == "github_issues":
                    return await self._github_issues(http, query, limit)
                if provider == "npm":
                    return await self._npm(http, query, limit)
                return await self._stackexchange(http, query, limit)
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                raise ResearchError(f"{provider} search failed: {exc}") from exc

    async def _hackernews(self, http: httpx.AsyncClient, query: str, limit: int) -> list[SourceHit]:
        r = await http.get(
            "https://hn.algolia.com/api/v1/search",
            params={"query": query, "tags": "story", "hitsPerPage": limit},
        )
        r.raise_for_status()
        hits = []
        for item in r.json().get("hits", []):
            object_id = item.get("objectID")
            discussion = f"https://news.ycombinator.com/item?id={object_id}"
            hits.append(
                SourceHit(
                    provider="hackernews",
                    url=discussion,
                    title=clean_text(item.get("title"), 300) or "(untitled)",
                    snippet=clean_text(item.get("story_text") or item.get("url") or ""),
                    metrics={"points": item.get("points") or 0, "comments": item.get("num_comments") or 0,
                             "link": item.get("url")},
                    published_at=_ts(item.get("created_at_i")),
                )
            )
        return hits

    async def _github(self, http: httpx.AsyncClient, query: str, limit: int) -> list[SourceHit]:
        r = await http.get(
            "https://api.github.com/search/repositories",
            params={"q": query, "sort": "stars", "order": "desc", "per_page": limit},
            headers={"Accept": "application/vnd.github+json"},
        )
        r.raise_for_status()
        hits = []
        for repo in r.json().get("items", []):
            hits.append(
                SourceHit(
                    provider="github",
                    url=repo["html_url"],
                    title=clean_text(repo.get("full_name"), 300),
                    snippet=clean_text(repo.get("description")),
                    metrics={"stars": repo.get("stargazers_count", 0), "forks": repo.get("forks_count", 0),
                             "open_issues": repo.get("open_issues_count", 0), "pushed_at": repo.get("pushed_at")},
                    published_at=_iso(repo.get("created_at")),
                )
            )
        return hits

    async def _stackexchange(self, http: httpx.AsyncClient, query: str, limit: int) -> list[SourceHit]:
        r = await http.get(
            "https://api.stackexchange.com/2.3/search/advanced",
            params={"order": "desc", "sort": "votes", "q": query, "site": "stackoverflow", "pagesize": limit},
        )
        r.raise_for_status()
        hits = []
        for q in r.json().get("items", []):
            hits.append(
                SourceHit(
                    provider="stackexchange",
                    url=q["link"],
                    title=clean_text(q.get("title"), 300),
                    snippet=", ".join(q.get("tags", [])[:6]),
                    metrics={"score": q.get("score", 0), "answers": q.get("answer_count", 0),
                             "views": q.get("view_count", 0), "answered": q.get("is_answered", False)},
                    published_at=_ts(q.get("creation_date")),
                )
            )
        return hits


    async def _github_issues(self, http: httpx.AsyncClient, query: str, limit: int) -> list[SourceHit]:
        r = await http.get(
            "https://api.github.com/search/issues",
            params={"q": f"{query} is:issue is:open", "sort": "reactions-+1", "order": "desc", "per_page": limit},
            headers={"Accept": "application/vnd.github+json"},
        )
        r.raise_for_status()
        hits = []
        for issue in r.json().get("items", []):
            if issue.get("pull_request"):
                continue
            repo = "/".join((issue.get("repository_url") or "").rstrip("/").split("/")[-2:])
            reactions = issue.get("reactions") or {}
            hits.append(
                SourceHit(
                    provider="github_issues",
                    url=issue["html_url"],
                    title=clean_text(issue.get("title"), 300) or "(untitled)",
                    snippet=clean_text(f"{repo}: {issue.get('body') or ''}"),
                    metrics={"thumbs_up": reactions.get("+1", 0), "reactions": reactions.get("total_count", 0),
                             "comments": issue.get("comments", 0), "repository": repo},
                    published_at=_iso(issue.get("created_at")),
                )
            )
        return hits

    async def _npm(self, http: httpx.AsyncClient, query: str, limit: int) -> list[SourceHit]:
        r = await http.get("https://registry.npmjs.org/-/v1/search", params={"text": query, "size": limit})
        r.raise_for_status()
        hits = []
        for result in r.json().get("objects", []):
            package = result["package"]
            name = clean_text(package.get("name"), 214)
            downloads = result.get("downloads") or {}
            keywords = [clean_text(k, 40) for k in (package.get("keywords") or [])[:6] if isinstance(k, str)]
            hits.append(
                SourceHit(
                    provider="npm",
                    url=(package.get("links") or {}).get("npm") or f"https://www.npmjs.com/package/{name}",
                    title=name,
                    snippet=clean_text(" ".join(filter(None, [package.get("description") or "",
                                                              f"(keywords: {', '.join(keywords)})" if keywords
                                                              else ""]))),
                    metrics={"monthly_downloads": downloads.get("monthly", 0) if isinstance(downloads, dict) else 0,
                             "dependents": _int(result.get("dependents")), "updated": result.get("updated")},
                    published_at=_iso(package.get("date")),
                )
            )
        return hits


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _ts(value: Any) -> datetime | None:
    return datetime.fromtimestamp(int(value), tz=UTC) if value else None


def _iso(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
