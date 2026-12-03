"""Build phase: GitHub connection, coding agents, CI gate, reviews, owner merge approvals and escalation.

GitHub is replaced by the in-memory fake in ``tests/fake_github.py``, which runs the repository's real tests as
its CI, so these tests also prove that simulated agent code passes the CI the platform generates.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select, text

from app.build.github import FileWrite
from app.build.repo import ChangeRejected, branch_name, repo_name, validate_changes
from app.config import normalize_database_url
from app.crypto import SecretError, decrypt, encrypt, hint
from app.db import Scope, new_session
from app.models import Integration
from app.orchestration import outputs as o
from tests.conftest import create_company, make_worker, register

TOKEN = "ghp_test_0123456789abcdefghij"


async def _get(client, headers, path):
    r = await client.get(path, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


async def _build_ready_company(client, headers, **settings) -> tuple[str, str]:
    company = await create_company(client, headers, settings=settings) if settings else \
        await create_company(client, headers)
    cid = company["id"]
    assert (await client.post(f"/companies/{cid}/start", headers=headers, json={})).status_code == 200
    assert await make_worker().drain() == 7
    products = await _get(client, headers, f"/companies/{cid}/products")
    assert products[0]["status"] == "ready_for_build"
    return cid, products[0]["id"]


async def _connect(client, headers, token=TOKEN):
    return await client.put("/integrations/github", headers=headers, json={"token": token})


async def _pending(client, headers, cid):
    approvals = await _get(client, headers, "/approvals")
    return [a for a in approvals if a["company_id"] == cid]


# --- units ---------------------------------------------------------------------------------------------


def _change(path, content="x", action="write"):
    return o.FileChange(path=path, action=action, content=content)


@pytest.mark.parametrize("path", [
    ".github/workflows/ci.yml", ".GitHub/workflows/evil.yml", ".github", ".git/config", "/etc/passwd",
    "../outside.txt", "a/../../outside.txt", "dir\\file.py", "", "a" * 201,
])
def test_agents_cannot_write_outside_the_repo_or_change_ci(path):
    with pytest.raises(ChangeRejected):
        validate_changes([_change(path)])


def test_change_set_limits():
    assert validate_changes([_change("src/app.py", "print(1)"), _change("old.py", "", "delete")]) == [
        FileWrite("src/app.py", "print(1)"), FileWrite("old.py", None)]
    assert validate_changes([_change("./docs//guide.md")])[0].path == "docs/guide.md"
    with pytest.raises(ChangeRejected, match="empty"):
        validate_changes([])
    with pytest.raises(ChangeRejected, match="twice"):
        validate_changes([_change("a.py"), _change("./a.py")])
    with pytest.raises(ChangeRejected, match="Too many"):
        validate_changes([_change(f"f{i}.py") for i in range(26)])
    with pytest.raises(ChangeRejected, match="larger"):
        validate_changes([_change("big.txt", "x" * 100_001)])


def test_names():
    assert branch_name(0, "Add the core: domain module!") == "acos/01-add-the-core-domain-module"
    assert repo_name("Flaky Test Detector (CI)") == "flaky-test-detector-ci"
    assert repo_name("!!!") == "acos-product"


def test_secrets_are_encrypted_and_bound_to_their_owner():
    sealed = encrypt(TOKEN, bound_to="owner-a")
    assert TOKEN not in sealed and sealed.startswith("v1:")
    assert decrypt(sealed, bound_to="owner-a") == TOKEN
    assert encrypt(TOKEN, bound_to="owner-a") != sealed  # random nonce
    with pytest.raises(SecretError):
        decrypt(sealed, bound_to="owner-b")
    tampered = sealed[:-4] + ("AAAA" if not sealed.endswith("AAAA") else "BBBB")
    with pytest.raises(SecretError):
        decrypt(tampered, bound_to="owner-a")
    assert hint(TOKEN) == "…ghij" and hint("short") == "…"


@pytest.mark.parametrize("raw, expected", [
    ("postgres://u:p@h/db", "postgresql+asyncpg://u:p@h/db"),
    ("postgresql://u:p@h:5432/db?sslmode=require&channel_binding=require",
     "postgresql+asyncpg://u:p@h:5432/db?ssl=require"),
    ("postgresql+asyncpg://u:p@ep-x-pooler.eu.aws.neon.tech/db?sslmode=require",
     "postgresql+asyncpg://u:p@ep-x-pooler.eu.aws.neon.tech/db?ssl=require&prepared_statement_cache_size=0"),
    ("postgresql+asyncpg://acos:acos@localhost:5432/acos", "postgresql+asyncpg://acos:acos@localhost:5432/acos"),
])
def test_database_url_normalisation(raw, expected):
    assert normalize_database_url(raw) == expected


# --- GitHub connection ---------------------------------------------------------------------------------


async def test_connect_github_stores_only_an_encrypted_token(client, fake_github):
    owner = await register(client)
    assert (await _get(client, owner, "/integrations/github"))["connected"] is False
    bad = await _connect(client, owner, "ghp_wrong_0123456789abcdef")
    assert bad.status_code == 422 and "rejected" in bad.json()["detail"]

    r = await _connect(client, owner)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body == {**body, "connected": True, "account_login": "acos-test", "token_hint": "…ghij", "warnings": []}
    assert TOKEN not in r.text

    async with new_session(Scope(system=True)) as s:
        row = (await s.execute(select(Integration))).scalars().all()[-1]
        assert TOKEN not in row.token_ciphertext
        assert decrypt(row.token_ciphertext, bound_to=str(row.owner_id)) == TOKEN

    other = await register(client)
    assert (await _get(client, other, "/integrations/github"))["connected"] is False

    fake_github.scopes = "repo"  # a classic token without the workflow scope
    warned = (await _connect(client, owner)).json()
    assert "workflow" in warned["warnings"][0]

    assert (await client.delete("/integrations/github", headers=owner)).json()["connected"] is False
    assert (await _get(client, owner, "/integrations/github"))["connected"] is False


async def test_integrations_are_isolated_by_row_level_security(client, fake_github):
    a, b = await register(client), await register(client)
    await _connect(client, a)
    await _connect(client, b)
    company_a = await create_company(client, a)
    owners = {}
    async with new_session(Scope(system=True)) as s:
        for row in (await s.execute(select(Integration))).scalars():
            owners[row.owner_id] = row.id
    async with new_session(Scope(company_id=uuid.UUID(company_a["id"]))) as s:
        visible = (await s.execute(select(Integration))).scalars().all()
        assert len(visible) == 1  # only the company owner's own connection
        visible_owner = visible[0].owner_id
        assert visible_owner in owners
        # A company-scoped session (the worker) cannot change or forge credentials.
        changed = await s.execute(text("UPDATE integrations SET account_login = 'x'"))
        assert changed.rowcount == 0
        assert (await s.execute(text("DELETE FROM integrations"))).rowcount == 0
        with pytest.raises(Exception, match="row-level security"):
            await s.execute(text("INSERT INTO integrations (owner_id, provider, account_login, token_ciphertext) "
                                 "VALUES (:o, 'github', 'x', 'v1:x')"), {"o": visible_owner})


# --- builds ----------------------------------------------------------------------------------------------


async def test_full_build_with_ci_fix_review_and_owner_merges(client, fake_github):
    owner = await register(client)
    cid, product_id = await _build_ready_company(client, owner)

    blocked = await client.post(f"/companies/{cid}/builds", headers=owner, json={"product_id": product_id})
    assert blocked.status_code == 409 and "Connect GitHub" in blocked.json()["detail"]
    await _connect(client, owner)

    fake_github.fail_runs = 1  # the first pull request's first CI run fails
    started = await client.post(f"/companies/{cid}/builds", headers=owner,
                                json={"product_id": product_id, "repo_name": "northwind-app"})
    assert started.status_code == 201, started.text
    build_id = started.json()["id"]
    company = await _get(client, owner, f"/companies/{cid}")
    assert company["status"] == "running" and company["stage"] == "building"
    again = await client.post(f"/companies/{cid}/builds", headers=owner, json={"product_id": product_id})
    assert again.status_code == 409

    worker = make_worker()
    await worker.drain()
    build = await _get(client, owner, f"/companies/{cid}/builds/{build_id}")
    assert build["repo_full_name"] == "acos-test/northwind-app" and build["private"] is True
    assert build["stack"] == "python" and len(build["plan"]) == 3
    first = build["pull_requests"][0]
    assert first["number"] == 1 and first["status"] == "awaiting_approval"
    assert first["fix_attempts"] == 1 and first["ci_status"] == "success"  # failed once, fixed, passed
    assert first["review"]["approved"] is True and first["branch"].startswith("acos/01-")
    company = await _get(client, owner, f"/companies/{cid}")
    assert company["status"] == "paused" and company["pause_reason"] == "awaiting_owner"

    repo = fake_github.repos["acos-test/northwind-app"]
    scaffold = fake_github.files(repo.refs["main"])
    assert {".github/workflows/ci.yml", "pytest.ini", "requirements.txt", "docs/BUILD_PLAN.md"} <= set(scaffold)
    assert b"pytest" in scaffold[".github/workflows/ci.yml"]

    tasks = await _get(client, owner, f"/companies/{cid}/tasks")
    kinds = [t["kind"] for t in sorted(tasks, key=lambda t: t["created_at"]) if t["kind"].startswith(("build.",
                                                                                                         "code."))]
    assert kinds == ["build.plan", "code.implement", "code.ci", "code.fix", "code.ci", "code.review"]
    ci_task = next(t for t in tasks if t["kind"] == "code.ci")
    assert ci_task["status"] == "succeeded" and ci_task["output"]["checks"] >= 1  # it waited for CI

    # The owner sends PR #1 back once, then approves every merge.
    approval = (await _pending(client, owner, cid))[0]
    assert approval["action_type"] == "merge_pull_request" and approval["action_payload"]["number"] == "1"
    r = await client.post(f"/approvals/{approval['id']}/reject", headers=owner, json={"note": "Rename describe()"})
    assert r.status_code == 200
    await worker.drain()
    build = await _get(client, owner, f"/companies/{cid}/builds/{build_id}")
    assert build["pull_requests"][0]["fix_attempts"] == 2
    fix = [t for t in await _get(client, owner, f"/companies/{cid}/tasks") if t["kind"] == "code.fix"]
    assert any(t["input"].get("feedback") == "Rename describe()" for t in fix)

    for _ in range(10):
        pending = await _pending(client, owner, cid)
        if not pending:
            break
        assert pending[0]["action_type"] == "merge_pull_request"
        assert (await client.post(f"/approvals/{pending[0]['id']}/approve", headers=owner, json={})).status_code == 200
        await worker.drain()

    build = await _get(client, owner, f"/companies/{cid}/builds/{build_id}")
    assert build["status"] == "completed"
    assert [p["status"] for p in build["pull_requests"]] == ["merged"] * 3
    assert all(item["status"] == "done" for item in build["plan"])
    company = await _get(client, owner, f"/companies/{cid}")
    assert company["status"] == "idle" and company["stage"] == "built"
    assert (await _get(client, owner, f"/companies/{cid}/products"))[0]["status"] == "built"
    decisions = await _get(client, owner, f"/companies/{cid}/decisions")
    assert any(d["decision_type"] == "build_completed" for d in decisions)

    final = fake_github.files(repo.refs["main"])
    for n in (1, 2, 3):
        assert f"product/item_0{n}.py" in final and f"tests/test_item_0{n}.py" in final
    assert final[".github/workflows/ci.yml"] == scaffold[".github/workflows/ci.yml"]  # CI never changed
    assert all(not p["state"] == "open" for p in repo.pulls.values())
    assert set(repo.refs) == {"main"}  # merged branches deleted

    audit = await _get(client, owner, f"/companies/{cid}/audit")
    actions = {e["action"] for e in audit}
    assert {"build.started", "repo.created", "pr.opened", "ci.failed", "pr.updated", "pr.merged",
            "build.completed"} <= actions
    agents = await _get(client, owner, f"/companies/{cid}/agents")
    assert any(a["role"] == "software_engineer" for a in agents)


async def test_stuck_build_escalates_then_auto_merges(client, fake_github):
    owner = await register(client)
    cid, product_id = await _build_ready_company(client, owner, max_fix_attempts=1, auto_merge=True,
                                                 max_build_items=1)
    await _connect(client, owner)
    fake_github.fail_runs = 2  # the first run and the only allowed fix both fail
    r = await client.post(f"/companies/{cid}/builds", headers=owner, json={"product_id": product_id})
    build_id = r.json()["id"]
    worker = make_worker()
    await worker.drain()

    pending = await _pending(client, owner, cid)
    assert len(pending) == 1 and pending[0]["action_payload"]["kind"] == "build_stuck"
    company = await _get(client, owner, f"/companies/{cid}")
    assert company["status"] == "paused" and company["pause_reason"] == "awaiting_owner"
    build = await _get(client, owner, f"/companies/{cid}/builds/{build_id}")
    assert len(build["plan"]) == 1 and build["pull_requests"][0]["status"] == "ci_failed"
    assert "forced failure" in build["pull_requests"][0]["ci_summary"]

    r = await client.post(f"/approvals/{pending[0]['id']}/approve", headers=owner, json={"note": "Try again"})
    assert r.status_code == 200
    await worker.drain()
    build = await _get(client, owner, f"/companies/{cid}/builds/{build_id}")
    assert build["status"] == "completed"  # auto_merge: no merge approval needed
    assert build["pull_requests"][0]["status"] == "merged"
    assert not await _pending(client, owner, cid)


async def test_cancel_build_stops_work_and_frees_the_product(client, fake_github):
    owner = await register(client)
    cid, product_id = await _build_ready_company(client, owner)
    await _connect(client, owner)
    build_id = (await client.post(f"/companies/{cid}/builds", headers=owner,
                                  json={"product_id": product_id})).json()["id"]
    r = await client.post(f"/companies/{cid}/builds/{build_id}/cancel", headers=owner)
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert await make_worker().drain() == 0
    company = await _get(client, owner, f"/companies/{cid}")
    assert company["status"] == "idle" and company["stage"] == "build_ready"
    assert (await _get(client, owner, f"/companies/{cid}/products"))[0]["status"] == "ready_for_build"
    tasks = await _get(client, owner, f"/companies/{cid}/tasks")
    assert next(t for t in tasks if t["kind"] == "build.plan")["status"] == "cancelled"
    assert (await client.post(f"/companies/{cid}/builds/{build_id}/cancel", headers=owner)).status_code == 409


async def test_builds_are_private_to_their_owner(client, fake_github):
    owner, intruder = await register(client), await register(client)
    cid, product_id = await _build_ready_company(client, owner)
    await _connect(client, owner)
    build_id = (await client.post(f"/companies/{cid}/builds", headers=owner,
                                  json={"product_id": product_id})).json()["id"]
    await _connect(client, intruder)
    for method, path in [("get", f"/companies/{cid}/builds"), ("get", f"/companies/{cid}/builds/{build_id}"),
                         ("post", f"/companies/{cid}/builds/{build_id}/cancel")]:
        r = await getattr(client, method)(path, headers=intruder)
        assert r.status_code == 404
    r = await client.post(f"/companies/{cid}/builds", headers=intruder, json={"product_id": product_id})
    assert r.status_code == 404
    other_cid = (await create_company(client, intruder))["id"]
    assert (await _get(client, intruder, f"/companies/{other_cid}/builds")) == []
    r = await client.post(f"/companies/{other_cid}/builds", headers=intruder, json={"product_id": product_id})
    assert r.status_code == 404  # another company's product is invisible
    cancelled = await client.post(f"/companies/{cid}/builds/{build_id}/cancel", headers=owner)
    assert cancelled.status_code == 200  # leave no queued work behind for other tests


# --- single-service hosting ------------------------------------------------------------------------------


async def test_api_serves_the_dashboard_with_spa_fallback(tmp_path, client):
    import httpx
    from fastapi import FastAPI

    from app.main import mount_frontend

    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>dashboard</html>")
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "favicon.svg").write_text("<svg/>")
    (tmp_path.parent / "secret.txt").write_text("secret")
    app = FastAPI()
    mount_frontend(app, tmp_path)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://web") as web:
        assert (await web.get("/")).text == "<html>dashboard</html>"
        assert (await web.get("/companies/123/builds")).text == "<html>dashboard</html>"
        assert (await web.get("/assets/app.js")).text == "console.log(1)"
        assert (await web.get("/favicon.svg")).text == "<svg/>"
        assert "secret" not in (await web.get("/..%2Fsecret.txt")).text
        assert (await web.get("/api/v1/unknown")).status_code == 404

    from app import __version__

    health = (await client.get("/health")).json()
    assert health["status"] == "ok" and health["version"] == __version__ and "commit" in health


async def test_idle_worker_sleeps_until_woken_or_work_is_due(monkeypatch):
    import asyncio
    import time

    from app.orchestration import worker as worker_module

    w = make_worker()
    w.poll_seconds, w.idle_poll_seconds = 0.01, 30
    monkeypatch.setattr(worker_module, "IDLE_AFTER_EMPTY_POLLS", 2)
    calls = []

    async def no_work():
        calls.append(time.monotonic())
        return False

    async def nothing_due():
        return None

    w.run_once, w.next_due_in = no_work, nothing_due
    stop = asyncio.Event()
    runner = asyncio.create_task(w.run_forever(stop))
    await asyncio.sleep(0.3)
    idle_calls = len(calls)
    assert 2 <= idle_calls <= 4  # it backed off instead of polling every 10 ms
    worker_module.notify_work()
    await asyncio.sleep(0.05)
    assert len(calls) > idle_calls  # the owner's action woke it at once
    stop.set()
    await asyncio.wait_for(runner, 2)


async def test_registration_code_protects_a_public_deployment(client, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "registration_code", "let-me-in")
    info = (await client.get("/auth/registration")).json()
    assert info["code_required"] is True
    body = {"email": f"x-{uuid.uuid4().hex[:8]}@example.com", "password": "correct horse battery"}
    assert (await client.post("/auth/register", json=body)).status_code == 403
    assert (await client.post("/auth/register", json={**body, "registration_code": "wrong"})).status_code == 403
    assert (await client.post("/auth/register", json={**body, "registration_code": "let-me-in"})).status_code == 201
