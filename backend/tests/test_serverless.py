"""Serverless mode (migration 0005, app/serverless.py): the database functions that published pages and the dashboard
call through Supabase's API, and the runner that links accounts, carries out the owner's changes, runs the agents
and caches what the dashboard reads.

The functions are called the way Supabase's API (PostgREST) calls them: in a transaction whose settings carry the
caller's JWT claims and request headers."""

from __future__ import annotations

import asyncio
import html
import json
import random
import time
import uuid

import pytest
from sqlalchemy import func, select, text

from app.config import get_settings
from app.db import Scope, new_session
from app.launch.app_site import app_csp, build_app_files
from app.launch.site import SITE_JS, render_site
from app.models import DashboardCommand, OwnerClaim, User, WaitlistSignup
from app.serverless import Runner, code_hash, path_allowed
from app.set_password import set_password
from tests.conftest import make_worker
from tests.test_build import _get
from tests.test_launch import CONTACT, _live_launch
from tests.test_ship import _repo_files

SUPABASE_URL = "https://example-ref.supabase.co"
PUBLISHABLE_KEY = "sb_publishable_test-key"
CODE = "correct-horse-registration"


@pytest.fixture
def serverless(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "supabase_url", SUPABASE_URL)
    monkeypatch.setattr(settings, "supabase_publishable_key", PUBLISHABLE_KEY)
    monkeypatch.setattr(settings, "registration_code", CODE)
    return settings


async def register(client, email: str | None = None) -> dict[str, str]:
    email = email or f"owner-{uuid.uuid4().hex[:10]}@example.com"
    r = await client.post("/auth/register", json={"email": email, "password": "correct horse battery",
                                                  "registration_code": CODE})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _ip() -> str:
    return f"198.51.{random.randint(0, 255)}.{random.randint(1, 254)}"


async def rpc(name: str, body, *, auth: dict | None = None, ip: str | None = None) -> dict:
    """Call public.<name>(jsonb) as Supabase's API would, for an anonymous or a signed-in caller."""
    claims = {"role": "anon"} if auth is None else {"role": "authenticated", **auth}
    async with new_session() as session:
        await session.execute(
            text("SELECT set_config('request.jwt.claims', :claims, true), "
                 "set_config('request.headers', :headers, true)"),
            {"claims": json.dumps(claims), "headers": json.dumps({"x-forwarded-for": f"{ip or _ip()}, 10.0.0.1"})})
        result = (await session.execute(text(f"SELECT public.{name}(CAST(:body AS jsonb))"),
                                        {"body": body if isinstance(body, str) else json.dumps(body)})).scalar_one()
        await session.commit()
    return result


def _account() -> dict:
    return {"sub": str(uuid.uuid4()), "email": f"owner-{uuid.uuid4().hex[:8]}@example.com"}


def _runner(**kwargs) -> Runner:
    kwargs.setdefault("owner_window", 0)  # most tests have a signed-in owner but want the run to end promptly
    return Runner(worker=kwargs.pop("worker", None) or make_worker(), **kwargs)


async def _linked_account() -> dict:
    account = _account()
    assert (await rpc("acos_dashboard_claim", {"code": CODE}, auth=account)) == {"ok": True, "linked": False}
    await _runner().process_claims()
    assert (await rpc("acos_dashboard_session", {}, auth=account))["linked"] is True
    return account


async def _get_cached(account: dict, path: str) -> dict:
    return await rpc("acos_dashboard_get", {"path": path}, auth=account)


# --- pages ------------------------------------------------------------------------------------------------------


def test_pages_and_apps_call_supabase_when_they_have_a_key():
    copy = {"headline": "H", "page_title": "T", "accent": "teal"}
    files = render_site(copy, product_name="Uptime Pal", company_name="Northwind", contact_email=CONTACT,
                        api_base=SUPABASE_URL, site_key="k" * 32, api_key=PUBLISHABLE_KEY)
    index = files["index.html"]
    assert f'data-endpoint="{SUPABASE_URL}" data-key="{PUBLISHABLE_KEY}" data-site="{"k" * 32}"' in index
    assert f"connect-src {SUPABASE_URL};" in index
    assert "/rest/v1/rpc/acos_public_" in SITE_JS and "apikey: apiKey" in SITE_JS

    app = build_app_files({"web/index.html": "<!doctype html><h1>App</h1>"}, api_base=SUPABASE_URL,
                          site_key="k" * 32, api_key=PUBLISHABLE_KEY)
    csp = app_csp(SUPABASE_URL, "k" * 32, PUBLISHABLE_KEY)
    assert f"connect-src 'self' {SUPABASE_URL}/rest/v1/rpc/acos_public_app_open;" in csp
    assert html.escape(csp, quote=True) in app["app/index.html"]
    beacon = app["app/acos-app.js"]
    assert json.dumps(f"{SUPABASE_URL}/rest/v1/rpc/acos_public_app_open") in beacon
    assert json.dumps({"key": PUBLISHABLE_KEY, "site": "k" * 32}) in beacon
    # Without a key nothing changes: the server's public endpoints, no Supabase settings.
    server = build_app_files({"web/index.html": "<h1>App</h1>"}, api_base="https://acos.example.com",
                             site_key="k" * 32)
    assert "var supabase = null;" in server["app/acos-app.js"]
    assert "https://acos.example.com/api/v1/public/sites/" + "k" * 32 + "/app-open" in server["app/acos-app.js"]


