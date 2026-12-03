"""Guards and context for agent-written code: which paths an agent may change, how big a change may be, and
which repository files are shown to the model."""

from __future__ import annotations

import posixpath
import re
from typing import Any

from app.build.github import FileWrite, GitHub
from app.config import get_settings

PROTECTED_PREFIXES = (".github/", ".git/")
TEXT_SUFFIXES = (
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".json", ".md", ".txt", ".toml", ".yml", ".yaml", ".cfg",
    ".ini", ".html", ".css", ".sql", ".sh", ".env.example", ".gitignore",
)
_BRANCH_SAFE = re.compile(r"[^a-z0-9-]+")
REPO_NAME = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


class ChangeRejected(Exception):
    pass


def branch_name(index: int, title: str) -> str:
    slug = _BRANCH_SAFE.sub("-", title.lower()).strip("-")[:40] or "change"
    return f"acos/{index + 1:02d}-{slug}"


def repo_name(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9._-]+", "-", name.strip().lower()).strip("-.")[:80]
    return cleaned or "acos-product"


def validate_changes(files: list[Any]) -> list[FileWrite]:
    """Check an agent's change set. Raises ChangeRejected with a reason the agent can act on."""
    settings = get_settings()
    if not files:
        raise ChangeRejected("The change set is empty.")
    if len(files) > settings.max_files_per_change:
        raise ChangeRejected(f"Too many files ({len(files)}); the limit is {settings.max_files_per_change} per change.")
    seen: set[str] = set()
    writes: list[FileWrite] = []
    for f in files:
        raw = f.path.strip()
        path = posixpath.normpath(raw)
        if (not raw or raw.startswith("/") or "\\" in raw or path.startswith("..") or path in (".", "")
                or "\x00" in raw or len(path) > 200):
            raise ChangeRejected(f"Invalid file path '{raw[:100]}'. Use a relative path inside the repository.")
        lowered = path.lower()
        if any(lowered == p.rstrip("/") or lowered.startswith(p) for p in PROTECTED_PREFIXES):
            raise ChangeRejected(f"'{path}' is protected: CI workflows and git internals are managed by the "
                                 "platform. Make the tests pass instead of changing CI.")
        if path in seen:
            raise ChangeRejected(f"'{path}' appears twice in the change set.")
        seen.add(path)
        if f.action == "delete":
            writes.append(FileWrite(path=path, content=None))
            continue
        if len(f.content.encode()) > settings.max_file_bytes:
            raise ChangeRejected(f"'{path}' is larger than {settings.max_file_bytes} bytes.")
        writes.append(FileWrite(path=path, content=f.content))
    return writes


def _is_text(path: str, size: int) -> bool:
    name = path.rsplit("/", 1)[-1]
    return size <= 60_000 and (path.endswith(TEXT_SUFFIXES) or name in ("Dockerfile", "Makefile", "LICENSE"))


async def repo_context(gh: GitHub, full_name: str, sha: str, priority: list[str] | None = None) -> dict[str, Any]:
    """The file list plus as many file contents as fit in the context budget (priority files first)."""
    budget = get_settings().repo_context_chars
    entries = await gh.tree(full_name, sha)
    priority = [p.strip("/") for p in (priority or [])]
    order = sorted(
        (e for e in entries if _is_text(e["path"], e.get("size", 0))),
        key=lambda e: (
            0 if e["path"] in priority else 1 if e["path"].startswith(("docs/BUILD_PLAN", "README")) else
            3 if e["path"].startswith("docs/") else 2,
            e.get("size", 0),
        ),
    )
    contents: dict[str, str] = {}
    used = 0
    for e in order:
        if used + e.get("size", 0) > budget:
            continue
        text = await gh.blob_text(full_name, e["sha"])
        if text is None:
            continue
        contents[e["path"]] = text
        used += len(text)
    return {"paths": [e["path"] for e in entries], "contents": contents, "omitted": len(entries) - len(contents)}


def render_context(context: dict[str, Any]) -> str:
    listing = "\n".join(context["paths"]) or "(empty)"
    files = "\n\n".join(f'<file path="{p}">\n{body}\n</file>' for p, body in context["contents"].items())
    omitted = f"\n({context['omitted']} files not shown to save space.)" if context["omitted"] else ""
    return f"Repository files:\n{listing}\n\nFile contents:{omitted}\n{files}"
