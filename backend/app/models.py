"""SQLAlchemy models. The schema itself (constraints, RLS policies, triggers) lives in migrations/."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())


def _created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _uuid_pk()
    email: Mapped[str] = mapped_column(String(255), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(30), server_default="owner")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    # The Supabase Auth account that signs in to the dashboard as this user in serverless mode.
    auth_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), unique=True)
    created_at: Mapped[datetime] = _created()


class Company(Base):
    __tablename__ = "companies"
    id: Mapped[uuid.UUID] = _uuid_pk()
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(255))
    slug: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, server_default="")
    objective: Mapped[str] = mapped_column(Text, server_default="")
    industry: Mapped[str] = mapped_column(String(100), server_default="information_technology")
    status: Mapped[str] = mapped_column(String(30), server_default="idle")
    pause_reason: Mapped[str | None] = mapped_column(String(50))
    stage: Mapped[str] = mapped_column(String(40), server_default="founding")
    autonomy_level: Mapped[str] = mapped_column(String(30), server_default="bounded")
    ai_budget_limit: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    ai_spend: Mapped[Decimal] = mapped_column(Numeric(12, 6), server_default="0")
    currency: Mapped[str] = mapped_column(String(3), server_default="GBP")
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    current_cycle_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=_utcnow
    )


class Department(Base):
    __tablename__ = "departments"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    key: Mapped[str] = mapped_column(String(50))
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, server_default="")
    created_at: Mapped[datetime] = _created()


class Agent(Base):
    __tablename__ = "agents"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    department_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    manager_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    name: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(120))
    level: Mapped[str] = mapped_column(String(20), server_default="specialist")
    model_tier: Mapped[str] = mapped_column(String(20), server_default="economy")
    model_route: Mapped[str | None] = mapped_column(String(300))
    system_prompt: Mapped[str] = mapped_column(Text, server_default="")
    responsibilities: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    status: Mapped[str] = mapped_column(String(30), server_default="idle")
    max_tokens_per_task: Mapped[int] = mapped_column(Integer, server_default="200000")
    # The tools the owner allows this agent; None: its role's defaults (app/orchestration/tools.py).
    tools: Mapped[list[str] | None] = mapped_column(JSONB)
    tasks_completed: Mapped[int] = mapped_column(Integer, server_default="0")
    tasks_failed: Mapped[int] = mapped_column(Integer, server_default="0")
    created_at: Mapped[datetime] = _created()
    last_active_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    cycle_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    parent_task_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    assigned_agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_by_agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    kind: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(255))
    objective: Mapped[str] = mapped_column(Text, server_default="")
    acceptance_criteria: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    priority: Mapped[int] = mapped_column(Integer, server_default="50")
    status: Mapped[str] = mapped_column(String(30), server_default="queued")
    depth: Mapped[int] = mapped_column(Integer, server_default="0")
    input: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    output: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, server_default="3")
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    locked_by: Mapped[str | None] = mapped_column(String(100))
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()


class AgentMessage(Base):
    __tablename__ = "agent_messages"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    task_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    sender_agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    recipient_agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    message_type: Mapped[str] = mapped_column(String(40))
    priority: Mapped[str] = mapped_column(String(20), server_default="normal")
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    requires_response: Mapped[bool] = mapped_column(Boolean, server_default="false")
    created_at: Mapped[datetime] = _created()


class ResearchSource(Base):
    __tablename__ = "research_sources"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    task_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    provider: Mapped[str] = mapped_column(String(40))
    query: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    snippet: Mapped[str] = mapped_column(Text, server_default="")
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Opportunity(Base):
    __tablename__ = "opportunities"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    task_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    research_round: Mapped[int] = mapped_column(Integer, server_default="1")
    title: Mapped[str] = mapped_column(String(255))
    category: Mapped[str] = mapped_column(String(100), server_default="")
    problem: Mapped[str] = mapped_column(Text, server_default="")
    target_customer: Mapped[str] = mapped_column(Text, server_default="")
    proposed_solution: Mapped[str] = mapped_column(Text, server_default="")
    mvp_description: Mapped[str] = mapped_column(Text, server_default="")
    mvp_feasible: Mapped[bool] = mapped_column(Boolean, server_default="false")
    ratings: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    score: Mapped[Decimal] = mapped_column(Numeric(5, 2), server_default="0")
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default="[]")
    verified_source_count: Mapped[int] = mapped_column(Integer, server_default="0")
    distinct_providers: Mapped[int] = mapped_column(Integer, server_default="0")
    critical_risks: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    assumptions: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    uncertainty: Mapped[str] = mapped_column(Text, server_default="")
    qualifies: Mapped[bool] = mapped_column(Boolean, server_default="false")
    disqualification_reasons: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    status: Mapped[str] = mapped_column(String(30), server_default="candidate")
    created_at: Mapped[datetime] = _created()


class Decision(Base):
    __tablename__ = "decisions"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    task_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    decision_type: Mapped[str] = mapped_column(String(50))
    title: Mapped[str] = mapped_column(String(255))
    rationale: Mapped[str] = mapped_column(Text, server_default="")
    decision: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    evidence: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]")
    risk_level: Mapped[str] = mapped_column(String(20), server_default="low")
    created_at: Mapped[datetime] = _created()


class Product(Base):
    __tablename__ = "products"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    opportunity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    name: Mapped[str] = mapped_column(String(255))
    tagline: Mapped[str] = mapped_column(Text, server_default="")
    status: Mapped[str] = mapped_column(String(40), server_default="specification")
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    architecture: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=_utcnow
    )


class Approval(Base):
    __tablename__ = "approvals"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    requested_by_agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    task_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    action_type: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, server_default="")
    action_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    status: Mapped[str] = mapped_column(String(20), server_default="pending")
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    resolution_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ModelUsage(Base):
    __tablename__ = "model_usage"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    task_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    purpose: Mapped[str] = mapped_column(String(80), server_default="")
    provider: Mapped[str] = mapped_column(String(50))
    model: Mapped[str] = mapped_column(String(150))
    input_tokens: Mapped[int] = mapped_column(BigInteger, server_default="0")
    output_tokens: Mapped[int] = mapped_column(BigInteger, server_default="0")
    cost: Mapped[Decimal] = mapped_column(Numeric(12, 6), server_default="0")
    latency_ms: Mapped[int] = mapped_column(Integer, server_default="0")
    success: Mapped[bool] = mapped_column(Boolean, server_default="true")
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    company_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_type: Mapped[str] = mapped_column(String(20))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_name: Mapped[str] = mapped_column(String(120), server_default="")
    action: Mapped[str] = mapped_column(String(120))
    resource_type: Mapped[str | None] = mapped_column(String(60))
    resource_id: Mapped[str | None] = mapped_column(String(60))
    summary: Mapped[str] = mapped_column(Text, server_default="")
    metadata_: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, server_default="{}")
    created_at: Mapped[datetime] = _created()


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"
    worker_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    current_task_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    processed_count: Mapped[int] = mapped_column(Integer, server_default="0")


class Integration(Base):
    __tablename__ = "integrations"
    id: Mapped[uuid.UUID] = _uuid_pk()
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    provider: Mapped[str] = mapped_column(String(30))
    account_login: Mapped[str] = mapped_column(String(255))
    token_ciphertext: Mapped[str] = mapped_column(Text)
    token_hint: Mapped[str] = mapped_column(String(20), server_default="")
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=_utcnow
    )


class Build(Base):
    __tablename__ = "builds"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    cycle_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(String(30), server_default="planning")
    requested_repo_name: Mapped[str | None] = mapped_column(String(100))
    repo_owner: Mapped[str | None] = mapped_column(String(100))
    private: Mapped[bool] = mapped_column(Boolean, server_default="true")
    repo_full_name: Mapped[str | None] = mapped_column(String(255))
    repo_url: Mapped[str | None] = mapped_column(Text)
    default_branch: Mapped[str | None] = mapped_column(String(100))
    scaffold_sha: Mapped[str | None] = mapped_column(String(64))
    stack: Mapped[str | None] = mapped_column(String(30))
    kind: Mapped[str] = mapped_column(String(20), server_default="mvp")  # mvp | web_app
    brief: Mapped[str] = mapped_column(Text, server_default="")
    summary: Mapped[str] = mapped_column(Text, server_default="")
    plan: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default="[]")
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=_utcnow
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PullRequest(Base):
    __tablename__ = "pull_requests"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    build_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    item_index: Mapped[int] = mapped_column(Integer)
    number: Mapped[int | None] = mapped_column(Integer)
    url: Mapped[str | None] = mapped_column(Text)
    branch: Mapped[str] = mapped_column(String(255))
    title: Mapped[str] = mapped_column(String(255), server_default="")
    head_sha: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(30), server_default="open")
    ci_status: Mapped[str] = mapped_column(String(30), server_default="pending")
    ci_summary: Mapped[str] = mapped_column(Text, server_default="")
    ci_url: Mapped[str | None] = mapped_column(Text)
    review: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    files: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default="[]")
    fix_attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    pushed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=_utcnow
    )
    merged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Launch(Base):
    __tablename__ = "launches"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    cycle_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(String(30), server_default="planning")
    site_key: Mapped[str] = mapped_column(String(64))
    contact_email: Mapped[str] = mapped_column(String(255))
    api_base: Mapped[str] = mapped_column(Text)
    api_key: Mapped[str] = mapped_column(Text, server_default="")
    requested_repo_name: Mapped[str | None] = mapped_column(String(100))
    repo_owner: Mapped[str | None] = mapped_column(String(100))
    repo_full_name: Mapped[str | None] = mapped_column(String(255))
    repo_url: Mapped[str | None] = mapped_column(Text)
    site_url: Mapped[str | None] = mapped_column(Text)
    site_commit: Mapped[str | None] = mapped_column(String(64))
    pages_status: Mapped[str | None] = mapped_column(String(30))
    plan: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    landing_copy: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    review: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    signup_goal: Mapped[int] = mapped_column(Integer, server_default="50")
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=_utcnow
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Ship phase: the product's browser app, published under app/ on the same site.
    app_status: Mapped[str] = mapped_column(String(30), server_default="none")
    app_build_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    app_url: Mapped[str | None] = mapped_column(Text)
    app_commit: Mapped[str | None] = mapped_column(String(64))
    app_source_sha: Mapped[str | None] = mapped_column(String(64))
    app_files: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    app_gate: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    app_published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    app_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WaitlistSignup(Base):
    __tablename__ = "waitlist_signups"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    launch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    email: Mapped[str] = mapped_column(String(254))
    message: Mapped[str] = mapped_column(Text, server_default="")
    source: Mapped[str] = mapped_column(String(60), server_default="direct")
    consent_text: Mapped[str] = mapped_column(Text)
    consented_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reply_status: Mapped[str] = mapped_column(String(20), server_default="none")
    created_at: Mapped[datetime] = _created()


class PageView(Base):
    __tablename__ = "page_views"
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    launch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    source: Mapped[str] = mapped_column(String(60), primary_key=True)
    views: Mapped[int] = mapped_column(Integer, server_default="0")


class AppOpen(Base):
    __tablename__ = "app_opens"
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    launch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    source: Mapped[str] = mapped_column(String(60), primary_key=True)
    opens: Mapped[int] = mapped_column(Integer, server_default="0")


class ContentDraft(Base):
    __tablename__ = "content_drafts"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    launch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    signup_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    kind: Mapped[str] = mapped_column(String(30))
    channel: Mapped[str] = mapped_column(String(30))
    target: Mapped[str] = mapped_column(String(255), server_default="")
    title: Mapped[str] = mapped_column(String(300), server_default="")
    body: Mapped[str] = mapped_column(Text)
    notes: Mapped[str] = mapped_column(Text, server_default="")
    link: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), server_default="draft")
    posted_url: Mapped[str | None] = mapped_column(Text)
    created_by_agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=_utcnow
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# --- Revenue (migration 0006, docs/REVENUE.md) ----------------------------------------------------------------------


class Offer(Base):
    __tablename__ = "offers"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    launch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(String(30), server_default="awaiting_approval")
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, server_default="")
    button_label: Mapped[str] = mapped_column(String(40), server_default="")
    unit_amount: Mapped[int] = mapped_column(BigInteger)  # minor units (pence)
    currency: Mapped[str] = mapped_column(String(3))
    proposal: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    simulated: Mapped[bool] = mapped_column(Boolean, server_default="false")
    livemode: Mapped[bool | None] = mapped_column(Boolean)
    stripe_product_id: Mapped[str | None] = mapped_column(String(255))
    stripe_price_id: Mapped[str | None] = mapped_column(String(255))
    stripe_payment_link_id: Mapped[str | None] = mapped_column(String(255))
    payment_link_url: Mapped[str | None] = mapped_column(Text)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sync_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=_utcnow
    )
    live_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    offer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    stripe_session_id: Mapped[str] = mapped_column(String(255), unique=True)
    stripe_payment_intent_id: Mapped[str | None] = mapped_column(String(255))
    amount: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    livemode: Mapped[bool] = mapped_column(Boolean)
    paid_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PaymentAdjustment(Base):
    __tablename__ = "payment_adjustments"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    payment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    kind: Mapped[str] = mapped_column(String(10))  # refund | dispute
    stripe_id: Mapped[str] = mapped_column(String(255), unique=True)
    amount: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(String(40))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Memory(Base):
    """Something the company should remember: an owner's note, a decision, an outcome or an agent's lesson."""

    __tablename__ = "memories"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id"))
    kind: Mapped[str] = mapped_column(String(20))  # note | feedback | decision | outcome | lesson
    source: Mapped[str] = mapped_column(String(10))  # owner | platform | agent
    agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    task_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    ref_type: Mapped[str | None] = mapped_column(String(30))
    ref_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    dedupe_key: Mapped[str | None] = mapped_column(String(120))
    title: Mapped[str] = mapped_column(String(200))
    content: Mapped[str] = mapped_column(Text)
    importance: Mapped[int] = mapped_column(SmallInteger, server_default="3")
    pinned: Mapped[bool] = mapped_column(Boolean, server_default="false")
    embedding: Mapped[list[float] | None] = mapped_column(ARRAY(Float(precision=24)))
    embedding_model: Mapped[str | None] = mapped_column(String(100))
    uses: Mapped[int] = mapped_column(Integer, server_default="0")
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created()


# --- Serverless mode (migration 0005, docs/SERVERLESS.md) ---------------------------------------------------------


class OwnerClaim(Base):
    __tablename__ = "owner_claims"
    id: Mapped[uuid.UUID] = _uuid_pk()
    auth_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    email: Mapped[str] = mapped_column(String(255))
    code_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), server_default="pending")
    error: Mapped[str] = mapped_column(Text, server_default="")
    created_at: Mapped[datetime] = _created()
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DashboardCache(Base):
    __tablename__ = "dashboard_cache"
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), primary_key=True)
    path: Mapped[str] = mapped_column(String(500), primary_key=True)
    status: Mapped[int | None] = mapped_column(Integer)
    content_type: Mapped[str] = mapped_column(String(100), server_default="")
    body: Mapped[str | None] = mapped_column(Text)
    refreshed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    wanted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DashboardCommand(Base):
    __tablename__ = "dashboard_commands"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    method: Mapped[str] = mapped_column(String(10))
    path: Mapped[str] = mapped_column(String(500))
    body: Mapped[Any] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), server_default="pending")
    response_status: Mapped[int | None] = mapped_column(Integer)
    response_body: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RunnerState(Base):
    __tablename__ = "runner_state"
    id: Mapped[bool] = mapped_column(Boolean, primary_key=True, server_default="true")
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    woken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    refreshed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    run_url: Mapped[str] = mapped_column(Text, server_default="")
    owner_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # the owner's dashboard is open


class RateLimit(Base):
    __tablename__ = "rate_limits"
    bucket: Mapped[str] = mapped_column(String(100), primary_key=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    hits: Mapped[int] = mapped_column(Integer)