@pytest.mark.parametrize("path, allowed", [
    ("/companies", True), ("/auth/me", True), ("/companies/x/launches/y/metrics?days=30", True),
    ("/auth/login", False), ("/auth/register", False), ("/public/sites/abc/signup", False), ("/health", False),
    ("/companies/x/events?after_id=0", False), ("/companies/../auth/login", False), ("//evil.example", False),
    ("companies", False), ("/companies/<script>", False), ("/" + "a" * 500, False),
])
async def test_path_rules_match_in_the_runner_and_the_database(path, allowed):
    assert path_allowed(path) is allowed
    async with new_session() as session:
        assert (await session.execute(text("SELECT acos_dashboard_path_ok(:p)"), {"p": path})).scalar_one() is allowed


async def test_landing_page_signups_and_visits_through_supabase(client, fake_github, serverless):
    owner = await register(client)
    cid, launch = await _live_launch(client, owner)
    assert launch["api_base"] == SUPABASE_URL
    page = _repo_files(fake_github, launch["repo_full_name"])["index.html"]
    assert f'data-key="{PUBLISHABLE_KEY}" data-site="{launch["site_key"]}"' in page
    key = launch["site_key"]

    ok = {"ok": True}
    body = {"site_key": key, "email": " Ada@Example.COM ", "message": "  Need this ", "source": "WWW.News.Example.com",
            "consent": True, "website": ""}
    assert await rpc("acos_public_signup", body) == ok
    assert await rpc("acos_public_signup", {**body, "message": "again"}) == ok  # same answer for a repeat
    assert await rpc("acos_public_signup", {**body, "email": "bot@example.com", "website": "x"}) == ok  # honeypot
    assert await rpc("acos_public_signup", {**body, "email": "no-at-sign"}) == {
        "ok": False, "status": 422, "error": "Invalid email"}
    assert (await rpc("acos_public_signup", {**body, "email": 5, "message": ["x"]}))["error"] == \
        "Invalid email, message"
    assert (await rpc("acos_public_signup", {**body, "message": "m" * 1001}))["status"] == 422
    assert (await rpc("acos_public_signup", {**body, "consent": False}))["error"] == \
        "Consent is required to join the waitlist"
    assert (await rpc("acos_public_signup", {**body, "site_key": "short"}))["status"] == 404
    assert (await rpc("acos_public_signup", {**body, "site_key": "x" * 32}))["status"] == 404
    assert (await rpc("acos_public_signup", {**body, "message": "m" * 900, "website": "w" * 9000}))["status"] == 413
    assert (await rpc("acos_public_signup", "[1, 2]"))["status"] == 400

    async with new_session(Scope(system=True)) as s:
        rows = (await s.execute(select(WaitlistSignup).where(WaitlistSignup.launch_id == uuid.UUID(launch["id"]))
                                )).scalars().all()
    assert [(r.email, r.message, r.source) for r in rows] == [("ada@example.com", "Need this", "news.example.com")]
    assert "may email me about" in rows[0].consent_text

    for source in ("hn", "hn", "direct"):
        assert await rpc("acos_public_visit", {"site_key": key, "source": source, "path": "/"}) == ok
    assert (await rpc("acos_public_visit", {"site_key": key, "source": 7}))["status"] == 422
    metrics = await _get(client, owner, f"/companies/{cid}/launches/{launch['id']}/metrics")
    assert metrics["visits"] == 3 and metrics["signups"] == 1
    # The app is not published, so it has nowhere to count opens yet.
    assert (await rpc("acos_public_app_open", {"site_key": key}))["status"] == 404

    # One address may join only a few times in ten minutes.
    ip = _ip()
    for i in range(5):
        assert await rpc("acos_public_signup", {**body, "email": f"p{i}@example.com"}, ip=ip) == ok
    limited = await rpc("acos_public_signup", {**body, "email": "p6@example.com"}, ip=ip)
    assert limited["status"] == 429 and 1 < limited["retry_after"] <= 601

    # A closed waitlist turns signups and visits away; a published app keeps counting opens.
    assert (await client.post(f"/companies/{cid}/launches/{launch['id']}/cancel", headers=owner)).status_code == 200
    assert (await rpc("acos_public_signup", {**body, "email": "late@example.com"}))["status"] == 410
    assert (await rpc("acos_public_visit", {"site_key": key}))["status"] == 410
    async with new_session(Scope(system=True)) as s:
        await s.execute(text("UPDATE launches SET app_published_at = now() WHERE id = :id"), {"id": launch["id"]})
        await s.commit()
    assert await rpc("acos_public_app_open", {"site_key": key, "source": "Newsletter"}) == ok
    metrics = await _get(client, owner, f"/companies/{cid}/launches/{launch['id']}/metrics")
    assert metrics["app_opens"] == 1 and metrics["app_sources"][0]["source"] == "newsletter"


