"""Company workspace endpoints: organisation, work, intelligence, products and audit."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select

from app.audit import audit
from app.deps import CompanyContext, company_context
from app.models import (
    Agent,
    AgentMessage,
    Approval,
    AuditLog,
    Decision,
    Department,
    Opportunity,
    Product,
    ResearchSource,
    Task,
)
from app.orchestration import tools as agent_tools
from app.orchestration.bootstrap import system_prompt
from app.orchestration.engine import TaskFailure, enqueue
from app.schemas import (
    AgentCreate,
    AgentOut,
    AgentUpdate,
    ApprovalOut,
    AuditOut,
    DecisionOut,
    DepartmentOut,
    MessageOut,
    OpportunityOut,
    OwnerTaskCreate,
    ProductOut,
    SourceOut,
    TaskOut,
    ToolOut,
)

router = APIRouter(prefix="/companies/{company_id}", tags=["workspace"])


# Organisation ------------------------------------------------------------------------------------------


@router.get("/departments", response_model=list[DepartmentOut])
async def departments(ctx: CompanyContext = Depends(company_context)):
    return (await ctx.session.execute(select(Department).order_by(Department.created_at))).scalars().all()


@router.get("/agents", response_model=list[AgentOut])
async def agents(ctx: CompanyContext = Depends(company_context)):
    return (await ctx.session.execute(select(Agent).order_by(Agent.created_at))).scalars().all()


@router.post("/agents", response_model=AgentOut, status_code=status.HTTP_201_CREATED)
async def create_agent(body: AgentCreate, ctx: CompanyContext = Depends(company_context)):
    s = ctx.session
    dept = (await s.execute(select(Department).where(Department.key == body.department_key))).scalar_one_or_none()
    if dept is None:
        dept = Department(company_id=ctx.company.id, key=body.department_key,
                          name=body.department_name or body.department_key.replace("_", " ").title())
        s.add(dept)
        await s.flush()
    manager_id = body.manager_id
    if manager_id is not None and await s.get(Agent, manager_id) is None:
        raise HTTPException(422, "Manager not found in this company")
    if manager_id is None:
        ceo = (await s.execute(select(Agent).where(Agent.role == "ceo"))).scalar_one_or_none()
        manager_id = ceo.id if ceo else None
    agent = Agent(company_id=ctx.company.id, department_id=dept.id, manager_id=manager_id, name=body.name,
                  role=body.role, title=body.title, level=body.level, model_tier=body.model_tier,
                  system_prompt=system_prompt(ctx.company.name, body.instructions),
                  responsibilities=body.responsibilities)
    s.add(agent)
    await s.flush()
    audit(s, action="agent.created", company_id=ctx.company.id, actor_type="user", actor_id=ctx.user_id,
          actor_name="Owner", resource_type="agent", resource_id=agent.id,
          summary=f"Registered {agent.name} ({agent.title})")
    await s.commit()
    return agent


@router.patch("/agents/{agent_id}", response_model=AgentOut)
async def update_agent(agent_id: uuid.UUID, body: AgentUpdate, ctx: CompanyContext = Depends(company_context)):
    agent = await ctx.session.get(Agent, agent_id)
    if agent is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Agent not found")
    if body.model_route:
        from app.ai.gateway import parse_route

        try:
            parse_route(body.model_route)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    changes = body.model_dump(exclude_unset=True)
    if "tools" in changes:
        before = agent_tools.agent_tools(agent)
        try:
            agent.tools = agent_tools.normalise(changes.pop("tools")) if body.tools is not None else None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        after = agent_tools.agent_tools(agent)
        added, removed = [t for t in after if t not in before], [t for t in before if t not in after]
        what = "back to the role's defaults" if agent.tools is None else "changed"
        audit(ctx.session, action="agent.tools_changed", company_id=ctx.company.id, actor_type="user",
              actor_id=ctx.user_id, actor_name="Owner", resource_type="agent", resource_id=agent.id,
              summary=f"{agent.name}'s tools {what}"
                      + (f"; allowed: {', '.join(added)}" if added else "")
                      + (f"; taken away: {', '.join(removed)}" if removed else ""),
              metadata={"tools": after, "added": added, "removed": removed, "customised": agent.tools is not None})
    for key, value in changes.items():
        setattr(agent, key, value)
    if changes:
        audit(ctx.session, action="agent.updated", company_id=ctx.company.id, actor_type="user",
              actor_id=ctx.user_id, actor_name="Owner", resource_type="agent", resource_id=agent.id,
              summary=f"Updated {agent.name}: {', '.join(changes)}", metadata={k: str(v) for k, v in changes.items()})
    await ctx.session.commit()
    return agent


@router.get("/tools", response_model=list[ToolOut])
async def tools(ctx: CompanyContext = Depends(company_context)):
    """Every tool an agent can be allowed, which tasks need it, and which roles have it by default."""
    return agent_tools.registry()


@router.get("/messages", response_model=list[MessageOut])
async def messages(agent_id: uuid.UUID | None = None, limit: int = Query(100, le=500),
                   ctx: CompanyContext = Depends(company_context)):
    q = select(AgentMessage).order_by(AgentMessage.created_at.desc()).limit(limit)
    if agent_id:
        q = q.where((AgentMessage.sender_agent_id == agent_id) | (AgentMessage.recipient_agent_id == agent_id))
    return (await ctx.session.execute(q)).scalars().all()


# Work --------------------------------------------------------------------------------------------------


@router.get("/tasks", response_model=list[TaskOut])
async def tasks(status_filter: str | None = Query(None, alias="status"), limit: int = Query(200, le=500),
                ctx: CompanyContext = Depends(company_context)):
    q = select(Task).order_by(Task.created_at.desc()).limit(limit)
    if status_filter:
        q = q.where(Task.status == status_filter)
    return (await ctx.session.execute(q)).scalars().all()


@router.get("/tasks/{task_id}", response_model=TaskOut)
async def task_detail(task_id: uuid.UUID, ctx: CompanyContext = Depends(company_context)):
    task = await ctx.session.get(Task, task_id)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    return task


@router.post("/tasks", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
async def create_task(body: OwnerTaskCreate, ctx: CompanyContext = Depends(company_context)):
    company = ctx.company
    if body.kind == "research.discover":
        if not body.focus_categories:
            raise HTTPException(422, "focus_categories is required")
        task_input = {"round": 1, "brief": {"focus_categories": body.focus_categories,
                                            "key_questions": body.key_questions, "exclusions": []}}
        title = "Owner request: research " + ", ".join(body.focus_categories)[:200]
    else:
        task_input, title = {}, "Owner request: finance review"
    try:
        task = await enqueue(ctx.session, company=company, kind=body.kind, title=title, input=task_input,
                             created_by_user_id=ctx.user_id, cycle_id=company.current_cycle_id, priority=55)
    except TaskFailure as exc:
        raise HTTPException(422, str(exc)) from exc
    await ctx.session.commit()
    return task


@router.post("/tasks/{task_id}/cancel", response_model=TaskOut)
async def cancel_task(task_id: uuid.UUID, ctx: CompanyContext = Depends(company_context)):
    task = await ctx.session.get(Task, task_id, with_for_update=True)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    if task.status not in ("queued", "blocked"):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Cannot cancel a {task.status} task")
    task.status = "cancelled"
    audit(ctx.session, action="task.cancelled", company_id=ctx.company.id, actor_type="user", actor_id=ctx.user_id,
          actor_name="Owner", resource_type="task", resource_id=task.id, summary=f"Cancelled: {task.title}")
    await ctx.session.commit()
    return task


# Intelligence and products -----------------------------------------------------------------------------


@router.get("/opportunities", response_model=list[OpportunityOut])
async def opportunities(ctx: CompanyContext = Depends(company_context)):
    q = select(Opportunity).order_by(Opportunity.research_round.desc(), Opportunity.score.desc())
    return (await ctx.session.execute(q)).scalars().all()


@router.get("/sources", response_model=list[SourceOut])
async def sources(limit: int = Query(200, le=1000), ctx: CompanyContext = Depends(company_context)):
    q = select(ResearchSource).order_by(ResearchSource.fetched_at.desc()).limit(limit)
    return (await ctx.session.execute(q)).scalars().all()


@router.get("/decisions", response_model=list[DecisionOut])
async def decisions(ctx: CompanyContext = Depends(company_context)):
    return (await ctx.session.execute(select(Decision).order_by(Decision.created_at.desc()))).scalars().all()


@router.get("/products", response_model=list[ProductOut])
async def products(ctx: CompanyContext = Depends(company_context)):
    return (await ctx.session.execute(select(Product).order_by(Product.created_at.desc()))).scalars().all()


@router.get("/approvals", response_model=list[ApprovalOut])
async def company_approvals(ctx: CompanyContext = Depends(company_context)):
    return (await ctx.session.execute(select(Approval).order_by(Approval.created_at.desc()))).scalars().all()


@router.get("/audit", response_model=list[AuditOut])
async def audit_log(
    after_id: int = 0, limit: int = Query(200, le=1000), ctx: CompanyContext = Depends(company_context)
):
    q = select(AuditLog).where(AuditLog.company_id == ctx.company.id, AuditLog.id > after_id)
    q = q.order_by(AuditLog.id.desc()).limit(limit)
    return (await ctx.session.execute(q)).scalars().all()
