"""The "web" stack: a product's browser app, built by the coding agents under web/ in the product repository and
published as static files on GitHub Pages next to its landing page.

The app has no server: it runs entirely in the visitor's browser and keeps their data there. The platform writes
the CI for it (agents cannot change .github/): the app's own unit tests plus ``check-web.mjs``, which fails early on
anything the published app's Content-Security-Policy would block, so the engineer fixes it before review.
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.build.templates import plan_doc

WEB_DIR = "web/"

RULES = (
    "Stack: a static browser app in web/, published as-is on GitHub Pages: no build step, no server and no npm "
    "dependencies. The entry page is web/index.html; scripts are ES modules loaded with "
    "<script type=\"module\" src=\"...\">. Keep the logic in web/src/*.js as pure functions and test it with "
    "node:test in web/test/*.test.js (CI runs `npm test` in web/, which is `node --test`, plus a platform check of "
    "the app's files). The published app runs under a strict Content-Security-Policy: no inline <script> or "
    "on*= attributes (use addEventListener), no eval or new Function, nothing loaded from other servers (no CDNs, "
    "web fonts or remote images) and no network requests at all. Store the user's data in the browser "
    "(localStorage or IndexedDB) and let them export and import it as a file. Text files only: HTML, CSS, JS, "
    "JSON and SVG. Change files under web/ only. Make it accessible (labels, keyboard use, contrast) and usable on "
    "a phone."
)

WEB_CI = """name: Web app

on:
  push:
    branches: [{branch}]
  pull_request:

permissions:
  contents: read

jobs:
  web:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with:
          node-version: 22
      - name: Check the app's files
        run: node .github/acos/check-web.mjs web
      - name: Unit tests
        run: npm test
        working-directory: web
"""

# Runs in CI (Node 22, no dependencies). Mirrors the policy in app/launch/app_site.py.
CHECK_WEB = r"""// ACOS check for the browser app in web/. Written by the platform: agents cannot change .github/.
// The app is published as static files under a strict Content-Security-Policy, so this fails early on what the
// browser would block anyway: inline scripts and event handlers, code or files from other servers, network calls.
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { extname, join, relative, sep } from "node:path";

const root = process.argv[2] || "web";
const ALLOWED = new Set([".html", ".css", ".js", ".mjs", ".json", ".svg", ".txt", ".md", ".webmanifest"]);
const MAX_TOTAL_BYTES = 3 * 1024 * 1024;
const MAX_FILES = 150;
const problems = [];
const files = [];

function walk(dir) {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (name === "node_modules") {
      problems.push(`${relative(root, path)}: remove it; the app has no npm dependencies`);
      continue;
    }
    const stat = statSync(path);
    if (stat.isDirectory()) walk(path);
    else files.push({ rel: relative(root, path).split(sep).join("/"), path, size: stat.size });
  }
}

if (!existsSync(join(root, "index.html"))) {
  problems.push("index.html is missing: the app's entry page must be web/index.html");
}
if (existsSync(root)) walk(root);

const isTest = (rel) => rel.startsWith("test/") || /\.test\.m?js$/.test(rel);
const firstLine = (text, index) => text.slice(0, index).split("\n").length;
let total = 0;

function flag(file, text, pattern, message) {
  const match = pattern.exec(text);
  if (match) problems.push(`${file.rel}:${firstLine(text, match.index)}: ${message}`);
}

