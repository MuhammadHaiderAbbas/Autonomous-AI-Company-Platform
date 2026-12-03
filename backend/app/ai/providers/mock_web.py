"""The browser app the mock provider "writes" in simulation mode: a small, working notes app that keeps its data in
localStorage and exports CSV. It is real code that passes the real CI (unit tests and the platform's web check)
and runs under the published app's Content-Security-Policy, so the whole ship flow can be tried without spending
anything. Every file says it was simulated."""

from __future__ import annotations

import html
import json

from app.orchestration import outputs as o

WEB_ITEMS = [
    ("Keep entries in the browser",
     "Store the app's entries in localStorage as JSON, with add, remove and clear.",
     ["web/src/store.js", "web/test/store.test.js"]),
    ("Validate, summarise and export entries",
     "Normalise and validate what people type, summarise the list and export it as CSV.",
     ["web/src/entries.js", "web/test/entries.test.js"]),
    ("Build the main screen",
     "A form to add entries, the list with delete buttons, a count and a CSV export, usable on a phone.",
     ["web/index.html", "web/app.js", "web/style.css", "web/test/app.test.js"]),
]
CHANGE_ITEM = ("Apply the requested change", "Make the change the owner asked for and say what is new.",
               ["web/src/release.js", "web/index.html", "web/test/release.test.js"])

_HEADER = "// [Simulated] Written in ACOS simulation mode, without a real AI model.{note}\n"

STORE_JS = """{header}// Keeps the app's entries in browser storage (localStorage) as JSON under one key.
export function createStore(storage, key = "entries") {
  function load() {
    try {
      const data = JSON.parse(storage.getItem(key) || "[]");
      return Array.isArray(data) ? data : [];
    } catch {
      return [];
    }
  }
  function save(entries) {
    storage.setItem(key, JSON.stringify(entries));
    return entries;
  }
  return {
    all: load,
    add: (entry) => save([...load(), entry]),
    remove: (id) => save(load().filter((entry) => entry.id !== id)),
    clear: () => save([]),
  };
}
"""

STORE_TEST = """import test from "node:test";
import assert from "node:assert";
import { createStore } from "../src/store.js";

function memoryStorage() {
  const data = new Map();
  return { getItem: (k) => (data.has(k) ? data.get(k) : null), setItem: (k, v) => data.set(k, String(v)) };
}

test("adds, lists and removes entries", () => {
  const store = createStore(memoryStorage(), "test");
  store.add({ id: "a", text: "first" });
  store.add({ id: "b", text: "second" });
  assert.deepStrictEqual(store.all().map((e) => e.id), ["a", "b"]);
  assert.deepStrictEqual(store.remove("a").map((e) => e.id), ["b"]);
  assert.deepStrictEqual(store.clear(), []);
});

test("ignores corrupt stored data", () => {
  const storage = memoryStorage();
  storage.setItem("test", "{not json");
  assert.deepStrictEqual(createStore(storage, "test").all(), []);
});
"""

ENTRIES_JS = """{header}// Validation, summaries and CSV export for the app's entries (pure functions, tested in CI).
export const MAX_LENGTH = 280;

export function normalise(text) {
  return String(text ?? "").replace(/\\s+/g, " ").trim();
}

export function validate(text) {
  const value = normalise(text);
  if (!value) return "Write something first.";
  if (value.length > MAX_LENGTH) return `Keep it under ${MAX_LENGTH} characters.`;
  return null;
}

export function makeEntry(text, now = new Date(), random = Math.random) {
  return {
    id: `${now.getTime().toString(36)}-${random().toString(36).slice(2, 8)}`,
    text: normalise(text),
    createdAt: now.toISOString(),
  };
}

export function summarise(entries) {
  return { count: entries.length, latest: entries.length ? entries[entries.length - 1].createdAt : null };
}

function cell(value) {
  let text = String(value);
  if (/^[=+\\-@]/.test(text)) text = "'" + text; // no spreadsheet formulas
  return `"${text.replace(/"/g, '""')}"`;
}

export function toCsv(entries) {
  return ["created_at,text", ...entries.map((e) => `${cell(e.createdAt)},${cell(e.text)}`)].join("\\n") + "\\n";
}
"""

