from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app import __version__
from app.ai.gateway import TIERS, get_gateway
from app.config import get_settings
from app.db import Scope, new_session
from app.deps import user_session
from app.models import Agent, Approval, Company, Decision, ModelUsage, Task, WorkerHeartbeat
from app.research.sources import ResearchClient
from app.revenue.ledger import ledger, to_major
from app.schemas import DecisionOut

router = APIRouter(tags=["system"])


@router.get("/health")
async def health(db: bool = False) -> dict:
    """Unauthenticated liveness check (no tenant data). It does not touch the database unless ``?db=true``, so
    frequent platform health checks and keep-awake pings let a serverless database scale to zero."""
    if db:
        async with new_session(Scope()) as session:
            await session.execute(text("SELECT 1"))
    return {"status": "ok", "version": __version__, "commit": get_settings().git_commit,
            **({"database": "ok"} if db else {})}


@router.get("/system/status")
async def system_status(session: AsyncSession = Depends(user_session)) -> dict:
    gateway = get_gateway()
    settings = get_settings()
    cutoff = datetime.now(UTC) - timedelta(seconds=max(60.0, settings.worker_idle_poll_seconds * 2 + 30))
    async with new_session(Scope(system=True)) as system:
        query = select(WorkerHeartbeat).where(WorkerHeartbeat.last_seen > cutoff)
        workers = (await system.execute(query)).scalars().all()
    return {
        "database": "ok",
        "simulation_mode": gateway.simulation_mode(),
        "routes": {tier: [f"{p}:{m}" for p, m in gateway.route_for(tier)] for tier in TIERS},
        "providers": await gateway.provider_status(),
        "research_providers": ResearchClient(settings).enabled_providers(),
        "workers": [{"worker_id": w.worker_id, "last_seen": w.last_seen.isoformat(),
                     "current_task_id": str(w.current_task_id) if w.current_task_id else None,
                     "processed": w.processed_count} for w in workers],
        "environment": settings.environment,
    }


@router.get("/system/overview")
async def overview(session: AsyncSession = Depends(user_session)) -> dict:
    """Global dashboard across all of the owner's companies."""
    companies = (await session.execute(select(Company.status, func.count()).group_by(Company.status))).all()
    tasks = dict((await session.execute(select(Task.status, func.count()).group_by(Task.status))).all())
    working = (await session.execute(select(func.count()).where(Agent.status == "working"))).scalar_one()
    agents = (await session.execute(select(func.count()).select_from(Agent))).scalar_one()
    spend = (await session.execute(select(func.coalesce(func.sum(ModelUsage.cost), 0)))).scalar_one()
    pending = (await session.execute(select(func.count()).where(Approval.status == "pending"))).scalar_one()
    decisions = (await session.execute(select(Decision).order_by(Decision.created_at.desc()).limit(8))).scalars().all()
    books = await ledger(session, recent=0)  # row-level security: only this owner's companies
    return {
        "companies": dict(companies),
        "agents": {"total": agents, "working": working},
        "tasks": tasks,
        "ai_spend": str(spend),
        "pending_approvals": pending,
        "revenue": str(to_major(books.net("gbp", livemode=True), "gbp")),
        "revenue_currency": "GBP",
        "revenue_test": str(to_major(books.net("gbp", livemode=False), "gbp")),
        "revenue_note": "Net revenue read from Stripe (refunds and disputes deducted, Stripe fees not). Test-mode "
                        "payments are not counted.",
        "recent_decisions": [DecisionOut.model_validate(d).model_dump(mode="json") for d in decisions],
    }
