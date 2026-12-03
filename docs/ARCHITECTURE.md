# ACOS architecture (v0.1.0)

## Components

```
 Browser (React dashboard)
    │  HTTPS: REST + server-sent events (live activity)
    ▼
 API (FastAPI) ──────────────┐
    │                        │ reads/writes, scoped per owner or company
    ▼                        ▼
 PostgreSQL  ◄────────── Worker(s) ──► AI gateway ──► Anthropic / OpenAI / OpenAI-compatible / Ollama / simulation
  (RLS, audit log,           │
   task queue)               └──────► Research sources (Hacker News, GitHub, Stack Exchange)
```

- **API** (`backend/app/api`): owner authentication, companies, the workspace (agents, tasks, research, decisions,
  products, approvals, audit), finance, and a server-sent-event stream of the audit log.
- **Worker** (`backend/app/orchestration/worker.py`): claims queued tasks from PostgreSQL and runs them. Run one or
  more as separate processes, or embedded in the API with `RUN_WORKER_IN_API=true`.
- **AI gateway** (`backend/app/ai`): one interface over every provider. It handles:
  - fallback chains per tier;
  - structured JSON output, validated with Pydantic;
  - pre-call budget checks;
  - usage and cost recording.
- **Research client** (`backend/app/research`): fetches public market signals and records each one as a source the
  agents may cite.

## Data model

| Table | Contents |
| --- | --- |
| `users` | Owners |
| `companies` | Status, stage, budget, spend, limits (in `settings`) |
| `departments`, `agents` | The organisation; each agent has a role, model tier, system prompt and limits |
| `tasks` | The work queue: kind, input, output, status, attempts, depth, parent; one row per unit of agent work |
| `agent_messages` | Hand-offs between agents (assignment, research result, completion report, error report) |
| `research_sources` | Every fetched source: provider, URL, title, snippet, metrics |
| `opportunities` | Proposed opportunities with ratings, platform-computed score, evidence and qualification result |
| `decisions` | Strategy, product selection and cycle reviews, with rationale and evidence |
| `products` | Spec and architecture for a selected opportunity |
| `approvals` | Requests that need the owner |
| `model_usage` | One row per model call: tokens, cost, latency, success |
| `audit_logs` | Append-only history of everything that happened |
| `worker_heartbeats` | Worker liveness |

## Tenant isolation

Isolation is enforced by PostgreSQL, so an application bug cannot leak one company's data into another.

- **Policies.** Every company-owned table has `ENABLE` and `FORCE ROW LEVEL SECURITY`, with a policy keyed on
  `company_id`.
- **Scope per transaction.** Each transaction sets `app.user_id`, `app.company_id` or `app.system` with
  `set_config(..., true)`, so the setting ends with the transaction. A SQLAlchemy `after_begin` hook re-applies the
  session's scope on every transaction.
  - An owner-scoped session sees only that owner's companies (`acos_company_visible()`).
  - A company-scoped session sees only that company.
  - An unscoped session sees nothing.
- **Composite foreign keys.** Keys such as `(company_id, agent_id)` make cross-company references impossible even
  for system-scoped code.
- **Startup guard.** The API refuses to start if its database role is a superuser or has `BYPASSRLS`, because RLS
  would not apply.
- **Owner checks.** Company endpoints resolve the company under the owner's scope first and return 404 when it is not
  visible.

## Task engine

- **Claiming.** Workers claim work with `FOR UPDATE OF t, c SKIP LOCKED`, joined to the company. A task is only
  claimed when:
  - its company is `running`;
  - no other task of that company is running;
  - its `run_after` time has passed.

  So each company runs one task at a time, while many companies run in parallel across workers.
- **Handlers.** Each handler builds its prompt, calls the gateway, validates the structured output and returns a
  *finalizer*. The finalizer writes the results, follow-up tasks, messages and completion in **one transaction**, so a
  crash never leaves a half-applied step.
- **Limits.** Before follow-up tasks are created, the engine checks tasks per cycle, delegation depth and attempts
  (with backoff). Breaching a limit fails the task, which pauses the company and creates an escalation.
- **Stale tasks.** A task left `running` past `TASK_LOCK_TIMEOUT_SECONDS` (worker crash) is re-queued.

The cycle pipeline is fixed code (`handlers.py`). The agents decide the content: strategy, queries, opportunities,
which one to select, the spec and the architecture. The platform decides the control flow and enforces the rules.

## Evidence and scoring

