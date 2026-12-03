"""An in-memory stand-in for the parts of the GitHub REST API that ACOS uses.

Used by the tests (through ``httpx.ASGITransport``) and for local demos without a GitHub account::

    uv run python -m tests.fake_github --port 8765   # then set GITHUB_API_URL=http://127.0.0.1:8765

Repositories, blobs, trees, commits, refs and pull requests are kept in memory. CI is simulated per commit:
the first status poll reports "in_progress"; the next one reports the result of really running the repository's
tests (``pytest`` for Python repositories, ``node --test`` for Node ones, and for a browser app under web/ the
platform's web check plus the app's own tests) on the commit's files. ``state.fail_runs`` forces the next N pull
request CI runs to fail, to exercise the fix loop.

GitHub Pages is simulated too: enabling Pages publishes the branch, the first build-status poll for a new commit
reports "building" and the next "built". Published sites are served at ``/pages-site/<owner>/<repo>/`` (no token
needed), so a browser can load a landing page and submit its waitlist form.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import itertools
import json
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response

VALID_PREFIX = "ghp_test"


@dataclass
class Repo:
    owner: str
    name: str
    private: bool
    description: str
    refs: dict[str, str] = field(default_factory=dict)
    pulls: dict[int, dict[str, Any]] = field(default_factory=dict)
    pages: dict[str, Any] | None = None  # {"branch": ..., "polls": {commit: n}}

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"


@dataclass
class State:
    login: str = "acos-test"
    scopes: str | None = None  # set to e.g. "repo" to mimic a classic token's X-OAuth-Scopes header
    run_tests: bool = True
    fail_runs: int = 0
    repos: dict[str, Repo] = field(default_factory=dict)
    blobs: dict[str, bytes] = field(default_factory=dict)
    trees: dict[str, dict[str, str]] = field(default_factory=dict)  # tree sha -> {path: blob sha}
    commits: dict[str, dict[str, Any]] = field(default_factory=dict)
    ci: dict[str, dict[str, Any]] = field(default_factory=dict)  # commit sha -> {polls, conclusion, log, id}
    ids: itertools.count = field(default_factory=lambda: itertools.count(1000))
    requests: list[str] = field(default_factory=list)
    # Where published Pages sites live; {owner} and {repo} are filled in.
    pages_url: str = "https://{owner}.github.example/{repo}/"
    pages_error: str | None = None  # set to make the next Pages build fail with this message

    # --- helpers ----------------------------------------------------------------------------------

    def put_blob(self, data: bytes) -> str:
        sha = hashlib.sha1(b"blob" + data).hexdigest()
        self.blobs[sha] = data
        return sha

    def put_tree(self, entries: dict[str, str]) -> str:
        sha = hashlib.sha1(b"tree" + json.dumps(sorted(entries.items())).encode()).hexdigest()
        self.trees[sha] = dict(entries)
        return sha

    def put_commit(self, tree: str, parents: list[str], message: str) -> str:
        sha = hashlib.sha1(f"commit{tree}{parents}{message}{next(self.ids)}".encode()).hexdigest()
        self.commits[sha] = {"tree": tree, "parents": parents, "message": message}
        return sha

    def files(self, commit_sha: str) -> dict[str, bytes]:
        tree = self.trees[self.commits[commit_sha]["tree"]]
        return {path: self.blobs[blob] for path, blob in tree.items()}

    def pr_for_head(self, repo: Repo, sha: str) -> dict | None:
        return next((p for p in repo.pulls.values() if p["state"] == "open" and repo.refs.get(p["head"]) == sha),
                    None)


def _run_ci(files: dict[str, bytes]) -> tuple[str, str]:
    """Run the repository's tests on these files, like the generated workflow would."""
    work = Path(tempfile.mkdtemp(prefix="fake-ci-"))
    try:
        for path, data in files.items():
            target = work / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        node = shutil.which("node")
        steps: list[tuple[list[str], Path]] = []
        if "requirements.txt" in files:
            steps.append(([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], work))
        elif "package.json" in files and node:
            steps.append(([node, "--test"], work))
        if "web/package.json" in files and node:  # the app's workflow (web.yml)
            if ".github/acos/check-web.mjs" in files:
                steps.append(([node, ".github/acos/check-web.mjs", "web"], work))
            steps.append(([node, "--test"], work / "web"))
        if not steps:
            return "success", "no tests configured"
        log = ""
        for cmd, cwd in steps:
            proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=120,
                                  env={"PATH": "/usr/bin:/bin", "HOME": str(work)})
            log += f"$ {' '.join(cmd[-3:])}\n{proc.stdout}{proc.stderr}"
            if proc.returncode != 0:
                return "failure", log[-6000:]
        return "success", log[-6000:]
    finally:
        shutil.rmtree(work, ignore_errors=True)