async def test_a_day_counts_at_most_forty_sources(client, fake_github, serverless):
    owner = await register(client)
    cid, launch = await _live_launch(client, owner)
    for i in range(42):
        await rpc("acos_public_visit", {"site_key": launch["site_key"], "source": f"site{i}"})
    metrics = await _get(client, owner, f"/companies/{cid}/launches/{launch['id']}/metrics")
    sources = {s["source"]: s["visits"] for s in metrics["by_source"]}
    assert len(sources) == 41 and sources["other"] == 2 and metrics["visits"] == 42


# --- the dashboard ----------------------------------------------------------------------------------------------


async def test_accounts_are_linked_only_with_the_registration_code(serverless):
    account = _account()
    assert await rpc("acos_dashboard_session", {}) == {"ok": False, "status": 401, "error": "Sign in first"}
    session = await rpc("acos_dashboard_session", {}, auth=account)
    assert session["linked"] is False and session["claim"] is None and session["email"] == account["email"]
    assert (await rpc("acos_dashboard_get", {"path": "/companies"}, auth=account))["status"] == 401
    assert (await rpc("acos_dashboard_claim", {"code": " "}, auth=account))["status"] == 422

    await rpc("acos_dashboard_claim", {"code": "wrong"}, auth=account)
    assert (await rpc("acos_dashboard_session", {}, auth=account))["claim"]["status"] == "pending"
    assert await _runner().process_claims() >= 1
    claim = (await rpc("acos_dashboard_session", {}, auth=account))["claim"]
    assert claim["status"] == "rejected" and claim["error"] == "That registration code is not right."

    await rpc("acos_dashboard_claim", {"code": f"  {CODE} "}, auth=account)
    await _runner().process_claims()
    session = await rpc("acos_dashboard_session", {}, auth=account)
    assert session["linked"] is True and session["claim"]["status"] == "linked"
    assert await rpc("acos_dashboard_claim", {"code": "anything"}, auth=account) == {"ok": True, "linked": True}
    async with new_session(Scope(system=True)) as s:
        user = (await s.execute(select(User).where(User.auth_id == uuid.UUID(account["sub"])))).scalar_one()
        assert user.email == account["email"]
        claims = (await s.execute(select(OwnerClaim).where(OwnerClaim.auth_id == user.auth_id)
                                  .order_by(OwnerClaim.created_at))).scalars().all()
    assert all(c.code_hash != CODE and len(c.code_hash) == 64 for c in claims)
    assert code_hash(f" {CODE}") == claims[-1].code_hash

    # Guessing is slow: five tries an hour per account.
    guesser = _account()
    for _ in range(5):
        assert (await rpc("acos_dashboard_claim", {"code": "guess"}, auth=guesser))["ok"] is True
    assert (await rpc("acos_dashboard_claim", {"code": CODE}, auth=guesser))["status"] == 429


