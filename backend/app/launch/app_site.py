"""Publishing a product's browser app (web/ in the product repository) under app/ on its GitHub Pages site.

The app's code is written by AI agents, so the platform does not trust it to behave: every HTML page it publishes
starts with a Content-Security-Policy the platform writes, placed before any of the app's own markup (an app cannot
move it into a comment or loosen it, because further policies can only tighten). The policy lets the app load only
its own files and blocks network requests, except one: the platform's anonymous app-open counter. So whatever the
app's code does, what people type into it cannot be sent to a server by it, and nothing is loaded from elsewhere.
"""

from __future__ import annotations

import html
import json
import posixpath
import re
from typing import Any

from app.launch.site import public_endpoint, supabase_function

WEB_DIR = "web/"
APP_DIR = "app/"
BEACON = "acos-app.js"
PUBLISHED_SUFFIXES = (".html", ".css", ".js", ".mjs", ".json", ".svg", ".txt", ".webmanifest")
SKIPPED_NAMES = ("package.json", "package-lock.json")
MAX_APP_FILES = 150
MAX_APP_BYTES = 3_000_000
_DOCTYPE = re.compile(r"^\s*<!doctype[^>]*>", re.IGNORECASE)


class AppRejected(Exception):
    pass


def app_open_endpoint(api_base: str, site_key: str, api_key: str = "") -> str:
    """Where the app's counter sends opens: the ACOS server, or (with a Supabase key) the database function."""
    if api_key:
        return supabase_function(api_base, "app_open")
    return public_endpoint(api_base, site_key) + "/app-open"


def app_csp(api_base: str, site_key: str, api_key: str = "") -> str:
    return ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            "font-src 'self' data:; media-src 'self' data: blob:; "
            f"connect-src 'self' {app_open_endpoint(api_base, site_key, api_key)}; worker-src 'self'; "
            "manifest-src 'self'; "
            "object-src 'none'; frame-src 'none'; form-action 'self'; base-uri 'none'")


def publishable(path: str) -> bool:
    """Whether a file in the product repository is part of the published app (tests and tooling are not)."""
    if not path.startswith(WEB_DIR):
        return False
    rel = path[len(WEB_DIR):]
    parts = rel.split("/")
    if not rel or any(p.startswith(".") for p in parts) or parts[0] in ("test", "tests", "node_modules"):
        return False
    name = parts[-1]
    return (name not in SKIPPED_NAMES and name.lower() != "readme.md" and not re.search(r"\.test\.m?js$", name)
            and name.lower().endswith(PUBLISHED_SUFFIXES))


def secure_html(text: str, prefix: str, csp: str) -> str:
    """Put the platform's policy, referrer rule and counter script before anything the app wrote."""
    rest = _DOCTYPE.sub("", text.lstrip("﻿"), count=1)
    return ("<!doctype html>\n"
            '<meta charset="utf-8">\n'
            f'<meta http-equiv="Content-Security-Policy" content="{html.escape(csp, quote=True)}">\n'
            '<meta name="referrer" content="no-referrer">\n'
            f'<script src="{prefix}{BEACON}" defer></script>\n'
            + rest)


APP_JS = """// Added by ACOS: counts app opens anonymously for the owner. No cookies or identifiers; browsers that ask
// not to be tracked are not counted.
(function () {
  "use strict";
  if (navigator.globalPrivacyControl === true || navigator.doNotTrack === "1") return;
  var endpoint = ENDPOINT;
  var supabase = SUPABASE;  // {key, site} when opens go to a Supabase database function instead of an ACOS server
  function clean(value) {
    return String(value || "").toLowerCase().replace(/[^a-z0-9._-]/g, "").slice(0, 60);
  }
  var params = new URLSearchParams(window.location.search);
  var source = clean(params.get("utm_source") || params.get("ref"));
  if (!source && document.referrer) {
    try {
      var host = new URL(document.referrer).hostname.replace(/^www\\./, "");
      if (host && host !== window.location.hostname) source = clean(host);
    } catch (e) { /* ignore a malformed referrer */ }
  }
  var visit = { source: source || "direct", path: window.location.pathname.slice(0, 200) };
  try {
    if (supabase) {
      visit.site_key = supabase.site;
      var headers = { "Content-Type": "application/json", apikey: supabase.key };
      if (/^eyJ/.test(supabase.key)) headers.Authorization = "Bearer " + supabase.key;
      fetch(endpoint, { method: "POST", headers: headers, body: JSON.stringify(visit) }).catch(function () {});
    } else if (!(navigator.sendBeacon && navigator.sendBeacon(endpoint, JSON.stringify(visit)))) {
      fetch(endpoint, { method: "POST", body: JSON.stringify(visit), keepalive: true }).catch(function () {});
    }
  } catch (e) { /* counting is best effort */ }
})();
"""


def build_app_files(sources: dict[str, str], *, api_base: str, site_key: str, api_key: str = "") -> dict[str, str]:
    """Map web/<path> files to app/<path> in the site repository, securing every HTML page."""
    files = {path: text for path, text in sources.items() if publishable(path)}
    if "web/index.html" not in files:
        raise AppRejected("The app has no web/index.html, so there is nothing to open.")
    if len(files) > MAX_APP_FILES:
        raise AppRejected(f"The app has {len(files)} files; the limit is {MAX_APP_FILES}.")
    size = sum(len(t.encode()) for t in files.values())
    if size > MAX_APP_BYTES:
        raise AppRejected(f"The app is {size} bytes; the limit is {MAX_APP_BYTES}.")
    csp = app_csp(api_base, site_key, api_key)
    out: dict[str, str] = {}
    for path, text in files.items():
        rel = posixpath.normpath(path[len(WEB_DIR):])
        if rel.startswith("..") or rel == BEACON:
            continue
        if rel.lower().endswith(".html"):
            text = secure_html(text, "../" * rel.count("/"), csp)
        out[APP_DIR + rel] = text
    supabase = {"key": api_key, "site": site_key} if api_key else None
    out[APP_DIR + BEACON] = (APP_JS.replace("ENDPOINT", json.dumps(app_open_endpoint(api_base, site_key, api_key)))
                             .replace("SUPABASE", json.dumps(supabase).replace("<", "\\u003c")))
    return out


def stale_paths(previous: list[str] | Any, current: dict[str, str]) -> list[str]:
    """Paths published last time that the app no longer has."""
    return sorted(p for p in (previous or []) if p.startswith(APP_DIR) and p not in current)
