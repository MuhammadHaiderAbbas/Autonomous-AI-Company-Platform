"""Task engine: the queue, task execution, limits, retries and escalation.

Tasks live in PostgreSQL. A worker claims the next runnable task with ``FOR UPDATE SKIP LOCKED`` (so
several workers can run safely) and at most one task per company runs at a time. Each task is executed
by the handler registered for its kind (see ``handlers.py``). A handler does its model calls outside any
database transaction and returns a *finalizer*; the finalizer's writes (results, follow-up tasks,
decisions) and the task's completion are committed together in one transaction.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.gateway import AIGateway
from app.ai.schema_utils import OutputValidationError, parse_output, strict_schema
from app.ai.types import BudgetExceeded, LLMRequest, ProviderError
from app.audit import audit
from app.build.github import GitHubError
from app.config import get_settings
from app.db import Scope, new_session
from app.memory import store as memory_store
from app.models import Agent, AgentMessage, Approval, Company, Task
from app.orchestration import tools
from app.research.sources import ResearchClient, ResearchError
from app.revenue.stripe import StripeError

log = logging.getLogger("acos.engine")

Finalizer = Callable[[AsyncSession], Awaitable[dict[str, Any]]]


class LimitExceeded(Exception):
    """A safety limit was hit (delegation depth, tasks per cycle, tokens per task). Not retried."""


class TaskFailure(Exception):
    """A non-retryable failure."""


class TaskCancelled(Exception):
    """The work this task belongs to was cancelled by the owner (e.g. a cancelled build). Not an error."""


class Defer(Exception):
    """Not done yet (e.g. waiting for CI): run this task again after ``seconds``. Does not count as an attempt."""

    def __init__(self, seconds: float, reason: str = ""):
        super().__init__(reason)
        self.seconds = seconds
        self.reason = reason


BUILD_KIND_PREFIXES = ("build.", "code.")


def now() -> datetime:
    return datetime.now(UTC)


def company_settings(company: Company) -> dict[str, Any]:
    merged = dict(get_settings().default_company_settings)
    merged.update(company.settings or {})
    return merged


# ---------------------------------------------------------------------------------------------------
# Helpers used by handlers and lifecycle code (always inside a company-scoped session)
# ---------------------------------------------------------------------------------------------------


async def active_agent(session: AsyncSession, company_id: uuid.UUID, role: str) -> Agent | None:
    """The company's agent for this role, unless the owner disabled it."""
    return (
        await session.execute(
            select(Agent)
            .where(Agent.company_id == company_id, Agent.role == role, Agent.status != "disabled")
            .order_by(Agent.created_at)
            .limit(1)
        )
    ).scalar_one_or_none()


async def find_agent(session: AsyncSession, company_id: uuid.UUID, role: str) -> Agent:
    agent = await active_agent(session, company_id, role)
    if agent is None:
        disabled = (await session.execute(
            select(Agent.name, Agent.title).where(Agent.company_id == company_id, Agent.role == role).limit(1)
        )).first()
        if disabled is not None:
            raise TaskFailure(f"{disabled.name} ({disabled.title}) is disabled, and this work needs it. "
                              "Enable it on the Organisation page, then try again.")
        raise TaskFailure(f"No active agent with role '{role}'")
    return agent


def send_message(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    message_type: str,
    payload: dict[str, Any],
    task_id: uuid.UUID | None = None,
    sender: uuid.UUID | None = None,
    recipient: uuid.UUID | None = None,
    priority: str = "normal",
    requires_response: bool = False,
) -> None:
    session.add(
        AgentMessage(
            company_id=company_id,
            task_id=task_id,
            sender_agent_id=sender,
            recipient_agent_id=recipient,
            message_type=message_type,
            payload=payload,
            priority=priority,
            requires_response=requires_response,
        )
    )


