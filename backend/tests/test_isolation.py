"""Multi-company isolation: one owner can never read or change another owner's companies, and one company's
scope can never see another company's rows, enforced by PostgreSQL row-level security."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.config import get_settings
from app.db import Scope, new_session
from app.main import check_database_role
from app.models import Agent, Approval, AuditLog, Company, Task
from tests.conftest import create_company, register


async def test_register_login_and_me(client):
    email = f"me-{uuid.uuid4().hex[:8]}@example.com"
    headers = await register(client, email)
    me = await client.get("/auth/me", headers=headers)
    assert me.status_code == 200 and me.json()["email"] == email

    bad = await client.post("/auth/login", json={"email": email, "password": "wrong password!!"})
    assert bad.status_code == 401
    good = await client.post("/auth/login", json={"email": email, "password": "correct horse battery"})
    assert good.status_code == 200

    assert (await client.get("/auth/me")).status_code == 401
    assert (await client.get("/auth/me", headers={"Authorization": "Bearer nonsense"})).status_code == 401


async def test_registration_closed_after_first_user(client, monkeypatch):
    await register(client)
    monkeypatch.setattr(get_settings(), "allow_registration", False)
    r = await client.post("/auth/register", json={"email": "late@example.com", "password": "correct horse battery"})
    assert r.status_code == 403


async def test_database_role_cannot_bypass_rls():
    await check_database_role()  # raises if the role is a superuser or has BYPASSRLS


async def test_owner_cannot_reach_another_owners_company(client):
    alice, bob = await register(client), await register(client)
    company = await create_company(client, alice, name="Alice Co")
    cid = company["id"]

    listed = await client.get("/companies", headers=bob)
    assert all(c["id"] != cid for c in listed.json())

    for method, path in [
        ("get", f"/companies/{cid}"),
        ("patch", f"/companies/{cid}"),
        ("post", f"/companies/{cid}/start"),
        ("post", f"/companies/{cid}/pause"),
        ("get", f"/companies/{cid}/overview"),
        ("get", f"/companies/{cid}/agents"),
        ("get", f"/companies/{cid}/tasks"),
        ("get", f"/companies/{cid}/decisions"),
        ("get", f"/companies/{cid}/opportunities"),
        ("get", f"/companies/{cid}/sources"),
        ("get", f"/companies/{cid}/products"),
        ("get", f"/companies/{cid}/approvals"),
        ("get", f"/companies/{cid}/audit"),
        ("get", f"/companies/{cid}/finance"),
        ("get", f"/companies/{cid}/events"),
    ]:
        kwargs = {"json": {}} if method in ("patch", "post") else {}
        r = await getattr(client, method)(path, headers=bob, **kwargs)
        assert r.status_code == 404, f"{method.upper()} {path} returned {r.status_code}"

    # Alice still sees her company and its five founding agents.
    agents = await client.get(f"/companies/{cid}/agents", headers=alice)
    assert agents.status_code == 200 and len(agents.json()) == 5


async def test_owner_cannot_resolve_another_owners_approval(client):
    alice, bob = await register(client), await register(client)
    company = await create_company(client, alice)
    cid = uuid.UUID(company["id"])
    async with new_session(Scope(company_id=cid)) as session:
        approval = Approval(company_id=cid, action_type="budget_increase", title="More budget",
                            action_payload={"proposed_increase": "1"})
        session.add(approval)
        await session.commit()
    assert (await client.post(f"/approvals/{approval.id}/approve", headers=bob)).status_code == 404
    assert all(a["id"] != str(approval.id) for a in (await client.get("/approvals", headers=bob)).json())
    assert any(a["id"] == str(approval.id) for a in (await client.get("/approvals", headers=alice)).json())


async def test_agent_manager_must_belong_to_same_company(client):
    alice = await register(client)
    a = await create_company(client, alice)
    b = await create_company(client, alice)
    b_agents = (await client.get(f"/companies/{b['id']}/agents", headers=alice)).json()
    r = await client.post(f"/companies/{a['id']}/agents", headers=alice, json={
        "name": "Dev", "role": "backend_developer", "title": "Backend Developer", "department_key": "technology",
        "manager_id": b_agents[0]["id"], "instructions": "Write backend code carefully.",
    })
    assert r.status_code == 422


async def test_row_level_security_scopes(client):
    alice = await register(client)
    a = uuid.UUID((await create_company(client, alice))["id"])
    bob = await register(client)
    b = uuid.UUID((await create_company(client, bob))["id"])

    async with new_session(Scope(company_id=a)) as session:
        rows = (await session.execute(select(Agent.company_id))).scalars().all()
        assert rows and set(rows) == {a}
        assert (await session.execute(select(func.count()).select_from(Company))).scalar_one() == 1

    # No scope at all: nothing is visible.
    async with new_session(Scope()) as session:
        assert (await session.execute(select(func.count()).select_from(Agent))).scalar_one() == 0
        assert (await session.execute(select(func.count()).select_from(Company))).scalar_one() == 0

    # A session scoped to company B cannot write rows into company A.
    async with new_session(Scope(company_id=b)) as session:
        session.add(Agent(company_id=a, name="Intruder", role="spy", title="Spy"))
        with pytest.raises(DBAPIError, match="row-level security"):
            await session.flush()

    # Even with full visibility, a task in B cannot be assigned to an agent of A (composite foreign key).
    async with new_session(Scope(system=True)) as session:
        a_agent = (await session.execute(select(Agent.id).where(Agent.company_id == a).limit(1))).scalar_one()
        session.add(Task(company_id=b, kind="ceo.plan", title="cross-tenant", assigned_agent_id=a_agent))
        with pytest.raises(IntegrityError):
            await session.flush()


async def test_audit_log_is_append_only(client):
    alice = await register(client)
    cid = uuid.UUID((await create_company(client, alice))["id"])
    async with new_session(Scope(company_id=cid)) as session:
        entry = (await session.execute(select(AuditLog).where(AuditLog.company_id == cid).limit(1))).scalar_one()
        with pytest.raises(DBAPIError, match="append-only"):
            await session.execute(text("UPDATE audit_logs SET summary = 'tampered' WHERE id = :id"), {"id": entry.id})
    async with new_session(Scope(company_id=cid)) as session:
        with pytest.raises(DBAPIError, match="append-only"):
            await session.execute(text("DELETE FROM audit_logs WHERE id = :id"), {"id": entry.id})
