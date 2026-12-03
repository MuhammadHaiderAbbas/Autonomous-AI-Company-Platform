"""Starter files for a product repository. The CI workflow is written by the platform and agents may not
change anything under .github/, so CI stays an independent gate on their work."""

from __future__ import annotations

import json
import re
from typing import Any

STACKS = ("python", "node")

_PY_CI = """name: CI

on:
  push:
    branches: [{branch}]
  pull_request:

permissions:
  contents: read

jobs:
  test:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: pip install -r requirements.txt
      - run: python -m pytest -q
"""

_NODE_CI = """name: CI

on:
  push:
    branches: [{branch}]
  pull_request:

permissions:
  contents: read

jobs:
  test:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with:
          node-version: 22
      - run: npm install --no-audit --no-fund
      - run: npm test
"""


def _bullets(items: Any) -> str:
    return "\n".join(f"- {i}" for i in (items or [])) or "- (none)"


def product_doc(product: Any) -> str:
    spec = product.spec or {}
    stories = "\n".join(
        f"- As {s.get('as_a')}, I want {s.get('i_want')}, so that {s.get('so_that')}."
        for s in spec.get("user_stories", [])
    )
    return (
        f"# {product.name}\n\n{product.tagline}\n\n## Problem\n\n{spec.get('problem_statement', '')}\n\n"
        f"## Value proposition\n\n{spec.get('value_proposition', '')}\n\n"
        f"## MVP scope\n\n{_bullets(spec.get('mvp_scope'))}\n\n"
        f"## Out of scope\n\n{_bullets(spec.get('out_of_scope'))}\n\n## User stories\n\n{stories or '- (none)'}\n"
    )


def architecture_doc(product: Any) -> str:
    a = product.architecture or {}
    components = "\n".join(f"- **{c.get('name')}** ({c.get('technology')}): {c.get('responsibility')}"
                           for c in a.get("components", []))
    endpoints = "\n".join(f"- `{e.get('method')} {e.get('path')}`: {e.get('purpose')}"
                          for e in a.get("api_endpoints", []))
    return (
        f"# Architecture\n\n{a.get('summary', '')}\n\n## Components\n\n{components or '- (none)'}\n\n"
        f"## API\n\n{endpoints or '- (none)'}\n\n## Security\n\n{_bullets(a.get('security_considerations'))}\n"
    )


def plan_doc(items: list[dict[str, Any]], testing_strategy: str) -> str:
    lines = ["# Build plan", "", f"Testing: {testing_strategy}", ""]
    for i, item in enumerate(items, 1):
        lines += [f"## {i}. {item['title']}", "", item["description"], "", "Acceptance criteria:",
                  _bullets(item.get("acceptance_criteria")), ""]
    return "\n".join(lines)


def scaffold(stack: str, *, product: Any, branch: str, items: list[dict[str, Any]], testing_strategy: str,
             simulated: bool) -> dict[str, str]:
    note = "\n> [Simulated] This repository was created in ACOS simulation mode.\n" if simulated else ""
    readme = (
        f"# {product.name}\n\n{product.tagline}\n{note}\n"
        "Built by ACOS coding agents. Every change arrives as a pull request that must pass CI and be reviewed "
        "before it is merged.\n\n- [Product](docs/PRODUCT.md)\n- [Architecture](docs/ARCHITECTURE.md)\n"
        "- [Build plan](docs/BUILD_PLAN.md)\n"
    )
    files = {
        "README.md": readme,
        "docs/PRODUCT.md": product_doc(product),
        "docs/ARCHITECTURE.md": architecture_doc(product),
        "docs/BUILD_PLAN.md": plan_doc(items, testing_strategy),
    }
    if stack == "python":
        files.update({
            ".github/workflows/ci.yml": _PY_CI.replace("{branch}", branch),
            ".gitignore": "__pycache__/\n*.pyc\n.venv/\n.env\n.pytest_cache/\n",
            "requirements.txt": "pytest>=8\n",
            "pytest.ini": "[pytest]\npythonpath = .\ntestpaths = tests\n",
            "tests/test_smoke.py": "def test_repository_is_set_up():\n    assert True\n",
        })
    else:
        name = re.sub(r"[^a-z0-9]+", "-", product.name.lower()).strip("-")[:50] or "product"
        package = {"name": name, "version": "0.1.0", "private": True, "type": "module",
                   "scripts": {"test": "node --test"}}
        files.update({
            ".github/workflows/ci.yml": _NODE_CI.replace("{branch}", branch),
            ".gitignore": "node_modules/\n.env\ndist/\n",
            "package.json": json.dumps(package, indent=2) + "\n",
            "test/smoke.test.js": "import test from 'node:test';\nimport assert from 'node:assert';\n\n"
                                  "test('repository is set up', () => {\n  assert.ok(true);\n});\n",
        })
    return files