async def test_an_existing_account_is_linked_by_email(client, serverless):
    email = f"owner-{uuid.uuid4().hex[:8]}@example.com"
    headers = await register(client, email)
    account = {"sub": str(uuid.uuid4()), "email": email.upper()}
    await rpc("acos_dashboard_claim", {"code": CODE}, auth=account)
    await _runner().process_claims()
    me = await _get(client, headers, "/auth/me")
    async with new_session(Scope(system=True)) as s:
        user = (await s.execute(select(User).where(User.auth_id == uuid.UUID(account["sub"])))).scalar_one()
    assert str(user.id) == me["id"]
    # A second sign-in cannot take over an account that is already linked.
    other = {"sub": str(uuid.uuid4()), "email": email}
    await rpc("acos_dashboard_claim", {"code": CODE}, auth=other)
    await _runner().process_claims()
    claim = (await rpc("acos_dashboard_session", {}, auth=other))["claim"]
    assert claim["status"] == "rejected" and "already linked" in claim["error"]


async def test_an_account_moves_to_a_new_sign_in_once_the_old_one_is_deleted(client, serverless):
    """An owner who deleted their Supabase account and signed up again with the same email gets their ACOS account
    back with the registration code. While the old sign-in exists (acos_ops.auth_user_exists(), from the project's
    setup SQL), or without a way to check, nobody can take the account over."""
    old = await _linked_account()
    new = {"sub": str(uuid.uuid4()), "email": old["email"]}

    async def claim_as_new() -> dict:
        await rpc("acos_dashboard_claim", {"code": CODE}, auth=new)
        await _runner().process_claims()
        return await rpc("acos_dashboard_session", {}, auth=new)

    assert (await claim_as_new())["claim"]["status"] == "rejected"  # no way to check: an older setup
    async with new_session() as s:
        await s.execute(text("CREATE SCHEMA acos_ops"))
        await s.execute(text("CREATE TABLE acos_ops.auth_users (id uuid PRIMARY KEY)"))
        await s.execute(text("INSERT INTO acos_ops.auth_users VALUES (:old), (:new)"),
                        {"old": old["sub"], "new": new["sub"]})
        await s.execute(text("CREATE FUNCTION acos_ops.auth_user_exists(uuid) RETURNS boolean LANGUAGE sql AS "
                             "'SELECT EXISTS (SELECT FROM acos_ops.auth_users WHERE id = $1)'"))
        await s.commit()
    try:
        session = await claim_as_new()  # the old sign-in still works
        assert session["linked"] is False and "already linked" in session["claim"]["error"]

        # A failing check counts as "can't tell", and the other claims in the same run still go through.
        async with new_session() as s:
            await s.execute(text("ALTER FUNCTION acos_ops.auth_user_exists(uuid) RENAME TO auth_user_exists_ok"))
            await s.execute(text("CREATE FUNCTION acos_ops.auth_user_exists(uuid) RETURNS boolean "
                                 "LANGUAGE plpgsql AS $$BEGIN RAISE EXCEPTION 'no access'; END$$"))
            await s.commit()
        bystander = _account()
        await rpc("acos_dashboard_claim", {"code": CODE}, auth=new)
        await rpc("acos_dashboard_claim", {"code": CODE}, auth=bystander)
        await _runner().process_claims()
        assert (await rpc("acos_dashboard_session", {}, auth=new))["claim"]["status"] == "rejected"
        assert (await rpc("acos_dashboard_session", {}, auth=bystander))["linked"] is True
        async with new_session() as s:
            await s.execute(text("DROP FUNCTION acos_ops.auth_user_exists(uuid)"))
            await s.execute(text("ALTER FUNCTION acos_ops.auth_user_exists_ok(uuid) RENAME TO auth_user_exists"))
            await s.commit()

        async with new_session() as s:  # the owner deletes it in Supabase
            await s.execute(text("DELETE FROM acos_ops.auth_users WHERE id = :old"), {"old": old["sub"]})
            await s.commit()
        session = await claim_as_new()
        assert session["linked"] is True and session["claim"]["status"] == "linked"
        assert (await rpc("acos_dashboard_session", {}, auth=old))["linked"] is False
        async with new_session(Scope(system=True)) as s:
            users = (await s.execute(select(User).where(func.lower(User.email) == old["email"]))).scalars().all()
        assert len(users) == 1 and str(users[0].auth_id) == new["sub"]  # the same ACOS account, moved
    finally:
        async with new_session() as s:
            await s.execute(text("DROP SCHEMA acos_ops CASCADE"))
            await s.commit()


async def test_a_linked_account_can_be_given_a_password_for_a_server(client, serverless):
    """Moving to a server: the owner linked through Supabase Auth sets an ACOS password and signs in with it."""
    account = _account()
    await rpc("acos_dashboard_claim", {"code": CODE}, auth=account)
    await _runner().process_claims()
    login = {"email": account["email"], "password": "a new server password"}
    assert (await client.post("/auth/login", json=login)).status_code == 401
    assert await set_password(account["email"].upper(), login["password"])
    r = await client.post("/auth/login", json=login)
    assert r.status_code == 200, r.text
    assert not await set_password("nobody@example.com", "whatever-password")


