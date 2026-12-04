from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.revenue import revenue_summary
from app.audit import audit
from app.deps import CompanyContext, company_context, get_current_user_id, user_session
from app.models import Agent, Approval, Company, Decision, ModelUsage, Product, Task
from app.orchestration import lifecycle
from app.schemas import (
    CompanyCreate,
    CompanyOut,
    CompanySummary,
    CompanyUpdate,
    DecisionOut,
    StartRequest,
    UsageOut,
)

router = APIRouter(prefix="/companies", tags=["companies"])


async def _counts(session: AsyncSession, model, *conditions) -> dict[uuid.UUID, int]:  # noqa: ANN001
    rows = (await session.execute(select(model.company_id, func.count()).where(*conditions)
                                  .group_by(model.company_id))).all()
    return dict(rows)


@router.get("", response_model=list[CompanySummary])
async def list_companies(session: AsyncSession = Depends(user_session)) -> list[CompanySummary]:
    # No company is in scope here, so row-level security limits every query to the user's own companies.
    companies = (await session.execute(select(Company).order_by(Company.created_at))).scalars().all()
    agents = await _counts(session, Agent)
    tasks = await _counts(session, Task, Task.status.in_(lifecycle.ACTIVE_STATUSES))
    approvals = await _counts(session, Approval, Approval.status == "pending")
    products = await _counts(session, Product)
    return [
        CompanySummary.model_validate(c).model_copy(update={
            "agent_count": agents.get(c.id, 0), "active_tasks": tasks.get(c.id, 0),
            "pending_approvals": approvals.get(c.id, 0), "product_count": products.get(c.id, 0)})
        for c in companies
    ]


@router.post("", response_model=CompanyOut, status_code=status.HTTP_201_CREATED)
async def create_company(
    body: CompanyCreate,
    session: AsyncSession = Depends(user_session),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> Company:
    company = await lifecycle.create_company(
        session, user_id=user_id, name=body.name, description=body.description, objective=body.objective,
        ai_budget_limit=body.ai_budget_limit, settings=body.settings.as_dict(),
    )
    await session.commit()
    return company


@router.get("/{company_id}", response_model=CompanyOut)
async def get_company(ctx: CompanyContext = Depends(company_context)) -> Company:
    return ctx.company


@router.patch("/{company_id}", response_model=CompanyOut)
async def update_company(body: CompanyUpdate, ctx: CompanyContext = Depends(company_context)) -> Company:
    company = ctx.company
    changes = body.model_dump(exclude_none=True, exclude={"settings"})
    for key, value in changes.items():
        setattr(company, key, value)
    if body.settings is not None:
        company.settings = {**(company.settings or {}), **body.settings.as_dict()}
        changes["settings"] = body.settings.as_dict()
    audit(ctx.session, action="company.updated", company_id=company.id, actor_type="user", actor_id=ctx.user_id,
          actor_name="Owner", resource_type="company", resource_id=company.id,
          summary=f"Updated {', '.join(changes) or 'nothing'}", metadata={"fields": list(changes)})
    await ctx.session.commit()
    return company


@router.post("/{company_id}/start", response_model=CompanyOut)
async def start(body: StartRequest | None = None, ctx: CompanyContext = Depends(company_context)) -> Company:
    await lifecycle.start_company(ctx.session, ctx.company, ctx.user_id, body.objective if body else None)
    await ctx.session.commit()
    return ctx.company


@router.post("/{company_id}/pause", response_model=CompanyOut)
async def pause(ctx: CompanyContext = Depends(company_context)) -> Company:
    await lifecycle.pause_company(ctx.session, ctx.company, ctx.user_id)
    await ctx.session.commit()
    return ctx.company


@router.post("/{company_id}/resume", response_model=CompanyOut)
async def resume(ctx: CompanyContext = Depends(company_context)) -> Company:
    await lifecycle.resume_company(ctx.session, ctx.company, ctx.user_id)
    await ctx.session.commit()
    return ctx.company


@router.get("/{company_id}/overview")
async def overview(ctx: CompanyContext = Depends(company_context)) -> dict:
    s, cid = ctx.session, ctx.company.id
    task_counts = dict((await s.execute(select(Task.status, func.count()).where(Task.company_id == cid)
                                        .group_by(Task.status))).all())
    usage = (await s.execute(select(func.count(), func.coalesce(func.sum(ModelUsage.input_tokens), 0),
                                    func.coalesce(func.sum(ModelUsage.output_tokens), 0))
                             .where(ModelUsage.company_id == cid))).one()
    decisions = (await s.execute(select(Decision).where(Decision.company_id == cid)
                                 .order_by(Decision.created_at.desc()).limit(5))).scalars().all()
    agents = (await s.execute(select(Agent.status, func.count()).where(Agent.company_id == cid)
                              .group_by(Agent.status))).all()
    pending = (await s.execute(select(func.count()).where(Approval.company_id == cid,
                                                         Approval.status == "pending"))).scalar_one()
    product = (await s.execute(select(Product).where(Product.company_id == cid)
                               .order_by(Product.created_at.desc()).limit(1))).scalar_one_or_none()
    company = ctx.company
    return {
        "company": CompanyOut.model_validate(company).model_dump(mode="json"),
        "tasks": task_counts,
        "agents": dict(agents),
        "pending_approvals": pending,
        "ai": {"calls": usage[0], "input_tokens": int(usage[1]), "output_tokens": int(usage[2]),
               "spend": str(company.ai_spend), "budget": str(company.ai_budget_limit),
               "remaining": str(Decimal(company.ai_budget_limit) - Decimal(company.ai_spend))},
        "recent_decisions": [DecisionOut.model_validate(d).model_dump(mode="json") for d in decisions],
        "latest_product": ({"id": str(product.id), "name": product.name, "tagline": product.tagline,
                            "status": product.status} if product else None),
    }


@router.get("/{company_id}/finance")
async def finance(ctx: CompanyContext = Depends(company_context)) -> dict:
    s, cid, company = ctx.session, ctx.company.id, ctx.company
    by_agent = (await s.execute(
        select(Agent.name, ModelUsage.provider, ModelUsage.model, func.count(),
               func.sum(ModelUsage.input_tokens), func.sum(ModelUsage.output_tokens), func.sum(ModelUsage.cost))
        .join(Agent, Agent.id == ModelUsage.agent_id, isouter=True)
        .where(ModelUsage.company_id == cid)
        .group_by(Agent.name, ModelUsage.provider, ModelUsage.model)
        .order_by(func.sum(ModelUsage.cost).desc())
    )).all()
    recent = (await s.execute(select(ModelUsage).where(ModelUsage.company_id == cid)
                              .order_by(ModelUsage.created_at.desc()).limit(50))).scalars().all()
    return {
        "currency": company.currency,
        "budget": str(company.ai_budget_limit),
        "actual_spend": str(company.ai_spend),
        "remaining": str(Decimal(company.ai_budget_limit) - Decimal(company.ai_spend)),
        "note": "Actual spend is the platform's own record of AI usage, priced from configured model prices. "
                "Revenue is only what Stripe reports for this company's Payment Links (see the Revenue page).",
        "revenue": {k: v for k, v in (await revenue_summary(s, company)).items() if k in ("live", "test")},
        "by_agent_model": [
            {"agent": a, "provider": p, "model": m, "calls": c, "input_tokens": int(i or 0),
             "output_tokens": int(o or 0), "cost": str(cost or 0)}
            for a, p, m, c, i, o, cost in by_agent
        ],
        "recent_calls": [UsageOut.model_validate(u).model_dump(mode="json") for u in recent],
    }
