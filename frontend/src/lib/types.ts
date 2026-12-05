export type CompanyStatus = "idle" | "running" | "paused";

export interface Company {
  id: string;
  name: string;
  slug: string;
  description: string;
  objective: string;
  industry: string;
  status: CompanyStatus;
  pause_reason: string | null;
  stage: string;
  autonomy_level: string;
  ai_budget_limit: string;
  ai_spend: string;
  currency: string;
  settings: Record<string, unknown> & { suggested_next_objective?: string; ai_routes?: Record<string, string> };
  current_cycle_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface CompanySummary extends Company {
  agent_count: number;
  active_tasks: number;
  pending_approvals: number;
  product_count: number;
}

export interface Agent {
  id: string;
  department_id: string | null;
  manager_id: string | null;
  name: string;
  role: string;
  title: string;
  level: "executive" | "director" | "specialist";
  model_tier: "strategic" | "economy";
  model_route: string | null;
  system_prompt: string;
  responsibilities: string[];
  status: "idle" | "working" | "disabled";
  max_tokens_per_task: number;
  tasks_completed: number;
  tasks_failed: number;
  created_at: string;
  last_active_at: string | null;
  /** The tools this agent may use now: the owner's choice, or its role's defaults. */
  tools: string[];
  tools_customised: boolean;
}

export interface Tool {
  key: string;
  name: string;
  description: string;
  risk: "low" | "medium" | "high";
  task_kinds: string[];
  default_roles: string[];
}

export type MemoryKind = "note" | "feedback" | "decision" | "outcome" | "lesson";

export interface Memory {
  id: string;
  kind: MemoryKind;
  source: "owner" | "platform" | "agent";
  agent_id: string | null;
  task_id: string | null;
  ref_type: string | null;
  ref_id: string | null;
  title: string;
  content: string;
  importance: number;
  pinned: boolean;
  uses: number;
  last_used_at: string | null;
  created_at: string;
  similarity: number | null;
}

export interface Department {
  id: string;
  key: string;
  name: string;
  description: string;
}

export interface Task {
  id: string;
  cycle_id: string | null;
  parent_task_id: string | null;
  assigned_agent_id: string | null;
  created_by_agent_id: string | null;
  kind: string;
  title: string;
  objective: string;
  acceptance_criteria: string[];
  priority: number;
  status: "queued" | "running" | "succeeded" | "failed" | "blocked" | "cancelled";
  depth: number;
  input: Record<string, unknown>;
  output: Record<string, unknown>;
  error: string | null;
  attempts: number;
  max_attempts: number;
  run_after: string;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
}

export interface Evidence {
  source_id: string;
  ref: string;
  provider: string;
  title: string;
  url: string;
  supports: string;
}

export interface Opportunity {
  id: string;
  task_id: string | null;
  research_round: number;
  title: string;
  category: string;
  problem: string;
  target_customer: string;
  proposed_solution: string;
  mvp_description: string;
  mvp_feasible: boolean;
  ratings: Record<string, number>;
  score: string;
  evidence: Evidence[];
  verified_source_count: number;
  distinct_providers: number;
  critical_risks: string[];
  assumptions: string[];
  uncertainty: string;
  qualifies: boolean;
  disqualification_reasons: string[];
  status: "candidate" | "selected" | "rejected";
  created_at: string;
}

export interface Source {
  id: string;
  task_id: string | null;
  provider: string;
  query: string;
  url: string;
  title: string;
  snippet: string;
  metrics: Record<string, unknown>;
  published_at: string | null;
  fetched_at: string;
}

export interface Decision {
  id: string;
  company_id: string;
  agent_id: string | null;
  task_id: string | null;
  decision_type: string;
  title: string;
  rationale: string;
  decision: Record<string, unknown>;
  evidence: Evidence[];
  risk_level: string;
  created_at: string;
}

export interface ProductSpec {
  name: string;
  tagline: string;
  problem_statement: string;
  target_users: { segment: string; pains: string[] }[];
  value_proposition: string;
  mvp_scope: string[];
  out_of_scope: string[];
  user_stories: { as_a: string; i_want: string; so_that: string; acceptance_criteria: string[] }[];
  pricing_hypothesis: {
    model: string;
    price_points: { tier: string; price_gbp_per_month: number; includes: string[] }[];
    rationale: string;
  };
  success_metrics: string[];
  risks: string[];
}

export interface Architecture {
  summary: string;
  components: { name: string; responsibility: string; technology: string }[];
  data_entities: { name: string; fields: string[] }[];
  api_endpoints: { method: string; path: string; purpose: string }[];
  infrastructure: string;
  estimated_monthly_cost_gbp: number;
  security_considerations: string[];
  build_plan: { name: string; deliverables: string[] }[];
  open_questions: string[];
}

export interface Product {
  id: string;
  opportunity_id: string | null;
  name: string;
  tagline: string;
  status: string;
  spec: Partial<ProductSpec>;
  architecture: Partial<Architecture>;
  created_at: string;
  updated_at: string;
}

export interface Approval {
  id: string;
  company_id: string;
  requested_by_agent_id: string | null;
  task_id: string | null;
  action_type: string;
  title: string;
  description: string;
  action_payload: Record<string, string>;
  status: "pending" | "approved" | "rejected";
  resolution_note: string | null;
  created_at: string;
  resolved_at: string | null;
}

export interface Message {
  id: string;
  task_id: string | null;
  sender_agent_id: string | null;
  recipient_agent_id: string | null;
  message_type: string;
  priority: string;
  payload: Record<string, unknown>;
  requires_response: boolean;
  created_at: string;
}

export interface AuditEvent {
  id: number;
  company_id: string | null;
  actor_type: "user" | "agent" | "system";
  actor_id: string | null;
  actor_name: string;
  action: string;
  resource_type: string | null;
  resource_id: string | null;
  summary: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface CompanyOverview {
  company: Company;
  tasks: Record<string, number>;
  agents: Record<string, number>;
  pending_approvals: number;
  ai: { calls: number; input_tokens: number; output_tokens: number; spend: string; budget: string; remaining: string };
  recent_decisions: Decision[];
  latest_product: { id: string; name: string; tagline: string; status: string } | null;
}

export interface FinanceReport {
  currency: string;
  budget: string;
  actual_spend: string;
  remaining: string;
  note: string;
  revenue: { live: RevenueTotals; test: RevenueTotals };
  by_agent_model: {
    agent: string | null;
    provider: string;
    model: string;
    calls: number;
    input_tokens: number;
    output_tokens: number;
    cost: string;
  }[];
  recent_calls: {
    id: string;
    agent_id: string | null;
    purpose: string;
    provider: string;
    model: string;
    input_tokens: number;
    output_tokens: number;
    cost: string;
    latency_ms: number;
    success: boolean;
    error: string | null;
    created_at: string;
  }[];
}

export interface GlobalOverview {
  companies: Record<string, number>;
  agents: { total: number; working: number };
  tasks: Record<string, number>;
  ai_spend: string;
  pending_approvals: number;
  revenue: string;
  revenue_currency: string;
  revenue_test: string;
  revenue_note: string;
  recent_decisions: Decision[];
}

export interface SystemStatus {
  database: string;
  simulation_mode: boolean;
  routes: Record<string, string[]>;
  providers: { provider: string; configured: boolean }[];
  research_providers: string[];
  workers: { worker_id: string; last_seen: string; current_task_id: string | null; processed: number }[];
  environment: string;
}

export interface GitHubIntegration {
  provider: "github";
  connected: boolean;
  account_login: string | null;
  token_hint: string | null;
  updated_at: string | null;
  warnings: string[];
}

export interface BuildItem {
  title: string;
  description: string;
  acceptance_criteria: string[];
  files_hint: string[];
  status: "pending" | "in_progress" | "in_review" | "done";
  pr_id?: string;
}

export interface CodeReview {
  verdict: "approve" | "request_changes";
  summary: string;
  meets_acceptance_criteria: boolean;
  issues: { severity: "blocker" | "major" | "minor"; file: string; description: string }[];
  approved: boolean;
  reviewer: string;
}

export interface PullRequest {
  id: string;
  build_id: string;
  item_index: number;
  number: number | null;
  url: string | null;
  branch: string;
  title: string;
  head_sha: string | null;
  status: "open" | "ci_running" | "ci_failed" | "ci_passed" | "changes_requested" | "awaiting_approval" | "merged" | "closed";
  ci_status: string;
  ci_summary: string | null;
  ci_url: string | null;
  review: Partial<CodeReview> | null;
  files: { path: string; action: "write" | "delete" }[];
  fix_attempts: number;
  created_at: string;
  updated_at: string;
  merged_at: string | null;
}

export interface Build {
  id: string;
  product_id: string;
  kind: "mvp" | "web_app";
  brief: string;
  status: "planning" | "in_progress" | "completed" | "failed" | "cancelled";
  requested_repo_name: string | null;
  repo_owner: string | null;
  private: boolean;
  repo_full_name: string | null;
  repo_url: string | null;
  default_branch: string | null;
  stack: string | null;
  summary: string;
  plan: BuildItem[];
  created_at: string;
  updated_at: string;
  completed_at: string | null;
  pull_requests: PullRequest[];
}

export type LaunchStatus = "planning" | "awaiting_approval" | "publishing" | "live" | "revising" | "cancelled";

export type AppStatus = "none" | "building" | "awaiting_approval" | "publishing" | "live";

export interface AppGate {
  signups: number;
  goal: number;
  override: boolean;
  started_at: string;
}

export interface LaunchChannel {
  channel: string;
  rationale: string;
  target: string;
}

export interface LandingCopy {
  page_title: string;
  meta_description: string;
  headline: string;
  subheadline: string;
  problem: string;
  benefits: { title: string; description: string }[];
  how_it_works: string[];
  audience: string;
  pricing_note: string;
  faq: { question: string; answer: string }[];
  cta_label: string;
  signup_prompt: string;
  message_prompt: string;
  accent: string;
}

export interface LaunchReview {
  summary: string;
  assessment: string;
  recommendation: "keep_promoting" | "revise_page" | "build_app" | "stop";
  next_actions: string[];
  copy_suggestions: string[];
  reviewed_at: string;
  reviewer: string;
  metrics: { visits: number; signups: number };
}

export interface Launch {
  id: string;
  product_id: string;
  status: LaunchStatus;
  site_key: string;
  contact_email: string;
  api_base: string;
  requested_repo_name: string | null;
  repo_owner: string | null;
  repo_full_name: string | null;
  repo_url: string | null;
  site_url: string | null;
  pages_status: string | null;
  plan: Partial<{
    positioning: string;
    target_audience: string;
    key_message: string;
    channels: LaunchChannel[];
    visit_goal: number;
    signup_goal: number;
    success_criteria: string[];
    risks: string[];
  }>;
  landing_copy: Partial<LandingCopy>;
  review: Partial<LaunchReview>;
  signup_goal: number;
  created_at: string;
  updated_at: string;
  published_at: string | null;
  closed_at: string | null;
  visits: number;
  signups: number;
  warnings: string[];
  app_status: AppStatus;
  app_build_id: string | null;
  app_url: string | null;
  app_gate: Partial<AppGate>;
  app_published_at: string | null;
  app_updated_at: string | null;
  app_opens: number;
}

export interface LaunchMetrics {
  visits: number;
  signups: number;
  conversion_rate: number | null;
  signup_goal: number;
  goal_progress: number | null;
  messages: number;
  unanswered_messages: number;
  days_live: number;
  by_day: { day: string; visits: number; signups: number; app_opens: number }[];
  by_source: { source: string; visits: number; signups: number; conversion_rate: number | null }[];
  app_opens: number;
  app_days_live: number;
  app_sources: { source: string; opens: number }[];
}

export interface Signup {
  id: string;
  email: string;
  message: string;
  source: string;
  consented_at: string;
  reply_status: "none" | "drafted" | "replied";
  created_at: string;
}

export interface ContentDraft {
  id: string;
  launch_id: string;
  signup_id: string | null;
  kind: "launch_post" | "support_reply" | "app_invite";
  channel: string;
  target: string;
  title: string;
  body: string;
  notes: string;
  link: string | null;
  status: "draft" | "approved" | "posted" | "discarded";
  posted_url: string | null;
  created_at: string;
  updated_at: string;
  approved_at: string | null;
  posted_at: string | null;
  recipient: string | null;
}

export interface StripeIntegration {
  provider: "stripe";
  connected: boolean;
  account_name: string | null;
  mode: "test" | "live" | null;
  token_hint: string | null;
  updated_at: string | null;
  warnings: string[];
}

export interface RevenueTotals {
  currency: string;
  livemode: boolean;
  payments: number;
  gross: string;
  refunded: string;
  disputed: string;
  net: string;
}

export type OfferStatus = "awaiting_approval" | "rejected" | "creating" | "live" | "stopped" | "replaced";

export interface Offer {
  id: string;
  launch_id: string;
  product_id: string;
  status: OfferStatus;
  name: string;
  description: string;
  button_label: string;
  price: string;
  currency: string;
  simulated: boolean;
  livemode: boolean | null;
  payment_link_url: string | null;
  proposal: {
    rationale?: string;
    evidence?: string[];
    risks?: string[];
    proposed_price?: string;
    capped?: boolean;
    maximum?: string;
    feedback?: string;
    proposed_by?: string;
  };
  approval_id: string | null;
  payments: number;
  gross: string;
  synced_at: string | null;
  sync_error: string | null;
  created_at: string;
  live_at: string | null;
  stopped_at: string | null;
}

export interface RecordedPayment {
  id: string;
  offer_id: string;
  paid_at: string;
  amount: string;
  currency: string;
  refunded: string;
  disputed: string;
  livemode: boolean;
  status: string;
}

export interface RevenueReport {
  currency: string;
  stripe: { connected: boolean; mode: "test" | "live" | null; account_name: string | null };
  max_offer_price: number;
  live: RevenueTotals;
  test: RevenueTotals;
  other: RevenueTotals[];
  recent_payments: RecordedPayment[];
  offers: Offer[];
  launches: { id: string; status: string; live: boolean; site_url: string | null }[];
  last_synced_at: string | null;
  sync_errors: string[];
  note: string;
}
