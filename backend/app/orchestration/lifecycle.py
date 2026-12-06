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
from app.memory.store import remember
from app.models import Agent, Approval, Build, Company, Product, PullRequest, Task
from app.orchestration.bootstrap import create_founding_team
from app.orchestration.engine import LimitExceeded, TaskFailure, active_agent, enqueue, find_agent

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


async def _pending_approvals(session: AsyncSession, company: Company) -> int:
    return (await session.execute(
        select(func.count()).where(Approval.company_id == company.id, Approval.status == "pending")
    )).scalar_one()


async def _active_tasks(session: AsyncSession, company: Company) -> int:
    return (await session.execute(
        select(func.count()).where(Task.company_id == company.id, Task.status.in_(ACTIVE_STATUSES))
    )).scalar_one()


async def active_build(session: AsyncSession, company: Company) -> Build | None:
    return (await session.execute(
        select(Build).where(Build.company_id == company.id, Build.status.in_(("planning", "in_progress")))
        .limit(1)
    )).scalar_one_or_none()


async def start_company(session: AsyncSession, company: Company, user_id: uuid.UUID, objective: str | None) -> Company:
    if company.status == "running":
        raise HTTPException(status.HTTP_409_CONFLICT, "Company is already running")
    if company.pause_reason in ("budget_exhausted", "task_failed", "awaiting_owner") and \
            await _pending_approvals(session, company):
        raise HTTPException(status.HTTP_409_CONFLICT, "Resolve the pending approval to continue")
    active = await _active_tasks(session, company)
    if not active and await active_build(session, company):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "A build is in progress but has no work queued. Cancel it from the Products page.")
    if not active:  # a new research cycle: refuse now rather than after the CEO's first (paid) call
        try:
            await find_agent(session, company.id, "research_director")
        except TaskFailure as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    if objective:
        company.objective = objective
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
    if company.pause_reason in ("budget_exhausted", "task_failed", "awaiting_owner") and \
            await _pending_approvals(session, company):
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
            current = int(settings.get("max_research_rounds", defaults["max_research_rounds"]))
            next_round = int(payload.get("round", 1)) + 1
            settings["max_research_rounds"] = max(current, next_round + 1)  # room for two more rounds
            company.settings = settings
            parent = await session.get(Task, approval.task_id) if approval.task_id else None
            if await active_agent(session, company.id, "research_director") is None:
                # Approving means "carry on researching", which needs the research director: switch it back on.
                scout = (await session.execute(
                    select(Agent).where(Agent.company_id == company.id, Agent.role == "research_director",
                                        Agent.status == "disabled").order_by(Agent.created_at).limit(1)
                )).scalar_one_or_none()
                if scout is not None:
                    scout.status = "idle"
                    audit(session, action="agent.updated", company_id=company.id, actor_type="user",
                          actor_id=user_id, actor_name="Owner", resource_type="agent", resource_id=scout.id,
                          summary=f"Switched {scout.name} back on by approving more research",
                          metadata={"status": "idle"})
            try:
                ceo = await find_agent(session, company.id, "ceo")
                await enqueue(session, company=company, kind="research.discover",
                              title=f"Research round {next_round}: discover IT opportunities", parent=parent,
                              created_by_agent=ceo, input={"round": next_round, "brief": payload["brief"]})
            except TaskFailure as exc:  # e.g. the research director is still disabled: stays pending
                raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
        elif payload.get("kind") == "build_stuck":
            pr = await _build_pr(session, payload)
            pr.fix_attempts = 0
            reason = "ci" if pr.status == "ci_failed" else "review"
            await _enqueue_build_task(session, company, user_id, payload, "code.fix",
                                      f"Fix PR #{pr.number} (owner granted more attempts)",
                                      reason=reason, feedback=note or "")
        _resume(company)
    elif approval.action_type == "publish_site":
        from app.orchestration.launch import resolve_publish

        await resolve_publish(session, approval, company, user_id, approve, note)
        _resume(company)
    elif approval.action_type == "ship_app":
        from app.orchestration.ship import resolve_ship

        await resolve_ship(session, approval, company, user_id, approve, note)
        _resume(company)
    elif approval.action_type == "start_selling":
        from app.orchestration.revenue import resolve_offer

        if await resolve_offer(session, approval, company, user_id, approve, note, amount):
            _resume(company)
    elif approval.action_type == "merge_pull_request":
        pr = await _build_pr(session, payload)
        if approve:
            await _enqueue_build_task(session, company, user_id, payload, "code.merge", f"Merge PR #{pr.number}")
        else:
            pr.status = "changes_requested"
            await _enqueue_build_task(session, company, user_id, payload, "code.fix",
                                      f"Address owner feedback on PR #{pr.number}", reason="owner",
                                      feedback=note or "")
        _resume(company)

    await _remember_resolution(session, approval, company, user_id, approve, note)
    audit(session, action=f"approval.{approval.status}", company_id=company.id, actor_type="user",
          actor_id=user_id, actor_name="Owner", resource_type="approval", resource_id=approval.id,
          summary=f"{approval.status.capitalize()}: {approval.title}")
    return approval