for (const file of files) {
  const ext = extname(file.rel).toLowerCase();
  if (!ALLOWED.has(ext)) {
    problems.push(`${file.rel}: unsupported file type "${ext || file.rel}"; ` +
      "use text formats (HTML, CSS, JS, JSON, SVG)");
    continue;
  }
  if (isTest(file.rel)) continue;
  total += file.size;
  const text = readFileSync(file.path, "utf8");
  if (ext === ".html") {
    for (const tag of text.matchAll(/<script\b[^>]*>/gi)) {
      if (!/\bsrc\s*=/i.test(tag[0]) && !/type\s*=\s*["']?application\/(ld\+)?json/i.test(tag[0])) {
        problems.push(`${file.rel}:${firstLine(text, tag.index)}: inline <script> is blocked; move the code ` +
          'into a .js file and load it with <script type="module" src="...">');
      }
    }
    flag(file, text, /<[a-z][^>]*\son[a-z]+\s*=/i,
      "inline event handler (on...=) is blocked; use addEventListener in a script");
    flag(file, text, /javascript:/i, "javascript: URLs are blocked");
    const tags = "script|link|img|iframe|source|video|audio|track|embed";
    const remote = new RegExp(`<(${tags})\\b[^>]*\\b(src|href|srcset)\\s*=\\s*["']?\\s*(https?:)?//`, "i");
    flag(file, text, remote,
      "loads a file from another server, which is blocked; put the file under web/ instead");
    flag(file, text, /<(iframe|object|embed|base)\b/i, "<iframe>, <object>, <embed> and <base> are not allowed");
  } else if (ext === ".js" || ext === ".mjs") {
    flag(file, text, /\beval\s*\(|\bnew\s+Function\s*\(/, "eval and new Function are blocked by the security policy");
    flag(file, text, /\b(XMLHttpRequest|WebSocket|EventSource|sendBeacon)\b/,
      "network requests are blocked; keep data in the browser (localStorage or IndexedDB)");
    flag(file, text, /\bfetch\s*\(\s*["'`]\s*(https?:)?\/\//,
      "requests to other servers are blocked; keep data in the browser");
    flag(file, text, /\b(import|from)\s*\(?\s*["'`]\s*(https?:)?\/\//,
      "imports code from another server, which is blocked; add the code under web/");
  } else if (ext === ".css") {
    flag(file, text, /(@import|url\()\s*["']?\s*(https?:)?\/\//i, "loads a file from another server, which is blocked");
  }
}

const pkg = files.find((f) => f.rel === "package.json");
if (pkg) {
  const data = JSON.parse(readFileSync(pkg.path, "utf8"));
  if (Object.keys(data.dependencies || {}).length || Object.keys(data.devDependencies || {}).length) {
    problems.push("package.json: the app must not have npm dependencies (the browser loads web/ as it is)");
  }
}
if (files.length > MAX_FILES) problems.push(`too many files (${files.length}); the limit is ${MAX_FILES}`);
if (total > MAX_TOTAL_BYTES) problems.push(`the app is ${total} bytes; the limit is ${MAX_TOTAL_BYTES}`);

if (problems.length) {
  console.error(`Web app check failed (${problems.length} problem${problems.length === 1 ? "" : "s"}):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}
console.log(`Web app check passed: ${files.length} files, ${total} bytes published.`);
"""

_STYLE = """:root {
  color-scheme: light dark;
  --bg: #ffffff;
  --text: #0f172a;
  --muted: #5b6475;
  --accent: #4f46e5;
}
@media (prefers-color-scheme: dark) {
  :root { --bg: #0b0f17; --text: #e8ecf2; --muted: #9aa4b2; --accent: #a5b4fc; }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text); font: 16px/1.6 system-ui, sans-serif; }
main { max-width: 760px; margin: 0 auto; padding: 32px 16px; }
p { color: var(--muted); }
"""


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50] or "app"


def ci_files(branch: str) -> dict[str, str]:
    return {".github/workflows/web.yml": WEB_CI.replace("{branch}", branch), ".github/acos/check-web.mjs": CHECK_WEB}


def scaffold(*, product: Any, branch: str, items: list[dict[str, Any]], testing_strategy: str, brief: str,
             existing: set[str], simulated: bool) -> dict[str, str]:
    """Files added to the product repository for an app build. The app skeleton is written only once; later app
    builds (improvements) get a fresh plan and CI but keep the app's own files."""
    heading = "# App build plan\n\n" + (f"Requested change: {brief}\n\n" if brief else "")
    files = {"docs/APP_PLAN.md": heading + plan_doc(items, testing_strategy).removeprefix("# Build plan\n\n"),
             **ci_files(branch)}
    if "web/index.html" in existing:
        return files
    title = product.name.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    note = " (ACOS simulation mode)" if simulated else ""
    package = {"name": f"{_slug(product.name)}-web", "version": "0.1.0", "private": True, "type": "module",
               "scripts": {"test": "node --test"}}
    files.update({
        "web/index.html": f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <link rel="stylesheet" href="style.css">
  <script type="module" src="app.js"></script>
</head>
<body>
  <main id="app">
    <h1>{title}</h1>
    <p>This app is being built{note}. Its features arrive one pull request at a time.</p>
  </main>
</body>
</html>
""",
        "web/style.css": _STYLE,
        "web/app.js": f"// Entry point of the {product.name} app. The coding agents replace this as they build it.\n"
                      "const root = document.getElementById(\"app\");\nif (root) root.dataset.ready = \"true\";\n",
        "web/package.json": json.dumps(package, indent=2) + "\n",
        "web/test/smoke.test.js": "import test from 'node:test';\nimport assert from 'node:assert';\n"
                                  "import { readFileSync } from 'node:fs';\n\n"
                                  "test('the entry page loads app.js as a module', () => {\n"
                                  "  const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');\n"
                                  "  assert.match(html, /<script type=\"module\" src=\"app.js\"><\\/script>/);\n"
                                  "});\n",
        "web/README.md": f"# {product.name}: browser app\n\nPublished by ACOS on GitHub Pages next to the landing "
                         "page.\n\n" + RULES + "\n\nRun the tests with `npm test` in this folder.\n",
    })
    return files