async def test_the_dashboard_reads_the_cache_and_sends_changes_through_the_runner(serverless):
    account = await _linked_account()
    assert await _get_cached(account, "/companies") in (
        {"ok": True, "pending": True},
        # an earlier test's runner may have warmed it already
        {**(await _get_cached(account, "/companies")), "pending": False})
    runner = _runner()
    await runner.refresh_cache()
    cached = await _get_cached(account, "/companies")
    assert cached["pending"] is False and cached["status"] == 200 and json.loads(cached["body"]) == []
    assert cached["content_type"] == "application/json" and cached["refreshed_at"]
    me = await _get_cached(account, "/auth/me")  # read ahead of time without being asked for
    assert json.loads(me["body"])["email"] == account["email"]

    sent = await rpc("acos_dashboard_send", {"method": "post", "path": "/companies",
                                             "body": {"name": "Serverless Co", "ai_budget_limit": "5"}}, auth=account)
    assert sent["ok"] is True
    pending = await rpc("acos_dashboard_result", {"id": sent["id"]}, auth=account)
    assert pending == {"ok": True, "done": False, "status": None, "body": None}
    assert await runner.process_commands() == 1
    # Carried out, but reported done only once the dashboard's cache shows the change.
    assert (await rpc("acos_dashboard_result", {"id": sent["id"]}, auth=account))["done"] is False
    await runner.refresh_cache()
    result = await rpc("acos_dashboard_result", {"id": sent["id"]}, auth=account)
    assert result["done"] is True and result["status"] == 201
    company = json.loads(result["body"])
    async with new_session(Scope(system=True)) as s:
        assert (await s.get(DashboardCommand, uuid.UUID(sent["id"]))).body is None  # not kept after use

    await runner.refresh_cache()
    assert [c["name"] for c in json.loads((await _get_cached(account, "/companies"))["body"])] == ["Serverless Co"]
    overview = await _get_cached(account, f"/companies/{company['id']}/overview")
    assert overview["status"] == 200
    # Paths the owner asked for are kept fresh too, including ones that fail.
    assert (await _get_cached(account, "/companies/not-a-uuid"))["pending"] is True
    await runner.refresh_cache()
    assert (await _get_cached(account, "/companies/not-a-uuid"))["status"] == 422

    # Errors come back as the API's own answer.
    bad = await rpc("acos_dashboard_send", {"method": "PATCH", "path": f"/companies/{company['id']}",
                                            "body": {"name": "x"}}, auth=account)
    await runner.process_commands()
    assert (await rpc("acos_dashboard_result", {"id": bad["id"]}, auth=account))["status"] == 422

    # Only API paths, only changes, only your own results.
    for body in ({"method": "GET", "path": "/companies"}, {"method": "POST", "path": "/auth/register"},
                 {"method": "POST", "path": "/companies/../auth/login"}, {"method": "POST"}):
        assert (await rpc("acos_dashboard_send", body, auth=account))["status"] == 400
    assert (await rpc("acos_dashboard_get", {"path": "/public/sites/x/signup"}, auth=account))["status"] == 400
    assert (await rpc("acos_dashboard_send", {"method": "POST", "path": "/companies", "body": "x" * 70000},
                      auth=account))["status"] == 413
    stranger = await _linked_account()
    assert (await rpc("acos_dashboard_result", {"id": sent["id"]}, auth=stranger))["status"] == 404
    await runner.refresh_cache()
    assert json.loads((await _get_cached(stranger, "/companies"))["body"]) == []
    assert (await rpc("acos_dashboard_result", {"id": "nope"}, auth=account))["status"] == 404


