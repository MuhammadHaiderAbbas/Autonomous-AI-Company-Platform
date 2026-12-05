"""Structured outputs that agents must return. Every model response is validated against one of these
before anything is written to the database, so agents cannot invent fields or skip required ones."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

# Opportunity evaluation weights (sum to 1.0). Every rating is 0-100 where HIGHER IS MORE FAVOURABLE,
# so for operating costs and security/legal risk a high rating means low cost and low risk.
CRITERIA_WEIGHTS: dict[str, float] = {
    "market_demand": 0.20,
    "problem_severity": 0.15,
    "revenue_potential": 0.15,
    "competition_differentiation": 0.10,
    "development_feasibility": 0.15,
    "operating_costs": 0.10,
    "acquisition_feasibility": 0.10,
    "security_legal_risk": 0.05,
}

ResearchProvider = Literal["hackernews", "github", "stackexchange", "github_issues", "npm"]


class ResearchBrief(BaseModel):
    focus_categories: list[str] = Field(description="IT market categories to investigate")
    key_questions: list[str] = Field(description="Questions the research must answer")
    exclusions: list[str] = Field(description="Areas to avoid, with reasons")


class CEOPlan(BaseModel):
    situation_summary: str
    strategy: str
    research_brief: ResearchBrief
    success_criteria: list[str]
    notes_for_owner: str


class SearchQuery(BaseModel):
    source: ResearchProvider
    query: str = Field(description="Short keyword query, 2-6 words")
    rationale: str


class ResearchQueries(BaseModel):
    queries: list[SearchQuery]


class EvidenceCitation(BaseModel):
    source_ref: str = Field(description="Reference of a source given to you, e.g. S3")
    supports: str = Field(description="What this source shows that supports the opportunity")


class Ratings(BaseModel):
    market_demand: int = Field(ge=0, le=100)
    problem_severity: int = Field(ge=0, le=100)
    revenue_potential: int = Field(ge=0, le=100)
    competition_differentiation: int = Field(ge=0, le=100)
    development_feasibility: int = Field(ge=0, le=100)
    operating_costs: int = Field(ge=0, le=100)
    acquisition_feasibility: int = Field(ge=0, le=100)
    security_legal_risk: int = Field(ge=0, le=100)


class OpportunityProposal(BaseModel):
    title: str
    category: str
    problem: str
    target_customer: str
    proposed_solution: str
    mvp_description: str
    mvp_feasible: bool
    ratings: Ratings
    evidence: list[EvidenceCitation]
    critical_risks: list[str] = Field(description="Unresolved critical legal or security issues only")
    assumptions: list[str]
    uncertainty: str


class ResearchFindings(BaseModel):
    market_summary: str
    opportunities: list[OpportunityProposal]


class CEOEvaluation(BaseModel):
    action: Literal["select", "continue_research"]
    selected_opportunity_ref: str = Field(description="e.g. O2 when action is select, otherwise empty")
    rationale: str
    product_name: str
    product_tagline: str
    next_research_brief: ResearchBrief
    risks_accepted: list[str]


class Segment(BaseModel):
    segment: str
    pains: list[str]


class UserStory(BaseModel):
    as_a: str
    i_want: str
    so_that: str
    acceptance_criteria: list[str]


class PricePoint(BaseModel):
    tier: str
    price_gbp_per_month: float = Field(ge=0)
    includes: list[str]


class PricingHypothesis(BaseModel):
    model: str
    price_points: list[PricePoint]
    rationale: str


class ProductSpec(BaseModel):
    name: str
    tagline: str
    problem_statement: str
    target_users: list[Segment]
    value_proposition: str
    mvp_scope: list[str]
    out_of_scope: list[str]
    user_stories: list[UserStory]
    pricing_hypothesis: PricingHypothesis
    success_metrics: list[str]
    risks: list[str]


class Component(BaseModel):
    name: str
    responsibility: str
    technology: str


class DataEntity(BaseModel):
    name: str
    fields: list[str]


class Endpoint(BaseModel):
    method: str
    path: str
    purpose: str


class Milestone(BaseModel):
    name: str
    deliverables: list[str]


class Architecture(BaseModel):
    summary: str
    components: list[Component]
    data_entities: list[DataEntity]
    api_endpoints: list[Endpoint]
    infrastructure: str
    estimated_monthly_cost_gbp: float = Field(ge=0)
    security_considerations: list[str]
    build_plan: list[Milestone]
    open_questions: list[str]


class FinanceReview(BaseModel):
    summary: str
    spend_assessment: str
    forecast_next_cycle_gbp: float = Field(ge=0)
    forecast_basis: str
    recommendations: list[str]


LESSONS_HELP = ("1-3 lessons for the company's later work, each one sentence and specific to what happened "
                "(they are saved in the company memory). Empty if there is nothing new to learn.")


class CycleReview(BaseModel):
    company_report: str
    achievements: list[str]
    open_risks: list[str]
    next_objective: str
    recommended_next_phase: str
    lessons: list[str] = Field(description=LESSONS_HELP)


# --- Build phase -------------------------------------------------------------------------------------


class WorkItem(BaseModel):
    title: str = Field(description="Short imperative title, e.g. 'Add the uptime check model and API'")
    description: str = Field(description="What to build in this pull request, concretely")
    acceptance_criteria: list[str] = Field(description="Testable criteria; automated tests must cover them")
    files_hint: list[str] = Field(description="Repository paths this item will most likely create or change")


class BuildPlan(BaseModel):
    summary: str
    stack: Literal["python", "node", "web"] = Field(
        description="python: pytest; node: node --test; web: a static browser app under web/ (ES modules, node --test)")
    repo_name: str = Field(description="Short repository name: letters, digits, '-', '_' or '.'")
    repo_description: str
    testing_strategy: str
    work_items: list[WorkItem] = Field(description="Small, independently testable steps, in build order")


class FileChange(BaseModel):
    path: str = Field(description="Relative path inside the repository")
    action: Literal["write", "delete"]
    content: str = Field(description="The COMPLETE new file content for 'write'; empty for 'delete'")


class ChangeSet(BaseModel):
    summary: str = Field(description="What this change does")
    commit_message: str
    pr_title: str
    pr_body: str = Field(description="Pull request description: what changed, how it is tested")
    files: list[FileChange]
    test_notes: str = Field(description="Which tests cover the acceptance criteria")


class ReviewIssue(BaseModel):
    severity: Literal["blocker", "major", "minor"]
    file: str
    description: str


class CodeReview(BaseModel):
    verdict: Literal["approve", "request_changes"]
    summary: str
    meets_acceptance_criteria: bool
    issues: list[ReviewIssue]


# --- Launch phase ------------------------------------------------------------------------------------

Channel = Literal["hacker_news", "reddit", "x", "linkedin", "product_hunt", "indie_hackers", "dev_to"]
Accent = Literal["indigo", "teal", "orange", "rose", "emerald", "slate"]


class LaunchChannel(BaseModel):
    channel: Channel
    rationale: str = Field(description="Why this audience is likely to care")
    target: str = Field(description="Where exactly, e.g. 'Show HN' or 'r/devops'")


class LaunchPlan(BaseModel):
    positioning: str = Field(description="One or two sentences: for whom, what problem, why different")
    target_audience: str
    key_message: str
    channels: list[LaunchChannel] = Field(description="2-5 channels, most promising first")
    visit_goal: int = Field(ge=0, description="Target landing-page visits in the first 30 days (a target)")
    signup_goal: int = Field(ge=1, description="Target waitlist signups in the first 30 days (a target)")
    success_criteria: list[str]
    risks: list[str]


class Benefit(BaseModel):
    title: str = Field(max_length=80)
    description: str = Field(max_length=300)


class FAQItem(BaseModel):
    question: str = Field(max_length=150)
    answer: str = Field(max_length=600)


class LandingCopy(BaseModel):
    page_title: str = Field(max_length=70, description="Browser tab and search result title")
    meta_description: str = Field(max_length=170, description="Search result description")
    headline: str = Field(max_length=90)
    subheadline: str = Field(max_length=240)
    problem: str = Field(max_length=700, description="The problem in the customer's words, no invented numbers")
    benefits: list[Benefit] = Field(description="3-6 concrete benefits")
    how_it_works: list[str] = Field(description="3-5 short steps")
    audience: str = Field(max_length=300, description="Who it is for")
    pricing_note: str = Field(max_length=200, description="Planned pricing, clearly marked as not final")
    faq: list[FAQItem] = Field(description="2-6 honest questions and answers, including the product's status")
    cta_label: str = Field(max_length=40, description="Button text, e.g. 'Join the waitlist'")
    signup_prompt: str = Field(max_length=200, description="Short line above the signup form")
    message_prompt: str = Field(max_length=120, description="Optional question for signups, e.g. 'What would you "
                                                            "use it for?'")
    accent: Accent


class DraftPost(BaseModel):
    channel: Channel
    target: str = Field(description="Where to post, e.g. 'Show HN' or 'r/devops'")
    title: str = Field(description="Post title; empty where the channel has none")
    body: str = Field(description="The full post text. Use {link} where the landing-page link goes.")
    posting_notes: str = Field(description="Community rules and timing advice for the owner")


class LaunchDrafts(BaseModel):
    summary: str
    drafts: list[DraftPost]


class SupportReply(BaseModel):
    message_ref: str = Field(description="Reference of the message you answer, e.g. M2")
    category: Literal["question", "feature_request", "use_case", "complaint", "spam", "other"]
    subject: str
    body: str = Field(description="The reply email. Do not promise dates, prices or features that are not "
                                  "decided.")
    needs_owner_attention: bool


class SupportReplies(BaseModel):
    replies: list[SupportReply]


class LaunchReview(BaseModel):
    summary: str
    assessment: str = Field(description="What the recorded numbers do and do not show")
    recommendation: Literal["keep_promoting", "revise_page", "build_app", "stop"]
    next_actions: list[str]
    copy_suggestions: list[str]
    lessons: list[str] = Field(description=LESSONS_HELP)


class AppInvite(BaseModel):
    summary: str
    subject: str = Field(description="The email subject line")
    body: str = Field(description="The invitation email to waitlist members. Put {link} where the app link goes. "
                                  "Plain text; honest about what works today and that it is early access.")
    notes: str = Field(description="Advice for the owner on sending it (BCC, timing, follow-up)")


class PricingProposal(BaseModel):
    offer_name: str = Field(max_length=80, description="What the buyer pays for, as shown on Stripe's checkout "
                                                       "page, e.g. 'Founding supporter: lifetime access'")
    description: str = Field(max_length=600, description="Plain text: exactly what the buyer gets and when. Only "
                                                         "what exists today or the owner has committed to; no "
                                                         "invented guarantees, deadlines or features.")
    price: float = Field(gt=0, le=10000, description="The one-time price in the company's currency (major units, "
                                                     "e.g. 19 for £19)")
    button_label: str = Field(max_length=40, description="The buy button's label, e.g. 'Become a founding "
                                                         "supporter'")
    rationale: str = Field(max_length=1500, description="Why this price, citing the facts below")
    evidence: list[str] = Field(description="Facts from the brief that support the price, quoted as given")
    risks: list[str] = Field(description="What could make this price or offer wrong")