def create_app(state: State | None = None) -> FastAPI:
    state = state or State()
    app = FastAPI()
    app.state.github = state

    def error(status: int, message: str) -> JSONResponse:
        return JSONResponse({"message": message}, status_code=status)

    @app.middleware("http")
    async def auth(request: Request, call_next):
        state.requests.append(f"{request.method} {request.url.path}")
        if request.url.path.startswith("/pages-site/"):
            return await call_next(request)
        header = request.headers.get("authorization", "")
        if not header.startswith(f"Bearer {VALID_PREFIX}"):
            return error(401, "Bad credentials")
        return await call_next(request)

    def repo_or_404(owner: str, name: str) -> Repo | JSONResponse:
        repo = state.repos.get(f"{owner}/{name}".lower())
        return repo if repo else error(404, "Not Found")

    def repo_json(repo: Repo) -> dict:
        return {"full_name": repo.full_name, "name": repo.name, "private": repo.private,
                "html_url": f"https://github.example/{repo.full_name}", "default_branch": "main",
                "description": repo.description}

    @app.get("/user")
    async def user():
        headers = {"X-OAuth-Scopes": state.scopes} if state.scopes is not None else {}
        return JSONResponse({"login": state.login, "id": 1}, headers=headers)

    async def _create(owner: str, request: Request):
        body = await request.json()
        key = f"{owner}/{body['name']}".lower()
        if key in state.repos:
            return error(422, "Repository creation failed: name already exists on this account")
        repo = Repo(owner=owner, name=body["name"], private=bool(body.get("private")),
                    description=body.get("description", ""))
        readme = state.put_blob(f"# {body['name']}\n".encode())
        repo.refs["main"] = state.put_commit(state.put_tree({"README.md": readme}), [], "Initial commit")
        state.repos[key] = repo
        return JSONResponse(repo_json(repo), status_code=201)

    @app.post("/user/repos")
    async def create_user_repo(request: Request):
        return await _create(state.login, request)

    @app.post("/orgs/{org}/repos")
    async def create_org_repo(org: str, request: Request):
        return await _create(org, request)

    @app.get("/repos/{owner}/{name}")
    async def get_repo(owner: str, name: str):
        repo = repo_or_404(owner, name)
        return repo if isinstance(repo, JSONResponse) else repo_json(repo)

    @app.get("/repos/{owner}/{name}/git/ref/heads/{branch:path}")
    async def get_ref(owner: str, name: str, branch: str):
        repo = repo_or_404(owner, name)
        if isinstance(repo, JSONResponse):
            return repo
        if branch not in repo.refs:
            return error(404, "Not Found")
        return {"ref": f"refs/heads/{branch}", "object": {"sha": repo.refs[branch], "type": "commit"}}

    @app.get("/repos/{owner}/{name}/git/commits/{sha}")
    async def get_commit(owner: str, name: str, sha: str):
        commit = state.commits.get(sha)
        return {"sha": sha, "tree": {"sha": commit["tree"]}, "message": commit["message"]} if commit else \
            error(404, "Not Found")

    @app.get("/repos/{owner}/{name}/git/trees/{sha}")
    async def get_tree(owner: str, name: str, sha: str):
        tree = state.trees.get(sha)
        if tree is None:
            return error(404, "Not Found")
        return {"sha": sha, "truncated": False, "tree": [
            {"path": p, "type": "blob", "sha": b, "size": len(state.blobs[b]), "mode": "100644"}
            for p, b in sorted(tree.items())]}

    @app.get("/repos/{owner}/{name}/git/blobs/{sha}")
    async def get_blob(owner: str, name: str, sha: str):
        data = state.blobs.get(sha)
        if data is None:
            return error(404, "Not Found")
        return {"sha": sha, "encoding": "base64", "content": base64.b64encode(data).decode(), "size": len(data)}

    @app.post("/repos/{owner}/{name}/git/blobs")
    async def post_blob(owner: str, name: str, request: Request):
        body = await request.json()
        data = base64.b64decode(body["content"]) if body.get("encoding") == "base64" else body["content"].encode()
        return JSONResponse({"sha": state.put_blob(data)}, status_code=201)

    @app.post("/repos/{owner}/{name}/git/trees")
    async def post_tree(owner: str, name: str, request: Request):
        body = await request.json()
        entries = dict(state.trees.get(body.get("base_tree"), {}))
        for e in body["tree"]:
            if e["path"].startswith(".github/workflows/") and state.scopes is not None and \
                    "workflow" not in state.scopes:
                return error(404, "Resource not accessible: refusing to allow a token without `workflow` scope")
            if e.get("sha") is None:
                entries.pop(e["path"], None)
            else:
                entries[e["path"]] = e["sha"]
        return JSONResponse({"sha": state.put_tree(entries)}, status_code=201)

    @app.post("/repos/{owner}/{name}/git/commits")
    async def post_commit(owner: str, name: str, request: Request):
        body = await request.json()
        sha = state.put_commit(body["tree"], body["parents"], body["message"])
        return JSONResponse({"sha": sha}, status_code=201)

    @app.post("/repos/{owner}/{name}/git/refs")
    async def post_ref(owner: str, name: str, request: Request):
        repo = repo_or_404(owner, name)
        if isinstance(repo, JSONResponse):
            return repo
        body = await request.json()
        branch = body["ref"].removeprefix("refs/heads/")
        if branch in repo.refs:
            return error(422, "Reference already exists")
        repo.refs[branch] = body["sha"]
        return JSONResponse({"ref": body["ref"], "object": {"sha": body["sha"]}}, status_code=201)

    @app.patch("/repos/{owner}/{name}/git/refs/heads/{branch:path}")
    async def patch_ref(owner: str, name: str, branch: str, request: Request):
        repo = repo_or_404(owner, name)
        if isinstance(repo, JSONResponse):
            return repo
        if branch not in repo.refs:
            return error(422, "Reference does not exist")
        repo.refs[branch] = (await request.json())["sha"]
        return {"ref": f"refs/heads/{branch}", "object": {"sha": repo.refs[branch]}}

    @app.delete("/repos/{owner}/{name}/git/refs/heads/{branch:path}")
    async def delete_ref(owner: str, name: str, branch: str):
        repo = repo_or_404(owner, name)
        if isinstance(repo, JSONResponse):
            return repo
        repo.refs.pop(branch, None)
        return PlainTextResponse("", status_code=204)

    def pr_json(repo: Repo, pr: dict) -> dict:
        return {"number": pr["number"], "title": pr["title"], "state": pr["state"], "merged": pr["merged"],
                "html_url": f"https://github.example/{repo.full_name}/pull/{pr['number']}", "body": pr["body"],
                "head": {"ref": pr["head"], "sha": repo.refs.get(pr["head"], pr.get("merged_head"))},
                "base": {"ref": pr["base"]}}

    @app.post("/repos/{owner}/{name}/pulls")
    async def post_pull(owner: str, name: str, request: Request):
        repo = repo_or_404(owner, name)
        if isinstance(repo, JSONResponse):
            return repo
        body = await request.json()
        if body["head"] not in repo.refs:
            return error(422, "Validation Failed: head does not exist")
        if any(p["head"] == body["head"] and p["state"] == "open" for p in repo.pulls.values()):
            return error(422, "A pull request already exists")
        number = len(repo.pulls) + 1
        repo.pulls[number] = {"number": number, "title": body["title"], "body": body.get("body", ""),
                              "head": body["head"], "base": body["base"], "state": "open", "merged": False,
                              "base_sha": repo.refs[body["base"]]}
        return JSONResponse(pr_json(repo, repo.pulls[number]), status_code=201)

    @app.get("/repos/{owner}/{name}/pulls")
    async def list_pulls(owner: str, name: str, head: str = "", state_: str = "open"):
        repo = repo_or_404(owner, name)
        if isinstance(repo, JSONResponse):
            return repo
        branch = head.split(":", 1)[-1]
        return [pr_json(repo, p) for p in repo.pulls.values() if p["state"] == "open" and
                (not branch or p["head"] == branch)]

    @app.get("/repos/{owner}/{name}/pulls/{number}")
    async def get_pull(owner: str, name: str, number: int):
        repo = repo_or_404(owner, name)
        if isinstance(repo, JSONResponse):
            return repo
        pr = repo.pulls.get(number)
        return pr_json(repo, pr) if pr else error(404, "Not Found")

    def changed(repo: Repo, pr: dict) -> dict[str, tuple[str | None, str | None]]:
        base = state.trees[state.commits[pr["base_sha"]]["tree"]]
        head = state.trees[state.commits[repo.refs[pr["head"]]]["tree"]]
        return {p: (base.get(p), head.get(p)) for p in set(base) | set(head) if base.get(p) != head.get(p)}

    @app.get("/repos/{owner}/{name}/pulls/{number}/files")
    async def pull_files(owner: str, name: str, number: int):
        repo = repo_or_404(owner, name)
        if isinstance(repo, JSONResponse):
            return repo
        out = []
        for path, (old, new) in sorted(changed(repo, repo.pulls[number]).items()):
            status = "added" if old is None else "removed" if new is None else "modified"
            text = state.blobs[new].decode(errors="replace") if new else ""
            out.append({"filename": path, "status": status,
                        "patch": "\n".join("+" + line for line in text.splitlines())})
        return out

    @app.put("/repos/{owner}/{name}/pulls/{number}/merge")
    async def merge_pull(owner: str, name: str, number: int, request: Request):
        repo = repo_or_404(owner, name)
        if isinstance(repo, JSONResponse):
            return repo
        pr = repo.pulls.get(number)
        body = await request.json()
        if pr is None or pr["state"] != "open":
            return error(405, "Pull Request is not mergeable")
        if body.get("sha") and body["sha"] != repo.refs[pr["head"]]:
            return error(409, "Head branch was modified. Review and try the merge again.")
        tree = dict(state.trees[state.commits[repo.refs[pr["base"]]]["tree"]])
        for path, (_, new) in changed(repo, pr).items():
            if new is None:
                tree.pop(path, None)
            else:
                tree[path] = new
        sha = state.put_commit(state.put_tree(tree), [repo.refs[pr["base"]]], body.get("commit_title", "Merge"))
        repo.refs[pr["base"]] = sha
        pr.update(state="closed", merged=True, merged_head=repo.refs[pr["head"]])
        return {"sha": sha, "merged": True, "message": "Pull Request successfully merged"}

    @app.get("/repos/{owner}/{name}/commits/{sha}/check-runs")
    async def check_runs(owner: str, name: str, sha: str):
        repo = repo_or_404(owner, name)
        if isinstance(repo, JSONResponse):
            return repo
        if sha not in state.commits:
            return error(422, "No commit found for SHA")
        run = state.ci.setdefault(sha, {"polls": 0, "id": next(state.ids)})
        run["polls"] += 1
        url = f"https://github.example/{repo.full_name}/actions/runs/{run['id']}"
        if run["polls"] == 1:
            return {"total_count": 1, "check_runs": [
                {"id": run["id"], "name": "test", "status": "in_progress", "conclusion": None, "html_url": url}]}
        if "conclusion" not in run:
            if state.pr_for_head(repo, sha) is not None and state.fail_runs > 0:
                state.fail_runs -= 1
                run["conclusion"], run["log"] = "failure", "E   AssertionError: forced failure for testing\n1 failed"
            elif state.run_tests:
                run["conclusion"], run["log"] = _run_ci(state.files(sha))
            else:
                run["conclusion"], run["log"] = "success", "ok"
        return {"total_count": 1, "check_runs": [
            {"id": run["id"], "name": "test", "status": "completed", "conclusion": run["conclusion"],
             "html_url": url}]}

    def pages_json(repo: Repo) -> dict:
        url = state.pages_url.format(owner=repo.owner.lower(), repo=repo.name)
        head = repo.refs.get(repo.pages["branch"])
        polls = repo.pages["polls"].get(head, 0)
        return {"url": f"/repos/{repo.full_name}/pages", "html_url": url, "build_type": "legacy",
                "status": "built" if polls >= 2 else "building",
                "source": {"branch": repo.pages["branch"], "path": "/"}, "public": True}

    @app.post("/repos/{owner}/{name}/pages")
    async def enable_pages(owner: str, name: str, request: Request):
        repo = repo_or_404(owner, name)
        if isinstance(repo, JSONResponse):
            return repo
        if repo.private:
            return error(422, "Your current plan does not support GitHub Pages for this repository.")
        if repo.pages is not None:
            return error(409, "GitHub Pages is already enabled.")
        body = await request.json()
        repo.pages = {"branch": body["source"]["branch"], "polls": {}}
        return JSONResponse(pages_json(repo), status_code=201)

    @app.get("/repos/{owner}/{name}/pages")
    async def get_pages(owner: str, name: str):
        repo = repo_or_404(owner, name)
        if isinstance(repo, JSONResponse):
            return repo
        return pages_json(repo) if repo.pages is not None else error(404, "Not Found")

    @app.post("/repos/{owner}/{name}/pages/builds")
    async def request_pages_build(owner: str, name: str):
        repo = repo_or_404(owner, name)
        if isinstance(repo, JSONResponse):
            return repo
        if repo.pages is None:
            return error(404, "Not Found")
        return JSONResponse({"url": f"/repos/{repo.full_name}/pages/builds/latest", "status": "queued"},
                            status_code=201)

    @app.get("/repos/{owner}/{name}/pages/builds/latest")
    async def latest_pages_build(owner: str, name: str):
        repo = repo_or_404(owner, name)
        if isinstance(repo, JSONResponse):
            return repo
        if repo.pages is None:
            return error(404, "Not Found")
        head = repo.refs.get(repo.pages["branch"])
        polls = repo.pages["polls"][head] = repo.pages["polls"].get(head, 0) + 1
        if state.pages_error and polls >= 2:
            return {"status": "errored", "error": {"message": state.pages_error}, "commit": head}
        return {"status": "built" if polls >= 2 else "building", "error": {"message": None}, "commit": head}

    @app.get("/pages-site/{owner}/{name}/{path:path}")
    async def pages_site(owner: str, name: str, path: str):
        repo = state.repos.get(f"{owner}/{name}".lower())
        if repo is None or repo.pages is None:
            return PlainTextResponse("404: no Pages site here", status_code=404)
        files = state.files(repo.refs[repo.pages["branch"]])
        if not path or path.endswith("/"):
            path += "index.html"
        elif path not in files and f"{path}/index.html" in files:  # GitHub Pages redirects a folder to its slash
            return Response(status_code=301, headers={"Location": f"/pages-site/{owner}/{name}/{path}/"})
        data = files.get(path)
        if data is None:
            return PlainTextResponse("404: not found", status_code=404)
        types = {".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript",
                 ".mjs": "text/javascript", ".json": "application/json", ".svg": "image/svg+xml",
                 ".webmanifest": "application/manifest+json"}
        kind = next((t for ext, t in types.items() if path.endswith(ext)), "text/plain")
        return Response(data, media_type=kind)

    @app.get("/repos/{owner}/{name}/actions/jobs/{job_id}/logs")
    async def job_logs(owner: str, name: str, job_id: int):
        run = next((r for r in state.ci.values() if r["id"] == job_id), None)
        return PlainTextResponse(run.get("log", "") if run else "", status_code=200 if run else 404)

    return app


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    print(f"Fake GitHub on http://127.0.0.1:{args.port} - use any token starting with '{VALID_PREFIX}'")
    state = State(pages_url=f"http://127.0.0.1:{args.port}/pages-site/{{owner}}/{{repo}}/")
    uvicorn.run(create_app(state), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