async def test_waking_the_runner_is_debounced(serverless):
    async with new_session() as s:
        await s.execute(text("CREATE SCHEMA acos_ops"))
        await s.execute(text("CREATE TABLE acos_ops.calls (at TIMESTAMPTZ DEFAULT now())"))
        await s.execute(text("CREATE FUNCTION acos_ops.dispatch() RETURNS void LANGUAGE sql AS "
                             "'INSERT INTO acos_ops.calls DEFAULT VALUES'"))
        await s.execute(text("UPDATE runner_state SET heartbeat_at = NULL, woken_at = NULL, started_at = NULL"))
        await s.commit()
    try:
        account = await _linked_account()  # claiming wakes the runner

        async def calls() -> int:
            async with new_session() as s:
                return (await s.execute(text("SELECT count(*) FROM acos_ops.calls"))).scalar_one()

        assert await calls() == 1
        assert await rpc("acos_dashboard_wake", {}, auth=account) == {"ok": True, "woken": False}  # just started
        async with new_session() as s:  # the run started and is reporting in
            await s.execute(text("UPDATE runner_state SET started_at = now(), heartbeat_at = now()"))
            await s.commit()
        assert (await rpc("acos_dashboard_wake", {}, auth=account))["woken"] is False
        async with new_session() as s:  # ... and finished
            await s.execute(text("UPDATE runner_state SET heartbeat_at = NULL"))
            await s.commit()
        assert (await rpc("acos_dashboard_wake", {}, auth=account))["woken"] is True
        assert await calls() == 2
        assert (await rpc("acos_dashboard_wake", {}))["status"] == 401
    finally:
        async with new_session() as s:
            await s.execute(text("DROP SCHEMA acos_ops CASCADE"))
            await s.execute(text("UPDATE runner_state SET heartbeat_at = NULL, woken_at = NULL, started_at = NULL"))
            await s.commit()


async def test_the_dashboard_sees_whether_github_accepted_the_wake_up(serverless):
    """acos_ops.wake_status() (the project's setup SQL, docs/SERVERLESS.md) reports GitHub's answer to the latest
    wake-up, so the dashboard can say when the wake-up token stopped working. The session passes it on to linked
    accounts only, and works without it."""
    stranger = _account()
    account = await _linked_account()

    async def wake(auth: dict):
        return (await rpc("acos_dashboard_session", {}, auth=auth))["runner"]["wake"]

    assert await wake(account) is None  # no setup SQL
    status = {"token": True, "at": "2026-12-05T13:29:26+00:00", "status": 401, "error": None}
    async with new_session() as s:
        await s.execute(text("CREATE SCHEMA acos_ops"))
        await s.execute(text("CREATE FUNCTION acos_ops.wake_status() RETURNS jsonb LANGUAGE sql AS "
                             f"$$SELECT '{json.dumps(status)}'::jsonb$$"))
        await s.commit()
    try:
        assert await wake(account) == status
        assert await wake(stranger) is None
        async with new_session() as s:  # a failing status function does not break the dashboard
            await s.execute(text("CREATE OR REPLACE FUNCTION acos_ops.wake_status() RETURNS jsonb "
                                 "LANGUAGE plpgsql AS $$BEGIN RAISE EXCEPTION 'broken'; END$$"))
            await s.commit()
        session = await rpc("acos_dashboard_session", {}, auth=account)
        assert session["ok"] is True and session["linked"] is True and session["runner"]["wake"] is None
    finally:
        async with new_session() as s:
            await s.execute(text("DROP SCHEMA acos_ops CASCADE"))
            await s.commit()


async def test_the_owner_replaces_the_wake_up_token_from_the_dashboard(serverless):
    """A regenerated wake-up token used to need SQL in Supabase's editor. The owner pastes it in the dashboard
    instead: it goes to acos_ops.set_dispatch_token() (the setup SQL; Vault in production) and is tried at once."""
    stranger = _account()
    account = await _linked_account()
    token = "github_pat_" + "A1b2C3d4_" * 9

    async def save(value, auth=account):
        return await rpc("acos_dashboard_wake_token", {"token": value}, auth=auth)

    assert (await save(token, auth=stranger))["status"] == 401
    assert (await save(token))["status"] == 501  # an older setup: the owner is told what to run
    async with new_session() as s:
        await s.execute(text("CREATE SCHEMA acos_ops"))
        await s.execute(text("CREATE TABLE acos_ops.calls (what TEXT, value TEXT)"))
        await s.execute(text("CREATE FUNCTION acos_ops.set_dispatch_token(token TEXT) RETURNS void LANGUAGE sql AS "
                             "$$INSERT INTO acos_ops.calls VALUES ('token', token)$$"))
        await s.execute(text("CREATE FUNCTION acos_ops.dispatch() RETURNS void LANGUAGE sql AS "
                             "$$INSERT INTO acos_ops.calls VALUES ('dispatch', NULL)$$"))
        await s.execute(text("UPDATE runner_state SET woken_at = NULL WHERE id"))
        await s.commit()
    try:
        for bad in ("", "my-new-key", "github_pat_short", f"  {token} trailing", 12345, "sk-ant-" + "x" * 40):
            assert (await save(bad))["status"] == 422, bad
        assert await save(f"  {token}\n") == {"ok": True}  # pasted with spaces around it
        async with new_session() as s:
            calls = (await s.execute(text("SELECT what, value FROM acos_ops.calls"))).all()
            woken = (await s.execute(text("SELECT woken_at FROM runner_state"))).scalar()
        assert calls == [("token", token), ("dispatch", None)]  # stored, then tried
        assert woken is not None  # the dashboard shows the agents starting while GitHub answers
        assert (await save("ghp_" + "Z9" * 18))["ok"] is True  # a classic token works too

        for _ in range(8):  # ten tries an hour
            await save("ghp_" + "Z9" * 18)
        assert (await save(token))["status"] == 429
    finally:
        async with new_session() as s:
            await s.execute(text("DROP SCHEMA acos_ops CASCADE"))
            await s.commit()


