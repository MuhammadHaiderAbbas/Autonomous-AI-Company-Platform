"""Gives the Agents workflow its settings and credentials, before the runner starts (docs/SERVERLESS.md).

``python -m app.runner_credentials`` runs as a step of .github/workflows/agents.yml and writes the runner's settings
(DATABASE_URL, SECRETS_KEY, REGISTRATION_CODE, the AI keys, SUPABASE_URL...) to ``$GITHUB_ENV`` for the next steps.
They come from one of two places:

* **Repository secrets**, if they are set: the workflow passes them as ``ACOS_SECRET_<NAME>``.
* **Supabase Vault**, otherwise. The step asks GitHub for an OpenID Connect token that proves which repository,
  workflow and branch the job runs for, and hands it to the ``acos-runner-credentials`` Supabase function, which
  checks it and returns the secrets from Vault. The database is then reached through Supabase's session pooler (GitHub's
  runners have no IPv6, and Supabase's direct host only has IPv6). Nothing has to be copied into GitHub.

The public settings (the Supabase project, its publishable key, the pooler hosts) are in .github/acos-serverless.json,
or in the ``SUPABASE_URL`` and ``SUPABASE_PUBLISHABLE_KEY`` repository variables, which win.

Every secret is masked in the job's log before anything else is printed. The step's ``enabled`` output is false when
serverless mode is not set up for this repository, and the workflow then skips the runner.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import sys
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

CONFIG_PATH = Path(__file__).resolve().parents[2] / ".github" / "acos-serverless.json"
AUDIENCE = "acos-runner"
REQUIRED = ("DATABASE_URL", "SECRETS_KEY", "REGISTRATION_CODE")
SECRET_NAMES = (*REQUIRED, "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY")
# What the credentials function returns -> the runner's setting.
EXCHANGED = {
    "secrets_key": "SECRETS_KEY",
    "registration_code": "REGISTRATION_CODE",
    "anthropic_api_key": "ANTHROPIC_API_KEY",
    "openai_api_key": "OPENAI_API_KEY",
    "gemini_api_key": "GEMINI_API_KEY",
    "groq_api_key": "GROQ_API_KEY",
}
REF_RE = re.compile(r"^[a-z0-9]{10,40}$")
HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")

Probe = Callable[[str, str, str], Awaitable[None]]


class SetupError(Exception):
    """Serverless mode is set up for this repository, but the runner cannot get what it needs."""


def mask(value: str) -> None:
    """Tell GitHub to hide the value wherever it appears in this job's log."""
    for line in value.splitlines() or [value]:
        if line.strip():
            print(f"::add-mask::{line}", flush=True)


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise SetupError(f"{path.name} is not valid JSON: {exc}") from exc
    return data if isinstance(data, dict) else {}


def project_ref(supabase_url: str) -> str:
    host = urlsplit(supabase_url).hostname or ""
    ref = host.split(".", 1)[0]
    if not host.endswith(".supabase.co") or not REF_RE.match(ref):
        raise SetupError(f"{supabase_url!r} is not a Supabase project URL (https://<project>.supabase.co)")
    return ref


def oidc_token(env: Mapping[str, str], http: httpx.Client) -> str:
    url, bearer = env.get("ACTIONS_ID_TOKEN_REQUEST_URL"), env.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    if not url or not bearer:
        raise SetupError("The workflow needs 'permissions: id-token: write' to prove it is this repository's "
                         "Agents workflow (or set the repository secrets in docs/SERVERLESS.md).")
    # GitHub's URL already has a query (api-version): add the audience to it rather than replace it.
    resp = http.get(httpx.URL(url).copy_merge_params({"audience": AUDIENCE}),
                    headers={"Authorization": f"bearer {bearer}"})
    if resp.status_code != 200:
        raise SetupError(f"GitHub did not issue an identity token ({resp.status_code}).")
    token = resp.json().get("value", "")
    if not token:
        raise SetupError("GitHub returned an empty identity token.")
    return token


def fetch_credentials(supabase_url: str, function: str, env: Mapping[str, str], http: httpx.Client) -> dict[str, str]:
    token = oidc_token(env, http)
    resp = http.post(f"{supabase_url}/functions/v1/{function}", headers={"x-github-oidc-token": token})
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if resp.status_code != 200 or not isinstance(body, dict):
        reason = body.get("error") if isinstance(body, dict) else None
        raise SetupError(f"The {function} function refused ({resp.status_code}: {reason or 'no reason given'}). "
                         "Check its logs in Supabase and the acos_runner_* entries in Vault (docs/SERVERLESS.md).")
    creds = {k: v.strip() for k, v in body.items() if isinstance(v, str) and v.strip()}
    for value in creds.values():
        mask(value)
    return creds


async def probe_database(host: str, user: str, password: str) -> None:
    import asyncpg

    conn = await asyncpg.connect(host=host, port=5432, user=user, password=password, database="postgres",
                                 ssl="require", timeout=15, statement_cache_size=0)
    try:
        await conn.fetchval("select 1")
    finally:
        await conn.close()


