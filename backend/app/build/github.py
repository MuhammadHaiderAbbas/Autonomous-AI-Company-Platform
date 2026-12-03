"""A small GitHub REST client for the build and launch phases: repositories, commits (Git Data API), pull
requests, check runs, job logs, merges and GitHub Pages. The token never appears in errors or logs."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from app.config import get_settings

API_VERSION = "2022-11-28"

# Tests (and local demos) can route every client to a fake GitHub app instead of the network.
_transport_override: httpx.AsyncBaseTransport | None = None


def use_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    global _transport_override
    _transport_override = transport


class GitHubError(Exception):
    """A GitHub API failure. ``retryable`` is true for outages and rate limits."""

    def __init__(self, message: str, status: int = 0, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


@dataclass
class FileWrite:
    path: str
    content: str | None  # None deletes the file


def _explain(status: int, message: str, method: str, path: str) -> str:
    where = f"{method} {path.split('?')[0]}"
    if status == 401:
        return f"GitHub rejected the token (401) on {where}. Reconnect GitHub in Integrations."
    if "/pages" in path and (status == 403 or (status == 404 and method != "GET")):
        return ("The GitHub token is not allowed to manage GitHub Pages. Give it the Pages (read and write) "
                f"permission. ({where})")
    if "workflow" in message.lower() and status in (403, 404, 422):
        return ("The GitHub token is not allowed to write workflow files. Give it the Workflows "
                f"(read and write) permission, or the classic 'workflow' scope. ({where})")
    if status == 403 and "rate limit" in message.lower():
        return f"GitHub rate limit reached on {where}; will retry."
    if status in (403, 404):
        return (f"GitHub refused {where} ({status}: {message}). Check that the token can access this "
                "repository with the permissions listed in Integrations.")
    return f"GitHub error on {where} ({status}): {message}"


class GitHub:
    def __init__(self, token: str, api_url: str | None = None, transport: httpx.AsyncBaseTransport | None = None):
        settings = get_settings()
        self._client = httpx.AsyncClient(
            base_url=(api_url or settings.github_api_url).rstrip("/"),
            timeout=settings.github_timeout_seconds,
            transport=transport or _transport_override,
            follow_redirects=True,  # job logs redirect to storage; httpx drops Authorization across origins
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": API_VERSION,
                "User-Agent": "acos-agent/0.3",
            },
        )

    async def __aenter__(self) -> GitHub:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._client.aclose()

    async def _call(self, method: str, path: str, *, json: Any = None, params: dict | None = None,
                    ok: tuple[int, ...] = (200, 201)) -> httpx.Response:
        try:
            response = await self._client.request(method, path, json=json, params=params)
        except httpx.HTTPError as exc:
            raise GitHubError(f"Could not reach GitHub ({type(exc).__name__})", retryable=True) from exc
        if response.status_code in ok:
            return response
        try:
            message = str(response.json().get("message", ""))[:300]
        except ValueError:
            message = response.text[:300]
        status = response.status_code
        retryable = status >= 500 or status == 429 or (status == 403 and "rate limit" in message.lower())
        raise GitHubError(_explain(status, message, method, path), status=status, retryable=retryable)

    # --- identity and repositories ---------------------------------------------------------------

    async def viewer(self) -> dict[str, Any]:
        return (await self._call("GET", "/user")).json()

    async def viewer_with_scopes(self) -> tuple[dict[str, Any], list[str] | None]:
        """The token's user, plus its OAuth scopes for classic tokens (None for fine-grained tokens)."""
        response = await self._call("GET", "/user")
        header = response.headers.get("x-oauth-scopes")
        scopes = None if header is None else [s.strip() for s in header.split(",") if s.strip()]
        return response.json(), scopes

    async def create_repo(self, name: str, *, description: str, private: bool, org: str | None = None) -> dict:
        path = f"/orgs/{quote(org)}/repos" if org else "/user/repos"
        body = {"name": name, "description": description[:350], "private": private, "auto_init": True,
                "has_wiki": False}
        return (await self._call("POST", path, json=body)).json()

    async def get_repo(self, full_name: str) -> dict:
        return (await self._call("GET", f"/repos/{full_name}")).json()

    # --- git data ---------------------------------------------------------------------------------

    async def branch_sha(self, full_name: str, branch: str) -> str | None:
        try:
            ref = (await self._call("GET", f"/repos/{full_name}/git/ref/heads/{quote(branch, safe='/')}")).json()
        except GitHubError as exc:
            if exc.status == 404:
                return None
            raise
        return ref["object"]["sha"]

    async def commit_tree_sha(self, full_name: str, commit_sha: str) -> str:
        return (await self._call("GET", f"/repos/{full_name}/git/commits/{commit_sha}")).json()["tree"]["sha"]

    async def tree(self, full_name: str, commit_sha: str) -> list[dict[str, Any]]:
        tree_sha = await self.commit_tree_sha(full_name, commit_sha)
        data = (await self._call("GET", f"/repos/{full_name}/git/trees/{tree_sha}", params={"recursive": "1"})).json()
        return [e for e in data.get("tree", []) if e.get("type") == "blob"]

    async def blob_text(self, full_name: str, blob_sha: str) -> str | None:
        data = (await self._call("GET", f"/repos/{full_name}/git/blobs/{blob_sha}")).json()
        raw = base64.b64decode(data.get("content", "")) if data.get("encoding") == "base64" else \
            str(data.get("content", "")).encode()
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return None

    async def commit_files(self, full_name: str, *, branch: str, base_sha: str, files: list[FileWrite],
                           message: str, create_branch: bool) -> str:
        """Create one commit on top of ``base_sha`` with the given file writes/deletes and point ``branch`` at
        it (creating the branch, or force-moving it). Returns the new commit sha."""
        base_tree = await self.commit_tree_sha(full_name, base_sha)
        entries = []
        for f in files:
            if f.content is None:
                entries.append({"path": f.path, "mode": "100644", "type": "blob", "sha": None})
                continue
            blob = (await self._call("POST", f"/repos/{full_name}/git/blobs", json={
                "content": base64.b64encode(f.content.encode()).decode(), "encoding": "base64"})).json()
            entries.append({"path": f.path, "mode": "100644", "type": "blob", "sha": blob["sha"]})
        tree = (await self._call("POST", f"/repos/{full_name}/git/trees",
                                 json={"base_tree": base_tree, "tree": entries})).json()
        commit = (await self._call("POST", f"/repos/{full_name}/git/commits",
                                   json={"message": message, "tree": tree["sha"], "parents": [base_sha]})).json()
        if create_branch:
            try:
                await self._call("POST", f"/repos/{full_name}/git/refs",
                                 json={"ref": f"refs/heads/{branch}", "sha": commit["sha"]})
                return commit["sha"]
            except GitHubError as exc:
                if exc.status != 422:  # 422: the branch already exists (a retried task) -> move it
                    raise
        await self._call("PATCH", f"/repos/{full_name}/git/refs/heads/{quote(branch, safe='/')}",
                         json={"sha": commit["sha"], "force": True})
        return commit["sha"]

    async def delete_branch(self, full_name: str, branch: str) -> None:
        try:
            await self._call("DELETE", f"/repos/{full_name}/git/refs/heads/{quote(branch, safe='/')}", ok=(204,))
        except GitHubError:
            pass  # cosmetic

    # --- pull requests ------------------------------------------------------------------------------

    async def open_pr(self, full_name: str, *, head: str, base: str, title: str, body: str) -> dict:
        try:
            return (await self._call("POST", f"/repos/{full_name}/pulls",
                                     json={"title": title, "head": head, "base": base, "body": body})).json()
        except GitHubError as exc:
            if exc.status != 422:
                raise
        owner = full_name.split("/")[0]
        existing = (await self._call("GET", f"/repos/{full_name}/pulls",
                                     params={"head": f"{owner}:{head}", "state": "open"})).json()
        if existing:
            return existing[0]
        raise GitHubError(f"Could not open a pull request from {head} into {base}", status=422)

    async def get_pr(self, full_name: str, number: int) -> dict:
        return (await self._call("GET", f"/repos/{full_name}/pulls/{number}")).json()

    async def pr_files(self, full_name: str, number: int) -> list[dict[str, Any]]:
        return (await self._call("GET", f"/repos/{full_name}/pulls/{number}/files",
                                 params={"per_page": "100"})).json()

    async def merge_pr(self, full_name: str, number: int, *, sha: str, title: str) -> dict:
        return (await self._call("PUT", f"/repos/{full_name}/pulls/{number}/merge",
                                 json={"merge_method": "squash", "sha": sha, "commit_title": title})).json()

    # --- CI -------------------------------------------------------------------------------------------

    async def check_runs(self, full_name: str, sha: str) -> list[dict[str, Any]]:
        data = (await self._call("GET", f"/repos/{full_name}/commits/{sha}/check-runs",
                                 params={"per_page": "100"})).json()
        return data.get("check_runs", [])

    async def job_log_tail(self, full_name: str, job_id: int, max_chars: int = 6000) -> str:
        try:
            text = (await self._call("GET", f"/repos/{full_name}/actions/jobs/{job_id}/logs")).text
        except GitHubError as exc:
            return f"(log unavailable: {exc})"
        return text[-max_chars:]

    # --- GitHub Pages -----------------------------------------------------------------------------------

    async def get_pages(self, full_name: str) -> dict[str, Any] | None:
        """The repository's Pages site, or None if Pages is not enabled."""
        response = await self._call("GET", f"/repos/{full_name}/pages", ok=(200, 404))
        return None if response.status_code == 404 else response.json()

    async def enable_pages(self, full_name: str, *, branch: str, path: str = "/") -> dict[str, Any]:
        """Publish ``branch`` (at ``path``) with GitHub Pages. Already enabled is not an error."""
        try:
            return (await self._call("POST", f"/repos/{full_name}/pages",
                                     json={"source": {"branch": branch, "path": path}})).json()
        except GitHubError as exc:
            if exc.status != 409:  # 409: Pages is already enabled for this repository
                raise
        site = await self.get_pages(full_name)
        if site is None:
            raise GitHubError(f"GitHub Pages could not be enabled for {full_name}", status=409)
        return site

    async def request_pages_build(self, full_name: str) -> None:
        try:
            await self._call("POST", f"/repos/{full_name}/pages/builds")
        except GitHubError as exc:
            if exc.retryable:
                raise  # anything else: a push to the published branch also starts a build

    async def latest_pages_build(self, full_name: str) -> dict[str, Any] | None:
        response = await self._call("GET", f"/repos/{full_name}/pages/builds/latest", ok=(200, 404))
        return None if response.status_code == 404 else response.json()  # 404: no build yet