async def test_a_change_sent_while_a_run_finishes_starts_the_next_run(serverless):
    """The database does not wake a new run while the current one reports in, so the current one checks for changes
    once more after it has stopped reporting in, and asks for the next run if it finds one."""
    account = await _linked_account()
    runner = _runner(budget=30, linger=0, poll=0.05)
    final_refresh = runner.refresh_cache
    sent: list[dict] = []

    async def refresh_and_receive_a_change() -> None:
        await final_refresh()
        if not sent:  # the owner connects Stripe during the run's last refresh
            sent.append(await rpc("acos_dashboard_send", {"method": "PUT", "path": "/integrations/stripe",
                                                          "body": {"secret_key": "rk_test_x"}}, auth=account))

    runner.refresh_cache = refresh_and_receive_a_change
    await runner.run()
    assert sent and sent[0]["ok"] is True
    assert (await rpc("acos_dashboard_result", {"id": sent[0]["id"]}, auth=account))["done"] is False
    assert runner.more_work is True  # the workflow starts the next run, which carries it out
    assert await _runner().process_commands() >= 1
    assert await _runner().pending() == 0


async def _owner_last_seen(ago: str | None) -> None:
    async with new_session() as s:
        await s.execute(text("UPDATE runner_state SET owner_seen_at = "
                             + ("NULL" if ago is None else f"now() - interval '{ago}'") + " WHERE id"))
        await s.commit()


async def test_the_agents_stay_awake_while_the_owner_has_the_dashboard_open(serverless):
    """Without a working wake-up token, only GitHub's schedule (which can take hours) would start a run for a change
    made in the dashboard. So while the owner's dashboard keeps asking for the agents' status, a run with nothing to
    do stays and carries out their changes; once they leave, it ends."""
    account = await _linked_account()  # the owner's dashboard asked for the agents' status: they are here
    runner = _runner(budget=120, linger=0, poll=0.05, owner_window=60)
    refreshed = asyncio.Event()
    refresh = runner.refresh_cache

    async def refresh_and_say_so() -> None:
        await refresh()
        refreshed.set()

    runner.refresh_cache = refresh_and_say_so
    outcome: dict = {}

    async def owner() -> None:
        await refreshed.wait()  # the run has done everything it came for: only the owner's presence keeps it
        await asyncio.sleep(0.3)
        sent = await rpc("acos_dashboard_send", {"method": "POST", "path": "/companies",
                                                 "body": {"name": "Watched Co", "ai_budget_limit": "5"}}, auth=account)
        for _ in range(600):
            await rpc("acos_dashboard_session", {}, auth=account)  # the dashboard's status poll
            outcome.update(await rpc("acos_dashboard_result", {"id": sent["id"]}, auth=account))
            if outcome["done"]:
                break
            await asyncio.sleep(0.05)
        await _owner_last_seen("2 minutes")  # the owner closes the dashboard

    dashboard = asyncio.create_task(owner())
    started = time.monotonic()
    await runner.run()
    await dashboard
    assert outcome["done"] and outcome["status"] == 201
    assert time.monotonic() - started < 60 and runner.more_work is False  # it ended once the owner left


async def test_a_run_hands_over_to_the_next_while_the_owner_is_there(serverless):
    """When a run's time is up and the owner is still there, the workflow starts the next run (with its own token),
    and the dashboard shows the agents as starting meanwhile, rather than asleep with a wake-up that fails."""
    account = await _linked_account()
    await _owner_last_seen("5 seconds")
    runner = _runner(budget=0.5, linger=0, poll=0.05, owner_window=60)
    started = time.monotonic()
    await runner.run()
    assert time.monotonic() - started >= 0.5  # it stayed for its whole budget, with nothing to do
    assert runner.more_work is True
    state = (await rpc("acos_dashboard_session", {}, auth=account))["runner"]
    assert state["heartbeat_at"] is None and state["woken_at"] >= state["finished_at"]

    await _owner_last_seen("2 minutes")
    runner = _runner(budget=0.5, linger=0, poll=0.05, owner_window=60)
    await runner.run()
    assert runner.more_work is False


