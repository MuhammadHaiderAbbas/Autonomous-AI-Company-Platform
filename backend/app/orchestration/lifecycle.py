"""Owner-initiated company lifecycle operations: create, start, pause, resume and approval decisions."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import audit
from app.config import get_settings
from app.db import Scope, set_scope
from app.models import Approval, Company, Task
from app.orchestration.bootstrap import create_founding_team
from app.orchestration.engine import enqueue, find_agent

DEFAULT_OBJECTIVE = (
    "Discover a real, evidenced problem in an IT market that customers would pay to solve, choose the most "
    "promising opportunity and define an MVP product that a small team could build cheaply."
)
ACTIVE_STATUSES = ("queued", "running", "blocked")


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:90] or "company"


async def create_company(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    name: str,
    description: str,
    objective: str,
    ai_budget_limit: Decimal,
    settings: dict,
) -> Company:
    base = slugify(name)
    slug, n = base, 1
    taken = select(func.count()).where(Company.owner_id == user_id)
    while (await session.execute(taken.where(Company.slug == slug))).scalar_one():
        n += 1
        slug = f"{base}-{n}"
    allowed = set(get_settings().default_company_settings) | {"ai_routes"}
    company = Company(
        owner_id=user_id,
        name=name,
        slug=slug,
        description=description,
        objective=objective or DEFAULT_OBJECTIVE,
        ai_budget_limit=ai_budget_limit,
        settings={k: v for k, v in settings.items() if k in allowed},
    )
    session.add(company)
    await session.flush()
    # The founding team is created inside the new company's scope.
    await set_scope(session, Scope(user_id=user_id, company_id=company.id))
    agents = await create_founding_team(session, company)
    audit(session, action="company.created", company_id=company.id, actor_type="user", actor_id=user_id,
          actor_name="Owner", resource_type="company", resource_id=company.id,
          summary=f"Created {company.name} with {len(agents)} founding agents")
    return company


async def start_company(session: AsyncSession, company: Company, user_id: uuid.UUID, objective: str | None) -> Company:
    if company.status == "running":
        raise HTTPException(status.HTTP_409_CONFLICT, "Company is already running")
    if objective:
        company.objective = objective
    active = (
        await session.execute(
            select(func.count()).where(Task.company_id == company.id, Task.status.in_(ACTIVE_STATUSES))
        )
    ).scalar_one()
    company.status = "running"
    company.pause_reason = None
    if not active:
        cycle_id = uuid.uuid4()
        company.current_cycle_id = cycle_id
        company.stage = "planning"
        await enqueue(session, company=company, kind="ceo.plan", title="Plan the cycle and brief the directors",
                      objective=company.objective, created_by_user_id=user_id, cycle_id=cycle_id, priority=60)
    audit(session, action="company.started", company_id=company.id, actor_type="user", actor_id=user_id,
          actor_name="Owner", resource_type="company", resource_id=company.id,
          summary="Started a new cycle" if not active else "Resumed existing work")
    return company


async def pause_company(session: AsyncSession, company: Company, user_id: uuid.UUID) -> Company:
    company.status = "paused"
    company.pause_reason = "owner"
    audit(session, action="company.paused", company_id=company.id, actor_type="user", actor_id=user_id,
          actor_name="Owner", resource_type="company", resource_id=company.id, summary="Paused by owner")
    return company


async def resume_company(session: AsyncSession, company: Company, user_id: uuid.UUID) -> Company:
    if company.status != "paused":
        raise HTTPException(status.HTTP_409_CONFLICT, "Company is not paused")
    if company.pause_reason in ("budget_exhausted", "task_failed", "awaiting_owner"):
        pending = (
            await session.execute(
                select(func.count()).where(Approval.company_id == company.id, Approval.status == "pending")
            )
        ).scalar_one()
        if pending:
            raise HTTPException(status.HTTP_409_CONFLICT, "Resolve the pending approval to resume this company")
    company.status = "running"
    company.pause_reason = None
    audit(session, action="company.resumed", company_id=company.id, actor_type="user", actor_id=user_id,
          actor_name="Owner", resource_type="company", resource_id=company.id, summary="Resumed by owner")
    return company


async def resolve_approval(
    session: AsyncSession,
    approval: Approval,
    company: Company,
    user_id: uuid.UUID,
    approve: bool,
    note: str | None,
    amount: Decimal | None,
) -> Approval:
    if approval.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "Approval already resolved")
    approval.status = "approved" if approve else "rejected"
    approval.resolved_by = user_id
    approval.resolved_at = datetime.now(UTC)
    approval.resolution_note = note
    payload = approval.action_payload or {}

    if approve and approval.action_type == "budget_increase":
        increase = amount if amount is not None else Decimal(payload.get("proposed_increase", "1"))
        if increase <= 0:
            raise HTTPException(422, "Increase must be positive")
        company.ai_budget_limit = Decimal(company.ai_budget_limit) + increase
        approval.action_payload = {**payload, "approved_increase": str(increase)}
        await session.execute(
            update(Task).where(Task.company_id == company.id, Task.status == "blocked")
            .values(status="queued", run_after=func.now(), error=None)
        )
        _resume(company)
    elif approve and approval.action_type == "escalation":
        if payload.get("kind") == "task_failed":
            await session.execute(
                update(Task).where(Task.id == uuid.UUID(payload["task_id"]))
                .values(status="queued", attempts=0, run_after=func.now(), completed_at=None)
            )
        elif payload.get("kind") == "research_exhausted":
            settings = dict(company.settings or {})
            defaults = get_settings().default_company_settings
            current = settings.get("max_research_rounds", defaults["max_research_rounds"])
            settings["max_research_rounds"] = int(current) + 2
            company.settings = settings
            ceo = await find_agent(session, company.id, "ceo")
            parent = await session.get(Task, approval.task_id) if approval.task_id else None
            next_round = int(payload.get("round", 1)) + 1
            await enqueue(session, company=company, kind="research.discover",
                          title=f"Research round {next_round}: discover IT opportunities", parent=parent,
                          created_by_agent=ceo, input={"round": next_round, "brief": payload["brief"]})
        _resume(company)

    audit(session, action=f"approval.{approval.status}", company_id=company.id, actor_type="user",
          actor_id=user_id, actor_name="Owner", resource_type="approval", resource_id=approval.id,
          summary=f"{approval.status.capitalize()}: {approval.title}")
    return approval


def _resume(company: Company) -> None:
    if company.status == "paused" and company.pause_reason in ("budget_exhausted", "task_failed", "awaiting_owner"):
        company.status = "running"
        company.pause_reason = None