async def find_database(ref: str, role: str, password: str, hosts: list[str], probe: Probe = probe_database) -> str:
    """The first pooler host that lets the role in, as a DATABASE_URL."""
    user = f"{role}.{ref}"
    failures = []
    for host in hosts:
        if not HOST_RE.match(host):
            failures.append(f"{host!r}: not a host name")
            continue
        try:
            await probe(host, user, password)
        except Exception as exc:  # report and try the next host
            message = str(exc).replace(password, "***")[:120]
            failures.append(f"{host}: {type(exc).__name__}: {message}")
            continue
        return f"postgresql://{user}:{quote(password, safe='')}@{host}:5432/postgres?sslmode=require"
    raise SetupError("Could not connect to the database through " + "; ".join(failures or ["no host configured"]))


async def resolve(env: Mapping[str, str], config: Mapping[str, Any], http: httpx.Client,
                  probe: Probe = probe_database) -> dict[str, str] | None:
    """The runner's settings, or None when serverless mode is not set up for this repository."""
    values = {name: env[f"ACOS_SECRET_{name}"].strip() for name in SECRET_NAMES
              if env.get(f"ACOS_SECRET_{name}", "").strip()}
    for value in values.values():
        mask(value)
    configured_for = str(config.get("repository") or "")
    if configured_for and env.get("GITHUB_REPOSITORY") and env["GITHUB_REPOSITORY"].lower() != configured_for.lower():
        config = {}  # a fork: the file describes the original repository's project, not this one's
    supabase_url = (env.get("ACOS_VAR_SUPABASE_URL") or str(config.get("supabase_url") or "")).strip().rstrip("/")
    publishable = (env.get("ACOS_VAR_SUPABASE_PUBLISHABLE_KEY") or str(config.get("supabase_publishable_key") or ""))
    if not supabase_url:
        return None if not values else _check(values)
    values["SUPABASE_URL"] = supabase_url
    if publishable.strip():
        values["SUPABASE_PUBLISHABLE_KEY"] = publishable.strip()
    if all(name in values for name in REQUIRED):
        return values

    function = str(config.get("credentials_function") or "")
    if not function:
        return _check(values)
    creds = fetch_credentials(supabase_url, function, env, http)
    for key, name in EXCHANGED.items():
        if creds.get(key) and name not in values:
            values[name] = creds[key]
    if "DATABASE_URL" not in values:
        password = creds.get("database_password", "")
        if not password:
            raise SetupError("The credentials function returned no database password (Vault: acos_app_password).")
        role = str(config.get("database_role") or "acos_app")
        hosts = [str(h) for h in config.get("database_hosts") or []]
        url = await find_database(project_ref(supabase_url), role, password, hosts, probe)
        mask(url)
        mask(quote(password, safe=""))
        values["DATABASE_URL"] = url
    return _check(values)


def _check(values: dict[str, str]) -> dict[str, str]:
    missing = [name for name in REQUIRED if name not in values]
    if missing:
        raise SetupError("Missing: " + ", ".join(missing) + ". Set them as repository secrets, or set up the "
                         "credentials function and Supabase Vault (docs/SERVERLESS.md).")
    return values


def write_github_file(path: str, values: Mapping[str, str]) -> None:
    """Append NAME=value lines to $GITHUB_ENV or $GITHUB_OUTPUT, safe for any value."""
    with open(path, "a", encoding="utf-8") as fh:
        for name, value in values.items():
            delimiter = f"ACOS_{secrets.token_hex(12)}"
            fh.write(f"{name}<<{delimiter}\n{value}\n{delimiter}\n")


def main(env: Mapping[str, str] | None = None, config_path: Path = CONFIG_PATH,
         transport: httpx.BaseTransport | None = None, probe: Probe = probe_database) -> int:
    env = os.environ if env is None else env
    try:
        config = load_config(config_path)
        with httpx.Client(timeout=30, follow_redirects=False, transport=transport) as http:
            values = asyncio.run(resolve(env, config, http, probe))
    except SetupError as exc:
        print(f"::error::{exc}", flush=True)
        return 1
    if values is None:
        print("::notice::Serverless mode is not set up for this repository, so the agents' runner does not start "
              "(docs/SERVERLESS.md).", flush=True)
    elif env.get("GITHUB_ENV"):
        write_github_file(env["GITHUB_ENV"], values)
    if env.get("GITHUB_OUTPUT"):
        write_github_file(env["GITHUB_OUTPUT"], {"enabled": "true" if values else "false"})
    if values:
        source = "repository secrets" if env.get("ACOS_SECRET_DATABASE_URL", "").strip() else "Supabase Vault"
        ai = [n.removesuffix("_API_KEY").lower() for n in SECRET_NAMES[3:] if values.get(n)]
        host = urlsplit(values["DATABASE_URL"]).hostname
        print(f"Runner credentials from {source}; database via {host}; AI keys: {', '.join(ai) or 'none (simulation)'}",
              flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
