"""API request and response models."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

from app.orchestration import tools as agent_tools


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# Auth ------------------------------------------------------------------------------------------------


class Credentials(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=200)
    registration_code: str | None = Field(default=None, max_length=200)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(max_length=200)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserOut(ORM):
    id: uuid.UUID
    email: str
    role: str
    created_at: datetime


# Companies -------------------------------------------------------------------------------------------


class CompanySettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_research_rounds: int | None = Field(default=None, ge=1, le=10)
    max_tasks_per_cycle: int | None = Field(default=None, ge=5, le=200)
    max_task_depth: int | None = Field(default=None, ge=3, le=50)
    max_task_attempts: int | None = Field(default=None, ge=1, le=10)
    min_opportunity_score: int | None = Field(default=None, ge=0, le=100)
    min_evidence_sources: int | None = Field(default=None, ge=1, le=10)
    min_evidence_providers: int | None = Field(default=None, ge=1, le=3)
    ai_routes: dict[Literal["strategic", "economy"], str] | None = None
    max_build_items: int | None = Field(default=None, ge=1, le=20)
    max_fix_attempts: int | None = Field(default=None, ge=0, le=10)
    max_tasks_per_build: int | None = Field(default=None, ge=10, le=500)
    auto_merge: bool | None = None
    auto_publish_site: bool | None = None
    auto_publish_app: bool | None = None
    # The highest one-time price (in the company's currency) the Finance Director may propose.
    max_offer_price: int | None = Field(default=None, ge=1, le=10000)

    def as_dict(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True)


class CompanyCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=2000)
    objective: str = Field(default="", max_length=4000)
    ai_budget_limit: Decimal = Field(default=Decimal("5"), ge=0, le=Decimal("10000"))
    settings: CompanySettingsIn = Field(default_factory=CompanySettingsIn)


class CompanyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    objective: str | None = Field(default=None, max_length=4000)
    settings: CompanySettingsIn | None = None


class StartRequest(BaseModel):
    objective: str | None = Field(default=None, max_length=4000)


class CompanyOut(ORM):
    id: uuid.UUID
    name: str
    slug: str
    description: str
    objective: str
    industry: str
    status: str
    pause_reason: str | None
    stage: str
    autonomy_level: str
    ai_budget_limit: Decimal
    ai_spend: Decimal
    currency: str
    settings: dict[str, Any]
    current_cycle_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class CompanySummary(CompanyOut):
    agent_count: int = 0
    active_tasks: int = 0
    pending_approvals: int = 0
    product_count: int = 0


# Agents ----------------------------------------------------------------------------------------------


class DepartmentOut(ORM):
    id: uuid.UUID
    key: str
    name: str
    description: str


class AgentOut(ORM):
    id: uuid.UUID
    department_id: uuid.UUID | None
    manager_id: uuid.UUID | None
    name: str
    role: str
    title: str
    level: str
    model_tier: str
    model_route: str | None
    system_prompt: str
    responsibilities: list[str]
    status: str
    max_tokens_per_task: int
    tasks_completed: int
    tasks_failed: int
    created_at: datetime
    last_active_at: datetime | None
    tools: list[str]  # what the agent may use now: the owner's choice, or its role's defaults
    tools_customised: bool  # false: the role's defaults

    @model_validator(mode="before")
    @classmethod
    def _effective_tools(cls, data: Any) -> Any:
        if isinstance(data, dict):
            return data
        values = {name: getattr(data, name) for name in cls.model_fields if hasattr(data, name)}
        values["tools"] = agent_tools.agent_tools(data)
        values["tools_customised"] = data.tools is not None
        return values


class AgentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    role: str = Field(pattern=r"^[a-z][a-z0-9_]{1,59}$")
    title: str = Field(min_length=2, max_length=120)
    department_key: str = Field(pattern=r"^[a-z][a-z0-9_]{1,49}$")
    department_name: str | None = Field(default=None, max_length=100)
    manager_id: uuid.UUID | None = None
    level: Literal["director", "specialist"] = "specialist"
    model_tier: Literal["strategic", "economy"] = "economy"
    instructions: str = Field(min_length=10, max_length=4000)
    responsibilities: list[str] = Field(default_factory=list, max_length=20)


class AgentUpdate(BaseModel):
    status: Literal["idle", "disabled"] | None = None
    model_tier: Literal["strategic", "economy"] | None = None
    model_route: str | None = Field(default=None, max_length=300)
    max_tokens_per_task: int | None = Field(default=None, ge=1000, le=5_000_000)
    # The tools this agent may use (keys from GET /tools). null: back to its role's defaults.
    tools: list[str] | None = Field(default=None, max_length=30)


class ToolOut(BaseModel):
    key: str
    name: str
    description: str
    risk: Literal["low", "medium", "high"]
    task_kinds: list[str]
    default_roles: list[str]


# Memory ----------------------------------------------------------------------------------------------


class MemoryOut(ORM):
    id: uuid.UUID
    kind: str
    source: str
    agent_id: uuid.UUID | None
    task_id: uuid.UUID | None
    ref_type: str | None
    ref_id: uuid.UUID | None
    title: str
    content: str
    importance: int
    pinned: bool
    uses: int
    last_used_at: datetime | None
    created_at: datetime
    similarity: float | None = None  # with a search query: how close it is (0 to 1)


class MemoryCreate(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    content: str = Field(min_length=2, max_length=2000)
    importance: int = Field(default=4, ge=1, le=5)
    pinned: bool = False


class MemoryUpdate(BaseModel):
    pinned: bool | None = None
    importance: int | None = Field(default=None, ge=1, le=5)


# Work ------------------------------------------------------------------------------------------------


class TaskOut(ORM):
    id: uuid.UUID
    cycle_id: uuid.UUID | None
    parent_task_id: uuid.UUID | None
    assigned_agent_id: uuid.UUID | None
    created_by_agent_id: uuid.UUID | None
    kind: str
    title: str
    objective: str
    acceptance_criteria: list[str]
    priority: int
    status: str
    depth: int
    input: dict[str, Any]
    output: dict[str, Any]
    error: str | None
    attempts: int
    max_attempts: int
    run_after: datetime
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime


class OwnerTaskCreate(BaseModel):
    kind: Literal["research.discover", "finance.review"]
    focus_categories: list[str] = Field(default_factory=list, max_length=6)
    key_questions: list[str] = Field(default_factory=list, max_length=10)


class MessageOut(ORM):
    id: uuid.UUID
    task_id: uuid.UUID | None
    sender_agent_id: uuid.UUID | None
    recipient_agent_id: uuid.UUID | None
    message_type: str
    priority: str
    payload: dict[str, Any]
    requires_response: bool
    created_at: datetime


class SourceOut(ORM):
    id: uuid.UUID
    task_id: uuid.UUID | None
    provider: str
    query: str
    url: str
    title: str
    snippet: str
    metrics: dict[str, Any]
    published_at: datetime | None
    fetched_at: datetime


class OpportunityOut(ORM):
    id: uuid.UUID
    task_id: uuid.UUID | None
    research_round: int
    title: str
    category: str
    problem: str
    target_customer: str
    proposed_solution: str
    mvp_description: str
    mvp_feasible: bool
    ratings: dict[str, Any]
    score: Decimal
    evidence: list[dict[str, Any]]
    verified_source_count: int
    distinct_providers: int
    critical_risks: list[str]
    assumptions: list[str]
    uncertainty: str
    qualifies: bool
    disqualification_reasons: list[str]
    status: str
    created_at: datetime


class DecisionOut(ORM):
    id: uuid.UUID
    company_id: uuid.UUID
    agent_id: uuid.UUID | None
    task_id: uuid.UUID | None
    decision_type: str
    title: str
    rationale: str
    decision: dict[str, Any]
    evidence: list[Any]
    risk_level: str
    created_at: datetime


class ProductOut(ORM):
    id: uuid.UUID
    opportunity_id: uuid.UUID | None
    name: str
    tagline: str
    status: str
    spec: dict[str, Any]
    architecture: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class ApprovalOut(ORM):
    id: uuid.UUID
    company_id: uuid.UUID
    requested_by_agent_id: uuid.UUID | None
    task_id: uuid.UUID | None
    action_type: str
    title: str
    description: str
    action_payload: dict[str, Any]
    status: str
    resolution_note: str | None
    created_at: datetime
    resolved_at: datetime | None


class ApprovalDecision(BaseModel):
    note: str | None = Field(default=None, max_length=2000)
    amount: Decimal | None = Field(default=None, gt=0, le=Decimal("10000"))


class UsageOut(ORM):
    id: uuid.UUID
    agent_id: uuid.UUID | None
    task_id: uuid.UUID | None
    purpose: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cost: Decimal
    latency_ms: int
    success: bool
    error: str | None
    created_at: datetime


class AuditOut(ORM):
    id: int
    company_id: uuid.UUID | None
    actor_type: str
    actor_id: uuid.UUID | None
    actor_name: str
    action: str
    resource_type: str | None
    resource_id: str | None
    summary: str
    metadata: dict[str, Any] = Field(validation_alias="metadata_")
    created_at: datetime


# Build phase -------------------------------------------------------------------------------------------


class GitHubConnect(BaseModel):
    token: str = Field(min_length=20, max_length=500)


class IntegrationOut(BaseModel):
    provider: str = "github"
    connected: bool
    account_login: str | None = None
    token_hint: str | None = None
    updated_at: datetime | None = None
    warnings: list[str] = []


class BuildCreate(BaseModel):
    product_id: uuid.UUID
    repo_name: str | None = Field(default=None, max_length=100, pattern=r"^[A-Za-z0-9._-]+$")
    repo_owner: str | None = Field(default=None, max_length=100, pattern=r"^[A-Za-z0-9-]+$",
                                   description="An organisation to create the repository in (default: your account)")
    private: bool = True


class PullRequestOut(ORM):
    id: uuid.UUID
    build_id: uuid.UUID
    item_index: int
    number: int | None
    url: str | None
    branch: str
    title: str
    head_sha: str | None
    status: str
    ci_status: str
    ci_summary: str | None
    ci_url: str | None
    review: dict[str, Any] | None
    files: list[dict[str, Any]]
    fix_attempts: int
    created_at: datetime
    updated_at: datetime
    merged_at: datetime | None


class BuildOut(ORM):
    id: uuid.UUID
    product_id: uuid.UUID
    status: str
    requested_repo_name: str | None
    repo_owner: str | None
    private: bool
    repo_full_name: str | None
    repo_url: str | None
    default_branch: str | None
    stack: str | None
    kind: str
    brief: str
    summary: str
    plan: list[dict[str, Any]]
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    pull_requests: list[PullRequestOut] = []


# Launch phase ------------------------------------------------------------------------------------------


class LaunchCreate(BaseModel):
    product_id: uuid.UUID
    contact_email: EmailStr = Field(description="Shown publicly on the landing page for privacy requests")
    repo_name: str | None = Field(default=None, max_length=100, pattern=r"^[A-Za-z0-9._-]+$")
    repo_owner: str | None = Field(default=None, max_length=100, pattern=r"^[A-Za-z0-9-]+$")
    signup_goal: int | None = Field(default=None, ge=1, le=1_000_000)


class LaunchUpdate(BaseModel):
    signup_goal: int = Field(ge=1, le=1_000_000)


class RevisionRequest(BaseModel):
    note: str = Field(min_length=3, max_length=2000)


class AppBuildRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Build before the waitlist reaches its signup goal.
    override: bool = False
    # For an app that is already live: what should change.
    brief: str = Field(default="", max_length=2000)


class LaunchOut(ORM):
    id: uuid.UUID
    product_id: uuid.UUID
    status: str
    site_key: str
    contact_email: str
    api_base: str
    requested_repo_name: str | None
    repo_owner: str | None
    repo_full_name: str | None
    repo_url: str | None
    site_url: str | None
    pages_status: str | None
    plan: dict[str, Any]
    landing_copy: dict[str, Any]
    review: dict[str, Any]
    signup_goal: int
    created_at: datetime
    updated_at: datetime
    published_at: datetime | None
    closed_at: datetime | None
    app_status: str
    app_build_id: uuid.UUID | None
    app_url: str | None
    app_gate: dict[str, Any]
    app_published_at: datetime | None
    app_updated_at: datetime | None
    visits: int = 0
    signups: int = 0
    app_opens: int = 0
    warnings: list[str] = []


class SignupOut(ORM):
    id: uuid.UUID
    email: str
    message: str
    source: str
    consented_at: datetime
    reply_status: str
    created_at: datetime


class DraftOut(ORM):
    id: uuid.UUID
    launch_id: uuid.UUID
    signup_id: uuid.UUID | None
    kind: str
    channel: str
    target: str
    title: str
    body: str
    notes: str
    link: str | None
    status: str
    posted_url: str | None
    created_at: datetime
    updated_at: datetime
    approved_at: datetime | None
    posted_at: datetime | None
    recipient: str | None = None


class DraftUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, max_length=300)
    body: str | None = Field(default=None, min_length=1, max_length=20_000)
    status: Literal["draft", "approved", "posted", "discarded"] | None = None
    posted_url: str | None = Field(default=None, max_length=2000, pattern=r"^https?://\S+$")


class PublicSignup(BaseModel):
    email: EmailStr
    message: str = Field(default="", max_length=1000)
    source: str = Field(default="", max_length=200)
    consent: bool = False
    website: str = Field(default="", max_length=500)  # honeypot: people never see or fill it


class PublicVisit(BaseModel):
    source: str = Field(default="", max_length=200)
    path: str = Field(default="", max_length=300)


# ------------------------------------------------------------------------------------------------- revenue


class StripeConnect(BaseModel):
    key: str = Field(min_length=20, max_length=300)


class StripeOut(BaseModel):
    provider: str = "stripe"
    connected: bool
    account_name: str | None = None
    mode: Literal["test", "live"] | None = None
    token_hint: str | None = None
    updated_at: datetime | None = None
    warnings: list[str] = []


class OfferCreate(BaseModel):
    launch_id: uuid.UUID
    instructions: str = Field(default="", max_length=2000)


class OfferOut(BaseModel):
    id: uuid.UUID
    launch_id: uuid.UUID
    product_id: uuid.UUID
    status: str
    name: str
    description: str
    button_label: str
    price: str
    currency: str
    simulated: bool
    livemode: bool | None
    payment_link_url: str | None
    proposal: dict[str, Any]
    approval_id: uuid.UUID | None = None
    payments: int = 0
    gross: str = "0"
    synced_at: datetime | None
    sync_error: str | None
    created_at: datetime
    live_at: datetime | None
    stopped_at: datetime | None