async def enqueue(
    session: AsyncSession,
    *,
    company: Company,
    kind: str,
    title: str,
    objective: str = "",
    input: dict[str, Any] | None = None,
    parent: Task | None = None,
    created_by_agent: Agent | None = None,
    created_by_user_id: uuid.UUID | None = None,
    cycle_id: uuid.UUID | None = None,
    priority: int = 50,
    acceptance_criteria: list[str] | None = None,
    run_after: datetime | None = None,
) -> Task:
    from app.orchestration.handlers import TASK_KINDS  # circular import guard

    spec = TASK_KINDS.get(kind)
    if spec is None:
        raise TaskFailure(f"Unknown task kind '{kind}'")
    settings = company_settings(company)
    depth = parent.depth + 1 if parent else 0
    if depth > settings["max_task_depth"]:
        raise LimitExceeded(f"Maximum task depth {settings['max_task_depth']} reached")
    cycle_id = cycle_id or (parent.cycle_id if parent else None)
    if cycle_id is not None:
        is_build = kind.startswith(BUILD_KIND_PREFIXES)
        limit_key = "max_tasks_per_build" if is_build else "max_tasks_per_cycle"
        count = (await session.execute(select(func.count()).where(Task.cycle_id == cycle_id))).scalar_one()
        if count >= settings[limit_key]:
            unit = "build" if is_build else "cycle"
            raise LimitExceeded(f"Maximum of {settings[limit_key]} tasks per {unit} reached")

    assignee = await find_agent(session, company.id, spec.role)
    task = Task(
        company_id=company.id,
        cycle_id=cycle_id,
        parent_task_id=parent.id if parent else None,
        assigned_agent_id=assignee.id,
        created_by_agent_id=created_by_agent.id if created_by_agent else None,
        created_by_user_id=created_by_user_id,
        kind=kind,
        title=title[:255],
        objective=objective or spec.objective,
        acceptance_criteria=acceptance_criteria or spec.acceptance_criteria,
        priority=priority,
        depth=depth,
        input=input or {},
        max_attempts=settings["max_task_attempts"],
    )
    if run_after is not None:
        task.run_after = run_after
    session.add(task)
    await session.flush()
    send_message(
        session,
        company_id=company.id,
        task_id=task.id,
        message_type="task_assignment",
        sender=created_by_agent.id if created_by_agent else None,
        recipient=assignee.id,
        payload={"title": task.title, "kind": kind, "objective": task.objective},
    )
    actor = ("agent", created_by_agent.id, created_by_agent.name) if created_by_agent else (
        ("user", created_by_user_id, "Owner") if created_by_user_id else ("system", None, "System")
    )
    audit(
        session,
        action="task.created",
        company_id=company.id,
        actor_type=actor[0],
        actor_id=actor[1],
        actor_name=actor[2],
        resource_type="task",
        resource_id=task.id,
        summary=f"{task.title} → {assignee.name} ({assignee.title})",
    )
    return task


async def create_approval(
    session: AsyncSession,
    *,
    company: Company,
    action_type: str,
    title: str,
    description: str,
    payload: dict[str, Any],
    requested_by: Agent | None,
    task_id: uuid.UUID | None,
) -> Approval:
    approval = Approval(
        company_id=company.id,
        requested_by_agent_id=requested_by.id if requested_by else None,
        task_id=task_id,
        action_type=action_type,
        title=title,
        description=description,
        action_payload=payload,
    )
    session.add(approval)
    await session.flush()
    audit(
        session,
        action="approval.requested",
        company_id=company.id,
        actor_type="agent" if requested_by else "system",
        actor_id=requested_by.id if requested_by else None,
        actor_name=requested_by.name if requested_by else "System",
        resource_type="approval",
        resource_id=approval.id,
        summary=title,
    )
    return approval


# ---------------------------------------------------------------------------------------------------
# Task execution context
# ---------------------------------------------------------------------------------------------------