1. The research handler fetches sources and gives them to the research director as `S1…Sn`.
2. Proposals may only cite those references; unknown references are dropped.
3. For each opportunity the platform computes:
   - **verified sources:** distinct cited sources the platform fetched;
   - **independent providers:** distinct providers among them;
   - **score:** a weighted sum of eight 0–100 ratings. The weights are demand 0.20, severity 0.15, revenue 0.15,
     differentiation 0.10, feasibility 0.15, operating cost 0.10, acquisition 0.10 and risk 0.05.
4. An opportunity **qualifies** only with:
   - score ≥ the minimum (default 70);
   - at least the minimum verified sources (default 2) from at least the minimum providers (default 2);
   - a target customer;
   - a feasible MVP;
   - no critical risks.
5. The CEO may only select a qualifying opportunity; the engine rejects any other choice.

The ratings themselves still come from a model, which is why the evidence rules and the owner's review matter.

## AI gateway

- **Routes.** Each tier has a chain of `provider:model` entries, tried in order on provider errors. Settings are
  resolved in this order: the agent's `model_route`, then the company's `settings.ai_routes`, then the environment
  defaults.
- **Budget.** Before each call, the worst-case cost is priced in GBP: an estimate of the prompt tokens plus the full
  `max_tokens`. The call is refused if that exceeds the remaining budget. After the call, the actual cost is recorded
  and added to `companies.ai_spend`.
- **Unpriced models.** Paid models without a price fail closed.
- **Structured output.** Pydantic models are converted to strict JSON schemas (every field required, no extra
  properties) and passed to each provider's native structured-output feature. Replies are validated again with
  Pydantic. A validation failure is retried with the error included in the next prompt.
- **Anthropic.**
  - Effort is set per task.
  - On models that support it, server-side refusal fallback (`fallbacks: "default"`) re-runs a declined request on a
    fallback model.
  - Refusals and truncated replies become explicit errors rather than broken JSON.
- **Simulation provider.** Returns deterministic, clearly labelled output so the whole platform can be run and
  tested for free.

## Threat model

| Threat | Mitigation |
| --- | --- |
| One owner reads or changes another owner's company | RLS on every table, owner-scoped lookups (404), composite keys; covered by tests |
| Bug or injection in a query crosses tenants | The database enforces RLS regardless of the query; the app role cannot bypass it |
| Prompt injection via fetched web content | Content delimited and markup-neutralised; marked as untrusted data; agents cannot cause side effects beyond their structured output; scores and qualification computed by code; budget and approvals enforced by code |
| Agents overspend | Pre-call worst-case budget check; unpriced paid models refused; spend recorded per call |
| Runaway delegation loops | Limits on tasks per cycle, depth, attempts and research rounds; breaches escalate to the owner |
| Tampering with history | Audit log is append-only (triggers block UPDATE, DELETE and TRUNCATE) |
| Account takeover / open sign-up | Argon2 password hashing, signed expiring JWTs, registration closed after the first owner by default |
| Leaked secrets | Secrets only via environment; `.env` is git-ignored; no secrets in the database |

## Known limitations in v0.1

- **Audit-log immutability depends on the table owner.** The app role owns the tables (it runs migrations), and a
  table owner can drop triggers. For stronger guarantees, run migrations as a separate owner role and give the app
  role only DML rights.
- **Research uses public developer communities only.** These signals are indirect: willingness to pay is never
  verified. Treat selected opportunities as hypotheses.
- **Agents do not build products yet.** The cycle ends at a build-ready spec and architecture.
- **No revenue tracking.** No payment integrations, so revenue is always zero.
- **Live updates.** The event stream polls the audit log every 1.5 s rather than using `LISTEN/NOTIFY`.
- **Sessions.** JWTs live in `localStorage`. A stricter deployment would use httpOnly cookies with CSRF protection.

## Differences from the original blueprint, and why

| Blueprint | v0.1 | Reason |
| --- | --- | --- |
| Redis + Celery task queue | PostgreSQL queue (`SKIP LOCKED`) | One less service to host and pay for on a £0–100 budget; transactions cover task results and follow-ups atomically |
| LangGraph agent graphs | Explicit handlers and a fixed pipeline | Easier to audit and test; limits and evidence rules are enforced in plain code. Graph-style flows can be added once agents build products |
| pgvector memory | Not yet | Not needed for one research-to-spec cycle; planned with the build phase |
| Agents build and launch products | Stops at build-ready | Building safely needs sandboxes, repository access and deploy approvals, which is the next phase |
| Revenue dashboards | Spend only; revenue shown as £0 | The platform reports real figures only, and there are no payment integrations yet |
