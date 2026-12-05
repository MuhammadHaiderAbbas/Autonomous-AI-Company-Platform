"""How the Agents workflow gets its credentials (app/runner_credentials.py): from repository secrets, or from Supabase
Vault through the credentials function, in exchange for the workflow's GitHub identity token."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import unquote, urlsplit

import httpx
import pytest

from app.runner_credentials import AUDIENCE, SetupError, find_database, main, project_ref

REF = "abcdefghijklmnopqrst"
SUPABASE_URL = f"https://{REF}.supabase.co"
PASSWORD = "p@ss/word with:odd chars"
CONFIG = {
    "repository": "owner/repo",
    "supabase_url": SUPABASE_URL,
    "supabase_publishable_key": "sb_publishable_public",
    "credentials_function": "acos-runner-credentials",
    "database_role": "acos_app",
    "database_hosts": ["aws-1-eu-west-2.pooler.supabase.com", "aws-0-eu-west-2.pooler.supabase.com"],
}
VAULT = {"database_password": PASSWORD, "secrets_key": "k" * 64, "registration_code": "aaaaaa-bbbbbb",
         "gemini_api_key": "gemini-test-key"}


def read_github_file(path: Path) -> dict[str, str]:
    """Parse NAME<<DELIM ... DELIM blocks."""
    lines, values, i = path.read_text().splitlines(), {}, 0
    while i < len(lines):
        name, delimiter = lines[i].split("<<", 1)
        end = lines.index(delimiter, i + 1)
        values[name] = "\n".join(lines[i + 1:end])
        i = end + 1
    return values


@pytest.fixture
def github(tmp_path):
    config = tmp_path / "acos-serverless.json"
    config.write_text(json.dumps(CONFIG))
    env = {
        "GITHUB_REPOSITORY": "owner/repo",
        "GITHUB_ENV": str(tmp_path / "env"),
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "ACTIONS_ID_TOKEN_REQUEST_URL": "https://token.actions.example/request?api-version=2.0",
        "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "request-bearer",
    }
    return env, config, tmp_path


def exchange(seen: list[httpx.Request], status: int = 200, body: dict | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "token.actions.example":
            return httpx.Response(200, json={"value": "signed-oidc-token"})
        if request.url.host == f"{REF}.supabase.co":
            return httpx.Response(status, json=VAULT if body is None else body)
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def pooler(accepts: str, tried: list[tuple[str, str, str]]):
    async def probe(host: str, user: str, password: str) -> None:
        tried.append((host, user, password))
        if host != accepts:
            raise OSError(f"Tenant or user not found (password {password})")
    return probe


def test_vault_credentials_through_the_identity_token(github, capsys):
    env, config, tmp = github
    seen: list[httpx.Request] = []
    tried: list[tuple[str, str, str]] = []
    assert main(env, config, exchange(seen), pooler("aws-0-eu-west-2.pooler.supabase.com", tried)) == 0

    token_request, function_request = seen
    assert token_request.url.params["audience"] == AUDIENCE
    assert token_request.url.params["api-version"] == "2.0"  # GitHub's own parameters are kept
    assert token_request.headers["authorization"] == "bearer request-bearer"
    assert function_request.method == "POST"
    assert str(function_request.url) == f"{SUPABASE_URL}/functions/v1/acos-runner-credentials"
    assert function_request.headers["x-github-oidc-token"] == "signed-oidc-token"

    # The first pooler host does not know the project; the second does.
    assert [t[0] for t in tried] == CONFIG["database_hosts"]
    assert {t[1] for t in tried} == {f"acos_app.{REF}"} and {t[2] for t in tried} == {PASSWORD}

    written = read_github_file(tmp / "env")
    url = urlsplit(written["DATABASE_URL"])
    assert (url.hostname, url.port, url.username, url.path) == ("aws-0-eu-west-2.pooler.supabase.com", 5432,
                                                                f"acos_app.{REF}", "/postgres")
    assert unquote(url.password) == PASSWORD and "sslmode=require" in url.query
    assert written["SECRETS_KEY"] == VAULT["secrets_key"]
    assert written["REGISTRATION_CODE"] == VAULT["registration_code"]
    assert written["GEMINI_API_KEY"] == VAULT["gemini_api_key"]
    assert written["SUPABASE_URL"] == SUPABASE_URL
    assert written["SUPABASE_PUBLISHABLE_KEY"] == "sb_publishable_public"
    assert "GROQ_API_KEY" not in written
    assert read_github_file(tmp / "output") == {"enabled": "true"}

    out = capsys.readouterr().out
    masks = {line.removeprefix("::add-mask::") for line in out.splitlines() if line.startswith("::add-mask::")}
    assert {PASSWORD, VAULT["secrets_key"], VAULT["registration_code"], written["DATABASE_URL"]} <= masks
    # Every secret is masked before anything else mentions it.
    first_mask = out.index("::add-mask::")
    assert all(out.index(secret) >= first_mask for secret in (PASSWORD, written["DATABASE_URL"]))
    assert "gemini" in out and "Supabase Vault" in out


def test_repository_secrets_win_and_need_no_exchange(github):
    env, config, tmp = github
    env |= {"ACOS_SECRET_DATABASE_URL": "postgresql://u:p@db.example:5432/postgres",
            "ACOS_SECRET_SECRETS_KEY": "secret-key", "ACOS_SECRET_REGISTRATION_CODE": "code",
            "ACOS_SECRET_GROQ_API_KEY": "  ", "ACOS_VAR_SUPABASE_URL": "https://zyxwvutsrqponmlkjihg.supabase.co"}
    seen: list[httpx.Request] = []
    assert main(env, config, exchange(seen), pooler("none", [])) == 0
    assert seen == []
    written = read_github_file(tmp / "env")
    assert written["DATABASE_URL"] == "postgresql://u:p@db.example:5432/postgres"
    assert written["SUPABASE_URL"] == "https://zyxwvutsrqponmlkjihg.supabase.co"  # the variable wins over the file
    assert "GROQ_API_KEY" not in written  # an empty secret is no key


def test_not_set_up_skips_the_runner(github, tmp_path, capsys):
    env, _, tmp = github
    assert main(env, tmp_path / "missing.json", exchange([]), pooler("none", [])) == 0
    assert read_github_file(tmp / "output") == {"enabled": "false"}
    assert not (tmp / "env").exists()
    assert "not set up" in capsys.readouterr().out


def test_a_fork_does_not_use_the_original_project(github, capsys):
    env, config, tmp = github
    env["GITHUB_REPOSITORY"] = "someone-else/repo"
    seen: list[httpx.Request] = []
    assert main(env, config, exchange(seen), pooler("none", [])) == 0
    assert seen == [] and read_github_file(tmp / "output") == {"enabled": "false"}


def test_refusal_and_missing_permission_fail_the_step(github, capsys):
    env, config, _ = github
    assert main(env, config, exchange([], 403, {"error": "this workflow may not fetch the runner credentials"}),
                pooler("none", [])) == 1
    assert "refused (403: this workflow may not" in capsys.readouterr().out

    del env["ACTIONS_ID_TOKEN_REQUEST_URL"]
    assert main(env, config, exchange([]), pooler("none", [])) == 1
    assert "id-token: write" in capsys.readouterr().out


async def test_unreachable_database_names_each_host_without_the_password():
    tried: list[tuple[str, str, str]] = []
    with pytest.raises(SetupError) as err:
        await find_database(REF, "acos_app", PASSWORD, ["a.example", "bad host!"], pooler("none", tried))
    assert "a.example: OSError" in str(err.value) and "not a host name" in str(err.value)
    assert PASSWORD not in str(err.value) and len(tried) == 1


def test_project_ref():
    assert project_ref(SUPABASE_URL + "/") == REF
    with pytest.raises(SetupError):
        project_ref("https://example.com")