@dataclass
class TaskContext:
    task: Task
    agent: Agent
    company: Company
    gateway: AIGateway
    research: ResearchClient
    tokens_used: int = 0
    notes: list[str] = field(default_factory=list)
    memories_used: list[str] = field(default_factory=list)
    _memory_block: str | None = None

    @property
    def settings(self) -> dict[str, Any]:
        return company_settings(self.company)

    def can(self, tool: str) -> bool:
        return tools.has_tool(self.agent, tool)

    async def memory(self, prompt: str) -> str:
        """The company memories relevant to this task, once per task, for agents with the memory.read tool."""
        if self._memory_block is None:
            self._memory_block = ""
            if self.can("memory.read"):
                query = f"{self.task.title}\n{self.task.objective}\n{prompt[:2000]}"
                found = await memory_store.search(self.company.id, query, limit=get_settings().memory_prompt_items,
                                                  exclude_task_id=self.task.id, mark_used=True)
                self.memories_used = [str(m["id"]) for m in found]
                self._memory_block = memory_store.format_for_prompt(found)
        return self._memory_block

    def session(self) -> AsyncSession:
        return new_session(Scope(company_id=self.company.id))

    def _route_override(self, tier: str) -> str | None:
        if self.agent.model_route:
            return self.agent.model_route
        routes = (self.company.settings or {}).get("ai_routes") or {}
        return routes.get(tier)

    async def ask[T: BaseModel](
        self,
        purpose: str,
        prompt: str,
        output_model: type[T],
        *,
        effort: str | None = None,
        max_tokens: int = 8000,
        hints: dict[str, Any] | None = None,
    ) -> T:
        if self.tokens_used >= self.agent.max_tokens_per_task:
            raise LimitExceeded(f"{self.agent.name} reached its token limit for this task")
        if self.task.error and self.task.attempts > 1:
            prompt += (
                "\n\nA previous attempt at this task was rejected with this error. Avoid repeating it:\n"
                + self.task.error[:1000]
            )
        memory = await self.memory(prompt)
        if memory:
            prompt = f"{memory}\n\n{prompt}"
        tier = self.agent.model_tier
        request = LLMRequest(
            system=f"{self.agent.system_prompt}\n\n{tools.describe(self.agent)}",
            prompt=prompt,
            output_schema=strict_schema(output_model),
            max_tokens=max_tokens,
            effort=effort,
            purpose=purpose,
            hints=hints or {},
        )
        result = await self.gateway.generate(
            request,
            company_id=self.company.id,
            tier=tier,
            route_override=self._route_override(tier),
            agent_id=self.agent.id,
            task_id=self.task.id,
        )
        self.tokens_used += result.input_tokens + result.output_tokens
        if result.provider == "mock":
            self.notes.append("simulated")
        return parse_output(output_model, result.text)


# ---------------------------------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------------------------------

_CLAIM_SQL = text(
    """
    WITH candidate AS (
        SELECT t.id
        FROM tasks t
        JOIN companies c ON c.id = t.company_id
        WHERE t.status = 'queued'
          AND t.run_after <= now()
          AND c.status = 'running'
          AND NOT EXISTS (
              SELECT 1 FROM tasks r WHERE r.company_id = t.company_id AND r.status = 'running'
          )
        ORDER BY t.priority DESC, t.created_at
        LIMIT 1
        FOR UPDATE OF t, c SKIP LOCKED
    )
    UPDATE tasks
    SET status = 'running', locked_by = :worker, locked_at = now(),
        started_at = coalesce(started_at, now()), attempts = attempts + 1
    FROM candidate
    WHERE tasks.id = candidate.id
    RETURNING tasks.id, tasks.company_id
    """
)