async def test_the_dashboard_records_the_owners_visits_sparingly(serverless):
    """Only a linked owner counts, and a dashboard left open writes at most every 20 seconds, not on every poll."""
    async def seen():
        async with new_session() as s:
            return (await s.execute(text("SELECT owner_seen_at FROM runner_state"))).scalar()

    await _owner_last_seen(None)
    await rpc("acos_dashboard_session", {}, auth=_account())  # signed in, not linked
    assert await seen() is None
    account = await _linked_account()
    first = await seen()
    assert first is not None
    await rpc("acos_dashboard_session", {}, auth=account)
    assert await seen() == first


async def test_the_owner_is_served_while_a_task_runs(serverless):
    """One task can take minutes (a slow model, a long answer). Meanwhile the run keeps reporting in and carries out
    the owner's changes, and the dashboard shows them, instead of looking stuck until the task ends."""
    account = await _linked_account()
    worker = make_worker()
    seen: dict = {}

    async def heartbeat() -> str:
        return (await rpc("acos_dashboard_session", {}, auth=account))["runner"]["heartbeat_at"]

    async def slow_task() -> bool:
        if seen:
            return False  # one task only
        seen["first_heartbeat"] = await heartbeat()
        sent = await rpc("acos_dashboard_send", {"method": "POST", "path": "/companies",
                                                 "body": {"name": "Busy Co", "ai_budget_limit": "5"}}, auth=account)
        for _ in range(200):  # the agent is still thinking...
            await asyncio.sleep(0.05)
            result = await rpc("acos_dashboard_result", {"id": sent["id"]}, auth=account)
            if result["done"]:
                seen["status"] = result["status"]
                break
        seen["later_heartbeat"] = await heartbeat()
        return True

    worker.run_once = slow_task
    await _runner(worker=worker, budget=30, linger=0, poll=0.05).run()
    assert seen["status"] == 201  # carried out and visible while the task was still running
    assert seen["later_heartbeat"] > seen["first_heartbeat"]


async def test_the_run_reports_in_while_it_refreshes_the_dashboard(serverless):
    """The dashboard calls the agents asleep after 45 seconds without a report. Refreshing its cache can take a
    while (the database is far from GitHub's runners), and the run keeps reporting in meanwhile."""
    account = await _linked_account()
    runner = _runner(budget=30, linger=0, poll=0.05, beat=0.05)
    refresh = runner.refresh_cache
    beats: list[str] = []

    async def slow_refresh() -> None:
        beats.append((await rpc("acos_dashboard_session", {}, auth=account))["runner"]["heartbeat_at"])
        await asyncio.sleep(0.5)
        beats.append((await rpc("acos_dashboard_session", {}, auth=account))["runner"]["heartbeat_at"])
        await refresh()

    runner.refresh_cache = slow_refresh
    await runner.run()
    assert beats[1] > beats[0]


async def test_a_run_carries_out_changes_runs_the_agents_and_reports_in(serverless):
    account = await _linked_account()
    sent = await rpc("acos_dashboard_send", {"method": "POST", "path": "/companies",
                                             "body": {"name": "Runner Co", "ai_budget_limit": "5"}}, auth=account)
    runner = _runner(budget=60, linger=0, poll=0.05, run_url="https://github.com/o/r/actions/runs/1")
    await runner.run()
    company = json.loads((await rpc("acos_dashboard_result", {"id": sent["id"]}, auth=account))["body"])

    start = await rpc("acos_dashboard_send", {"method": "POST", "path": f"/companies/{company['id']}/start",
                                              "body": {}}, auth=account)
    stats = await runner.run()
    assert (await rpc("acos_dashboard_result", {"id": start["id"]}, auth=account))["status"] == 200
    assert stats["tasks"] >= 7 and runner.more_work is False
    overview = json.loads((await _get_cached(account, f"/companies/{company['id']}/overview"))["body"])
    assert overview["tasks"].get("succeeded", 0) >= 7 and overview["latest_product"]
    session = await rpc("acos_dashboard_session", {}, auth=account)
    runner_state = session["runner"]
    assert runner_state["heartbeat_at"] is None and runner_state["finished_at"]
    assert runner_state["run_url"] == "https://github.com/o/r/actions/runs/1"