ENTRIES_TEST = """import test from "node:test";
import assert from "node:assert";
import { makeEntry, normalise, summarise, toCsv, validate } from "../src/entries.js";

test("normalises and validates text", () => {
  assert.strictEqual(normalise("  two   words "), "two words");
  assert.strictEqual(validate("   "), "Write something first.");
  assert.match(validate("x".repeat(300)), /under 280/);
  assert.strictEqual(validate("fine"), null);
});

test("makes entries and summarises them", () => {
  const entry = makeEntry(" hello ", new Date("2026-01-02T03:04:05Z"), () => 0.5);
  assert.strictEqual(entry.text, "hello");
  assert.strictEqual(entry.createdAt, "2026-01-02T03:04:05.000Z");
  assert.deepStrictEqual(summarise([entry]), { count: 1, latest: entry.createdAt });
});

test("exports CSV safely", () => {
  const csv = toCsv([{ createdAt: "2026-01-02", text: 'say "hi" now' }, { createdAt: "2026-01-03", text: "=SUM(A1)" }]);
  const lines = csv.trim().split("\\n");
  assert.strictEqual(lines[0], "created_at,text");
  assert.strictEqual(lines[1], '"2026-01-02","say ""hi"" now"');
  assert.strictEqual(lines[2], `"2026-01-03","'=SUM(A1)"`);
});
"""

APP_JS = """{header}import { createStore } from "./src/store.js";
import { makeEntry, summarise, toCsv, validate } from "./src/entries.js";

const store = createStore(window.localStorage, "{key}");
const form = document.getElementById("entry-form");
const input = document.getElementById("entry-text");
const error = document.getElementById("entry-error");
const list = document.getElementById("entries");
const count = document.getElementById("count");
const exportButton = document.getElementById("export");

function row(entry) {
  const item = document.createElement("li");
  const text = document.createElement("span");
  text.textContent = entry.text;
  const time = document.createElement("time");
  time.dateTime = entry.createdAt;
  time.textContent = new Date(entry.createdAt).toLocaleString();
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "secondary";
  remove.textContent = "Delete";
  remove.setAttribute("aria-label", `Delete: ${entry.text}`);
  remove.addEventListener("click", () => render(store.remove(entry.id)));
  item.append(text, time, remove);
  return item;
}

function render(entries) {
  list.replaceChildren(...entries.slice().reverse().map(row));
  const { count: n } = summarise(entries);
  count.textContent = n === 1 ? "1 entry" : `${n} entries`;
  exportButton.disabled = n === 0;
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const problem = validate(input.value);
  error.textContent = problem || "";
  if (problem) {
    input.focus();
    return;
  }
  render(store.add(makeEntry(input.value)));
  form.reset();
  input.focus();
});

exportButton.addEventListener("click", () => {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([toCsv(store.all())], { type: "text/csv" }));
  link.download = "entries.csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
});

render(store.all());
"""

STYLE_CSS = """/* [Simulated] Written in ACOS simulation mode. */
:root {
  color-scheme: light dark;
  --bg: #ffffff; --surface: #f6f7f9; --text: #0f172a; --muted: #5b6475; --border: #e2e5ea;
  --accent: #4f46e5; --on-accent: #ffffff; --danger: #b91c1c;
}
@media (prefers-color-scheme: dark) {
  :root { --bg: #0b0f17; --surface: #141a24; --text: #e8ecf2; --muted: #9aa4b2; --border: #253041;
    --accent: #a5b4fc; --on-accent: #0b0f17; --danger: #fca5a5; }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text); font: 16px/1.6 system-ui, -apple-system, sans-serif; }
.sim { margin: 0; padding: 8px 16px; text-align: center; font-size: 14px; background: #fef3c7; color: #78350f; }
main { max-width: 680px; margin: 0 auto; padding: 32px 16px 64px; }
h1 { margin: 0 0 4px; font-size: 32px; line-height: 1.2; }
.lede, .release { color: var(--muted); margin: 0 0 24px; }
.release { font-size: 14px; }
label { display: block; font-weight: 600; margin-bottom: 6px; }
.row { display: flex; gap: 8px; flex-wrap: wrap; }
input { flex: 1 1 220px; min-width: 0; font: inherit; color: var(--text); background: var(--bg);
  border: 1px solid var(--border); border-radius: 10px; padding: 10px 12px; }
button { font: inherit; font-weight: 600; border: 0; border-radius: 10px; padding: 10px 16px; cursor: pointer;
  background: var(--accent); color: var(--on-accent); }
button.secondary { background: var(--surface); color: var(--text); border: 1px solid var(--border); padding: 6px 12px; }
button:disabled { opacity: .5; cursor: not-allowed; }
:focus-visible { outline: 3px solid var(--accent); outline-offset: 2px; }
.error { color: var(--danger); min-height: 1.6em; margin: 6px 0 0; }
.bar { display: flex; justify-content: space-between; align-items: center; margin: 16px 0 8px; color: var(--muted); }
.entries { list-style: none; padding: 0; margin: 0; }
.entries li { display: grid; grid-template-columns: 1fr auto; gap: 2px 12px; align-items: center; padding: 12px 0;
  border-top: 1px solid var(--border); }
.entries span { overflow-wrap: anywhere; }
.entries time { grid-row: 2; color: var(--muted); font-size: 13px; }
.entries button { grid-row: 1 / span 2; grid-column: 2; }
"""