async def _remember_resolution(session: AsyncSession, approval: Approval, company: Company, user_id: uuid.UUID,
                               approve: bool, note: str | None) -> None:
    """The owner's decisions are the clearest signal a company gets, so its memory keeps them: a note as the
    owner's feedback, and a rejection without one as a fact."""
    verdict = "approved" if approve else "rejected"
    note = (note or "").strip()
    if note:
        await remember(session, company_id=company.id, kind="feedback", source="owner",
                       title=f"Owner {verdict}: {approval.title}", content=note, ref_type="approval",
                       ref_id=approval.id, dedupe_key=f"approval:{approval.id}", importance=4, created_by=user_id)
    elif not approve:
        await remember(session, company_id=company.id, kind="outcome", source="platform",
                       title=f"Owner rejected: {approval.title}",
                       content=(approval.description or "").strip() or "Rejected without a note.",
                       ref_type="approval", ref_id=approval.id, dedupe_key=f"approval:{approval.id}", importance=3)


async def _build_pr(session: AsyncSession, payload: dict) -> PullRequest:
    build = await session.get(Build, uuid.UUID(payload["build_id"]))
    pr = await session.get(PullRequest, uuid.UUID(payload["pr_id"]), with_for_update=True)
    if build is None or pr is None or build.status not in ("planning", "in_progress"):
        raise HTTPException(status.HTTP_409_CONFLICT, "This build is no longer active")
    return pr


async def _enqueue_build_task(session: AsyncSession, company: Company, user_id: uuid.UUID, payload: dict, kind: str,
                              title: str, **extra: str) -> None:
    build = await session.get(Build, uuid.UUID(payload["build_id"]))
    try:
        await enqueue(session, company=company, kind=kind, title=title, created_by_user_id=user_id,
                      cycle_id=build.cycle_id, input={"build_id": payload["build_id"], "pr_id": payload["pr_id"],
                                                      **extra})
    except LimitExceeded as exc:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"{exc}. Raise 'Tasks per build' in the company settings, then try again.") from exc


async def start_build(session: AsyncSession, company: Company, user_id: uuid.UUID, *, product: Product,
                      repo_name: str | None, repo_owner: str | None, private: bool) -> Build:
    from app.orchestration.build import ensure_engineer

    if product.status != "ready_for_build":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a product that is ready for build can be built")
    if company.status == "running" or await _active_tasks(session, company):
        raise HTTPException(status.HTTP_409_CONFLICT, "Wait for the company's current work to finish (or pause "
                                                      "it and let running tasks end) before starting a build")
    if await _pending_approvals(session, company):
        raise HTTPException(status.HTTP_409_CONFLICT, "Resolve the pending approvals first")
    if await active_build(session, company):
        raise HTTPException(status.HTTP_409_CONFLICT, "This company already has a build in progress")
    build = Build(company_id=company.id, product_id=product.id, cycle_id=uuid.uuid4(), status="planning",
                  requested_repo_name=repo_name or None, repo_owner=repo_owner or None, private=private, summary="",
                  plan=[])
    session.add(build)
    await session.flush()
    await ensure_engineer(session, company)
    product.status = "building"
    company.status, company.pause_reason, company.stage = "running", None, "building"
    company.current_cycle_id = build.cycle_id
    await enqueue(session, company=company, kind="build.plan", title=f"Plan the {product.name} build",
                  created_by_user_id=user_id, cycle_id=build.cycle_id, priority=60, input={"build_id": str(build.id)})
    audit(session, action="build.started", company_id=company.id, actor_type="user", actor_id=user_id,
          actor_name="Owner", resource_type="build", resource_id=build.id,
          summary=f"Started building {product.name} ({'private' if private else 'public'} repository)")
    return build


async def cancel_build(session: AsyncSession, company: Company, user_id: uuid.UUID, build: Build) -> Build:
    if build.status not in ("planning", "in_progress"):
        raise HTTPException(status.HTTP_409_CONFLICT, "This build is not active")
    build.status = "cancelled"
    build.completed_at = datetime.now(UTC)
    await session.execute(
        update(Task).where(Task.company_id == company.id, Task.cycle_id == build.cycle_id,
                           Task.status.in_(("queued", "blocked")))
        .values(status="cancelled", completed_at=func.now(), error="Build cancelled by the owner")
    )
    pending = (await session.execute(
        select(Approval).where(Approval.company_id == company.id, Approval.status == "pending")
    )).scalars().all()
    for approval in pending:
        if (approval.action_payload or {}).get("build_id") == str(build.id) or (
                approval.task_id and (await session.get(Task, approval.task_id)).cycle_id == build.cycle_id):
            approval.status, approval.resolved_by, approval.resolved_at = "rejected", user_id, datetime.now(UTC)
            approval.resolution_note = "Build cancelled"
    company.status, company.pause_reason, company.current_cycle_id = "idle", None, None
    if build.kind == "web_app":
        from app.orchestration.ship import app_build_cancelled

        await app_build_cancelled(session, company, build)
    else:
        product = await session.get(Product, build.product_id)
        if product is not None and product.status == "building":
            product.status = "ready_for_build"
        company.stage = "build_ready"
    audit(session, action="build.cancelled", company_id=company.id, actor_type="user", actor_id=user_id,
          actor_name="Owner", resource_type="build", resource_id=build.id,
          summary=f"Cancelled the {'app ' if build.kind == 'web_app' else ''}build"
                  f"{f' of {build.repo_full_name}' if build.repo_full_name else ''}. "
                  "The repository and any open pull requests are left on GitHub.")
    return build


def _resume(company: Company) -> None:
    if company.status == "paused" and company.pause_reason in ("budget_exhausted", "task_failed", "awaiting_owner"):
        company.status = "running"
        company.pause_reason = None