class Engine:
    def __init__(self, gateway: AIGateway, research: ResearchClient):
        self.gateway = gateway
        self.research = research

    async def claim(self, worker_id: str) -> tuple[uuid.UUID, uuid.UUID] | None:
        # The only cross-company query in the platform: it reads the queue, nothing else.
        async with new_session(Scope(system=True)) as session:
            row = (await session.execute(_CLAIM_SQL, {"worker": worker_id})).first()
            await session.commit()
        return (row[0], row[1]) if row else None

    async def recover_stale(self) -> int:
        """Re-queue tasks whose worker disappeared (e.g. a crash or redeploy)."""
        cutoff = now() - timedelta(seconds=get_settings().task_lock_timeout_seconds)
        async with new_session(Scope(system=True)) as session:
            rows = (
                await session.execute(
                    select(Task.id, Task.company_id).where(Task.status == "running", Task.locked_at < cutoff)
                )
            ).all()
        for task_id, company_id in rows:
            await self._handle_failure(task_id, company_id, "Worker stopped responding during the task", True)
        return len(rows)

    async def execute(self, task_id: uuid.UUID, company_id: uuid.UUID) -> str:
        from app.orchestration.handlers import TASK_KINDS

        async with new_session(Scope(company_id=company_id)) as session:
            task = await session.get(Task, task_id)
            company = await session.get(Company, company_id)
            agent = await session.get(Agent, task.assigned_agent_id) if task and task.assigned_agent_id else None
            if task is None or company is None or agent is None:
                return "missing"
            agent.status = "working"
            agent.last_active_at = now()
            if not (task.output or {}).get("checks"):  # a deferred task re-checking (e.g. CI) is not a new start
                audit(session, action="task.started", company_id=company_id, actor_type="agent", actor_id=agent.id,
                      actor_name=agent.name, resource_type="task", resource_id=task.id,
                      summary=f"{agent.name} started: {task.title}")
            await session.commit()

        ctx = TaskContext(task=task, agent=agent, company=company, gateway=self.gateway, research=self.research)
        try:
            spec = TASK_KINDS.get(task.kind)
            if spec is None:
                raise TaskFailure(f"Unknown task kind '{task.kind}'")
            missing = tools.missing_tools(agent, task.kind)
            if missing:
                names = ", ".join(f"'{tools.TOOLS[t].name}'" for t in missing)
                raise TaskFailure(f"{agent.name} ({agent.title}) is not allowed to use {names}, which this task "
                                  "needs. Give it back on the Organisation page, then approve this to retry.")
            finalize = await spec.handler(ctx)
            async with ctx.session() as session:
                output = await finalize(session)
                await self._complete(session, task_id, agent.id, output, ctx)
                await session.commit()
            return "succeeded"
        except Defer as exc:
            await self._defer(task_id, company_id, exc)
            return "deferred"
        except TaskCancelled as exc:
            await self._cancel(task_id, company_id, str(exc))
            return "cancelled"
        except BudgetExceeded as exc:
            await self._handle_budget(task_id, company_id, exc)
            return "blocked"
        except (GitHubError, StripeError) as exc:
            return await self._handle_failure(task_id, company_id, str(exc), retry=exc.retryable)
        except (LimitExceeded, TaskFailure) as exc:
            await self._handle_failure(task_id, company_id, str(exc), retry=False)
            return "failed"
        except (ProviderError, OutputValidationError, ResearchError) as exc:
            return await self._handle_failure(task_id, company_id, str(exc), retry=True)
        except Exception as exc:  # unexpected bug: record it, retry, then escalate
            log.exception("Task %s crashed", task_id)
            return await self._handle_failure(task_id, company_id, f"Unexpected error: {exc!r}", retry=True)
        finally:
            async with new_session(Scope(company_id=company_id)) as session:
                await session.execute(update(Agent).where(Agent.id == agent.id).values(status="idle"))
                await session.commit()

    async def _complete(
        self, session: AsyncSession, task_id: uuid.UUID, agent_id: uuid.UUID, output: dict, ctx: TaskContext
    ) -> None:
        task = await session.get(Task, task_id, with_for_update=True)
        agent = await session.get(Agent, agent_id)
        task.status = "succeeded"
        checks = (task.output or {}).get("checks")  # times a deferred task waited (e.g. polls of CI)
        task.output = {**output, "checks": checks} if checks else output
        if ctx.memories_used:
            task.output = {**task.output, "memories_used": ctx.memories_used}
        task.error = None
        task.completed_at = now()
        task.locked_by = None
        agent.tasks_completed += 1
        send_message(session, company_id=task.company_id, task_id=task.id, message_type="completion_report",
                     sender=agent.id, recipient=agent.manager_id,
                     payload={"title": task.title, "summary": output.get("summary", "")[:1000],
                              "tokens_used": ctx.tokens_used})
        audit(session, action="task.completed", company_id=task.company_id, actor_type="agent", actor_id=agent.id,
              actor_name=agent.name, resource_type="task", resource_id=task.id,
              summary=f"{agent.name} completed: {task.title}",
              metadata={"tokens_used": ctx.tokens_used, "simulated": "simulated" in ctx.notes,
                        "memories_used": len(ctx.memories_used)})

    async def _defer(self, task_id: uuid.UUID, company_id: uuid.UUID, exc: Defer) -> None:
        async with new_session(Scope(company_id=company_id)) as session:
            task = await session.get(Task, task_id, with_for_update=True)
            task.status = "queued"
            task.attempts = max(0, task.attempts - 1)
            task.locked_by = None
            task.run_after = now() + timedelta(seconds=exc.seconds)
            task.output = {**(task.output or {}), "waiting_for": exc.reason, "checks": (task.output or {}).get(
                "checks", 0) + 1}
            await session.commit()

    async def _cancel(self, task_id: uuid.UUID, company_id: uuid.UUID, reason: str) -> None:
        async with new_session(Scope(company_id=company_id)) as session:
            task = await session.get(Task, task_id, with_for_update=True)
            task.status, task.locked_by, task.completed_at, task.error = "cancelled", None, now(), reason[:4000]
            audit(session, action="task.cancelled", company_id=company_id, actor_type="system", actor_name="Engine",
                  resource_type="task", resource_id=task.id, summary=f"Cancelled '{task.title}': {reason[:200]}")
            await session.commit()

    async def _handle_budget(self, task_id: uuid.UUID, company_id: uuid.UUID, exc: BudgetExceeded) -> None:
        async with new_session(Scope(company_id=company_id)) as session:
            task = await session.get(Task, task_id, with_for_update=True)
            company = await session.get(Company, company_id, with_for_update=True)
            task.status = "blocked"
            task.attempts = max(0, task.attempts - 1)  # not the task's fault
            task.error = str(exc)
            task.locked_by = None
            company.status = "paused"
            company.pause_reason = "budget_exhausted"
            pending = (
                await session.execute(
                    select(func.count()).where(
                        Approval.company_id == company_id,
                        Approval.action_type == "budget_increase",
                        Approval.status == "pending",
                    )
                )
            ).scalar_one()
            if not pending:
                finance = None
                try:
                    finance = await find_agent(session, company_id, "finance_director")
                except TaskFailure:
                    pass
                limit = Decimal(company.ai_budget_limit)
                proposed = max(Decimal("1.00"), (limit * Decimal("0.5")).quantize(Decimal("0.01")),
                               (exc.needed - exc.available).quantize(Decimal("0.01")))
                await create_approval(
                    session,
                    company=company,
                    action_type="budget_increase",
                    title=f"Increase AI budget by {company.currency} {proposed}",
                    description=(
                        f"The company has spent {company.currency} {Decimal(company.ai_spend):.4f} of its "
                        f"{company.currency} {limit:.2f} AI budget. The next model call could cost up to "
                        f"{exc.needed:.4f}. Work is paused until the budget is increased."
                    ),
                    payload={"proposed_increase": str(proposed), "current_limit": str(limit),
                             "spent": str(company.ai_spend)},
                    requested_by=finance,
                    task_id=task_id,
                )
            audit(session, action="company.paused", company_id=company_id, actor_type="system",
                  actor_name="Budget guard", resource_type="company", resource_id=company_id,
                  summary="Paused: AI budget exhausted")
            await session.commit()

    async def _handle_failure(self, task_id: uuid.UUID, company_id: uuid.UUID, error: str, retry: bool) -> str:
        async with new_session(Scope(company_id=company_id)) as session:
            task = await session.get(Task, task_id, with_for_update=True)
            if task is None:
                return "missing"
            task.error = error[:4000]
            task.locked_by = None
            if retry and task.attempts < task.max_attempts:
                task.status = "queued"
                task.run_after = now() + timedelta(seconds=get_settings().task_retry_backoff_seconds * task.attempts)
                audit(session, action="task.retry", company_id=company_id, actor_type="system",
                      actor_name="Engine", resource_type="task", resource_id=task.id,
                      summary=f"Retrying '{task.title}' (attempt {task.attempts} failed): {error[:300]}")
                await session.commit()
                return "retrying"

            task.status = "failed"
            task.completed_at = now()
            company = await session.get(Company, company_id, with_for_update=True)
            agent = await session.get(Agent, task.assigned_agent_id) if task.assigned_agent_id else None
            if agent:
                agent.tasks_failed += 1
            ceo = None
            try:
                ceo = await find_agent(session, company_id, "ceo")
            except TaskFailure:
                pass
            send_message(session, company_id=company_id, task_id=task.id, message_type="error_report",
                         sender=agent.id if agent else None,
                         recipient=ceo.id if ceo and (not agent or agent.id != ceo.id) else None,
                         priority="high", payload={"title": task.title, "error": error[:1000]})
            company.status = "paused"
            company.pause_reason = "task_failed"
            await create_approval(
                session,
                company=company,
                action_type="escalation",
                title=f"Task failed: {task.title}",
                description=f"'{task.title}' failed after {task.attempts} attempt(s): {error[:1500]}\n\n"
                "Approve to retry the task and resume the company. Reject to keep the company paused.",
                payload={"kind": "task_failed", "task_id": str(task.id)},
                requested_by=ceo,
                task_id=task.id,
            )
            audit(session, action="task.failed", company_id=company_id, actor_type="system", actor_name="Engine",
                  resource_type="task", resource_id=task.id, summary=f"'{task.title}' failed: {error[:300]}")
            await session.commit()
            return "failed"