INDEX_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <link rel="stylesheet" href="style.css">
  <script type="module" src="app.js"></script>
</head>
<body>
  <p class="sim">[Simulated] This app was written in ACOS simulation mode, without a real AI model.</p>
  <main>
    <h1>{title}</h1>
    <p class="lede">Notes you keep in this browser. What you write stays on your device.</p>{release}
    <form id="entry-form" novalidate>
      <label for="entry-text">New entry</label>
      <div class="row">
        <input id="entry-text" name="text" maxlength="280" autocomplete="off" required>
        <button type="submit">Add</button>
      </div>
      <p id="entry-error" class="error" role="alert"></p>
    </form>
    <div class="bar">
      <span id="count" aria-live="polite">0 entries</span>
      <button id="export" type="button" class="secondary">Export CSV</button>
    </div>
    <ul id="entries" class="entries"></ul>
  </main>
</body>
</html>
"""

APP_TEST = """import test from "node:test";
import assert from "node:assert";
import { readFileSync } from "node:fs";

const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
const app = readFileSync(new URL("../app.js", import.meta.url), "utf8");

test("the main screen has a labelled form, a list and an export button", () => {
  assert.match(html, /<label for="entry-text">/);
  assert.match(html, /id="entries"/);
  assert.match(html, /id="export"/);
});

test("the page has no inline scripts or handlers", () => {
  assert.doesNotMatch(html, /<script>(?!<)/);
  assert.doesNotMatch(html, /\\son[a-z]+=/i);
  assert.match(app, /from "\\.\\/src\\/store\\.js"/);
});
"""

RELEASE_JS = """{header}// What changed in the latest release, shown on the main screen.
export const RELEASE = {release};
"""

RELEASE_TEST = """import test from "node:test";
import assert from "node:assert";
import { RELEASE } from "../src/release.js";

test("the release note is set", () => {
  assert.ok(RELEASE.note.length > 0);
});
"""


def plan_items(change: bool) -> list[tuple[str, str, list[str]]]:
    return [CHANGE_ITEM] if change else WEB_ITEMS


def files(h: dict, revision: str = "") -> list[o.FileChange]:
    """The files for one work item of the simulated app."""
    n = int(h.get("item_index", 0)) + 1
    title = str(h.get("item_title") or "")
    name = str(h.get("product_name") or "The app")
    note = f" ({revision})" if revision else ""
    header = _HEADER.replace("{note}", note)

    def write(path: str, content: str) -> o.FileChange:
        return o.FileChange(path=path, action="write", content=content)

    def index(release: str = "") -> str:
        line = f'\n    <p class="release">{html.escape(release)}</p>' if release else ""
        return INDEX_HTML.replace("{title}", html.escape(name)).replace("{release}", line)

    if title == CHANGE_ITEM[0]:
        release = {"version": "update", "note": "[Simulated] Updated at the owner's request."}
        release_js = RELEASE_JS.replace("{header}", header).replace("{release}", json.dumps(release))
        return [write("web/src/release.js", release_js),
                write("web/test/release.test.js", RELEASE_TEST),
                write("web/index.html", index(release["note"]))]
    if n == 1:
        return [write("web/src/store.js", STORE_JS.replace("{header}", header)),
                write("web/test/store.test.js", STORE_TEST)]
    if n == 2:
        return [write("web/src/entries.js", ENTRIES_JS.replace("{header}", header)),
                write("web/test/entries.test.js", ENTRIES_TEST)]
    key = "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-")[:40] or "app"
    return [write("web/index.html", index()),
            write("web/app.js", APP_JS.replace("{header}", header).replace("{key}", f"{key}.entries")),
            write("web/style.css", STYLE_CSS),
            write("web/test/app.test.js", APP_TEST)]
