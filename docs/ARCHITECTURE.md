# ACOS architecture (v0.3.0)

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
   task queue)               ├──────► Research sources (Hacker News, GitHub, Stack Exchange)
                             └──────► GitHub API: product repositories, pull requests, CI results (GitHub Actions),
                                      landing-page repositories and GitHub Pages

 Visitors ──► Landing page (GitHub Pages, static) ──► API public endpoints: waitlist signup, visit count
```

In the single-service deployment (root `Dockerfile`) the API also serves the built dashboard (`STATIC_DIR`) and runs
the worker in-process (`RUN_WORKER_IN_API=true`).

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
- **Build layer** (`backend/app/build`): a small GitHub REST client (repositories, Git Data API commits, pull
  requests, check runs, job logs, merges, Pages), the repository scaffold and CI templates, and validation of agents'
  change sets.
- **Launch layer** (`backend/app/launch`): the landing-page template (`site.py`), the guards for the public
  endpoints (`guard.py`: rate limits, source normalisation) and launch metrics (`metrics.py`).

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
| `integrations` | Per-owner credentials (the GitHub token, AES-256-GCM encrypted, bound to the owner) |
| `builds` | One build of a product: repository, stack, plan (work items and their status) |
| `pull_requests` | One row per work item's pull request: branch, head commit, CI status and log excerpt, review, fix attempts |
| `launches` | One launch of a product: status, public site key, landing-page repository and URL, plan, copy, latest review, signup goal |
| `waitlist_signups` | Email, optional message, source, the consent text shown and when it was given, reply status |
| `page_views` | Anonymous daily visit counts per launch and source (no per-visit rows) |
| `content_drafts` | Launch posts and support replies for the owner to edit and send: channel, text, tracked link, status, posted URL |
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

## Build phase

The build is a fixed pipeline of task kinds, like the research cycle. Agents decide the content (plan, code, fixes,
review); the platform decides the control flow and talks to GitHub.

```
build.plan ─► code.implement ─► code.ci ─┬─ passed ─► code.review ─┬─ approved ─► owner approval ─► code.merge ─┐
                    ▲                    │                        │                                            │
                    │                    └─ failed ─► code.fix ◄──┴─ changes requested (or owner sends back)   │
                    │                                   └─► code.ci                                            │
                    └───────────────────────────── next work item ◄──────────────────────────────────────────────┘
                                                    (none left) ─► build.complete
```

| Task | Agent | What happens |
| --- | --- | --- |
| `build.plan` | CTO | Plans at most `max_build_items` work items (Python/pytest or Node/`node --test`), creates the repository (private by default, auto-initialised) and commits the scaffold: README, docs, build plan and the CI workflow. Each step is recorded, so a retried task resumes where it stopped. |
| `code.implement` | Software engineer | Gets the work item and the repository's files (within a character budget, relevant files first) and returns complete files. The platform validates them, commits them in one commit on branch `acos/NN-slug` via the Git Data API, and opens a pull request. |
| `code.ci` | (no model) | Reads the check runs for the head commit. While CI is pending it *defers*: the task is re-queued with a later `run_after` without using an attempt, so one company's wait never blocks a worker. Timeouts: no CI started (10 min) or not finished (30 min). On failure it keeps a log excerpt. |
| `code.fix` | Software engineer | Gets the CI log (as untrusted data), the review issues or the owner's note, and pushes a fix to the same branch. Limited by `max_fix_attempts` per pull request; beyond that the build pauses with a `build_stuck` escalation. |
| `code.review` | CTO | Reviews the diff against the work item. Approval counts only if the verdict is approve, acceptance criteria are met and there are no blockers. |
| `code.merge` | (no model) | Squash-merges with the reviewed head commit (so nothing pushed after the review can slip in), deletes the branch and starts the next work item. |
| `build.complete` | (no model) | Marks the build completed, the product built and the company idle, and records a decision. |

- **Merge approvals.** After an approving review the company pauses (`awaiting_owner`) with a `merge_pull_request`
  approval. Approve merges; reject sends the pull request back to the engineer with the owner's note. The company
  setting `auto_merge` skips this step.
- **Limits.** Build tasks share one `cycle_id` per build and are limited by `max_tasks_per_build` (default 80), plus
  the usual attempts and AI budget.
- **Cancelling** a build cancels its queued tasks and pending approvals and frees the product; a task that is already
  running sees the cancellation when it finishes and stops quietly. The repository is left on GitHub.
- **The fake GitHub** (`backend/tests/fake_github.py`) implements the endpoints above in memory and runs each
  commit's real tests as its CI, so the test suite proves that the pipeline, and the simulated agents' code, pass
  the generated CI.

## Launch phase

```
launch.plan ─► launch.copy ─► owner approval ─► site.deploy ─► site.check ─┬─ first publish ─► marketing.drafts ─► idle
                   ▲          (or auto-publish)                  (defers    └─ revision ─────────────────────────► idle
                   │                                              while Pages builds)
                   └── owner asks for a revision (or rejects the page with a note)

owner-triggered, one task each:  support.reply (drafts replies)   launch.review (assesses the numbers)
```

| Task | Agent | What happens |
| --- | --- | --- |
| `launch.plan` | Growth director | Positioning, audience, 2–5 channels and 30-day visit and signup targets, from the product spec and its research evidence. Creates the growth team on first use. |
| `launch.copy` | Growth director | Structured landing-page copy (headline, problem, benefits, steps, FAQ, call to action, accent colour), with explicit rules against invented testimonials, numbers or logos. A revision gets the current copy and the owner's note. |
| `site.deploy` | (no model) | Creates the public site repository on first publish, commits the rendered files in one commit and enables GitHub Pages from `main` (or requests a rebuild). |
| `site.check` | (no model) | Polls the latest Pages build for the commit and *defers* while it builds; a failed build or a timeout (`PAGES_TIMEOUT_MINUTES`) fails the task, which escalates to the owner. |
| `marketing.drafts` | Growth director | One draft per planned channel. The platform adds a tracked link (`?utm_source=hn`, `?utm_source=reddit`…) to each. |
| `support.reply` | Support specialist | Drafts replies to unanswered waitlist messages. The model sees the messages as untrusted data under references (M1, M2…), never the email addresses; the platform maps replies back. |
| `launch.review` | Growth director | Assesses the recorded numbers and recommends keep promoting, revise the page, build the app or stop. `build_app` is downgraded to keep promoting unless signups have reached the owner's goal. |

- **The landing page is a fixed template.** Agents provide text only; every field is HTML-escaped and length-limited.
  The page has a strict Content Security Policy (`script-src 'self'`, `connect-src` limited to the ACOS API), no
  cookies, no third-party requests and a privacy notice naming the owner's contact email.
- **Public endpoints** (`/api/v1/public/sites/{site_key}/signup` and `/visit`) are the only unauthenticated writes.
  The site key is random (about 190 bits). Each request opens a transaction scoped by `app.site_key`, under which an
  RLS policy (`launches_public_read`) exposes only that launch; the write then happens in its company's scope.
  Bodies are JSON sent as `text/plain`, so browsers send simple cross-origin requests without a preflight, and the
  response allows any origin but no credentials. Requests are size-capped (8 KB), rate limited per visitor (by a
  hashed address, never stored) and per page, and checked with a honeypot. Duplicate signups get the same answer as
  new ones. Closed launches answer 410.
- **Visits** are stored only as `(launch, day, source)` counters, capped at 40 sources per day. The page skips
  counting when the browser sends Global Privacy Control or Do Not Track.
- **Owner actions** (revise, draft replies, review) start one task with a fresh `cycle_id`; they wait until the
  company is idle and has no pending approvals.
- **Closing** a launch cancels its queued tasks and pending approvals and makes the public endpoints answer 410. The
  site repository and page stay on GitHub for the owner to archive.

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
| Leaked secrets | Platform secrets only via environment; `.env` is git-ignored. The one stored credential (each owner's GitHub token) is encrypted with AES-256-GCM using a key derived from `SECRETS_KEY`, bound to its owner, never returned by the API, and never included in errors |
| An agent (or prompt injection in a CI log or repository file) tries to fake a passing build | Agents cannot write `.github/` or `.git/` paths; CI results are read by the platform from GitHub, not reported by agents; merges use the reviewed head commit; owner approval by default |
| Agent tasks tamper with credentials | Integration rows are readable from a company's scope (the worker) but only the owner's own scope can insert, update or delete them (separate RLS policies) |
| Code written by agents runs on the platform | It never does: it runs only in GitHub Actions in the product's repository |
| A public deployment is claimed by a stranger before the owner signs up | `REGISTRATION_CODE` (set in the Render blueprint) is required to create an account; registration closes after the first owner |
| Spam or abuse through the public waitlist endpoints | Unguessable site keys, per-visitor and per-page rate limits, an 8 KB body cap, a honeypot field, server-side validation, and RLS limiting each request to one launch |
| An agent (or prompt injection in a waitlist message) injects script into the landing page or leaks signups | Copy is escaped into a fixed template with a strict CSP; waitlist messages reach the model as delimited untrusted data without email addresses; drafts are never sent automatically |
| Visitors are tracked without consent | No cookies or per-visit records; visits are aggregate counters; GPC and Do Not Track are honoured; signups record the exact consent text shown |

## Known limitations in v0.3

- **Audit-log immutability depends on the table owner.** The app role owns the tables (it runs migrations), and a
  table owner can drop triggers. For stronger guarantees, run migrations as a separate owner role and give the app
  role only DML rights.
- **Research uses public developer communities only.** These signals are indirect: willingness to pay is never
  verified. Treat selected opportunities as hypotheses.
- **Products are built but not deployed.** The build ends with merged, tested code in the product's repository, and
  the launch phase measures demand with a landing page. Deploying the app itself (with approval, once the waitlist
  reaches its goal) is the next phase.
- **Rate limits are per process.** The public endpoints' limits live in memory, which suits the single-service
  deployment. Several API instances would each apply their own limits.
- **Launch posts are drafts.** ACOS never posts to social networks or sends email; the owner does, and marks each
  draft posted.
- **Visit counts are a lower bound** (privacy opt-outs and blocked scripts are not counted) and are not deduplicated
  per visitor.
- **GitHub Pages was tested against the fake GitHub.** The Pages endpoints follow GitHub's documented REST API. Run a
  first launch on a test product to confirm the token's Pages permission; GitHub Pages on a free account requires
  the site repository to be public.
- **One pull request at a time.** Work items are implemented in order; there is no parallel work within a company.
- **Two stacks.** Generated repositories use Python with pytest or Node with `node --test`.
- **The GitHub integration was tested against an in-memory fake** that mirrors the documented REST API, plus unit
  tests. Run a first build on a test product to confirm your token's permissions.
- **Free hosting sleeps.** On Render's free plan the service, and with it the agents, sleeps after about 15 minutes
  without traffic (see `docs/DEPLOY.md` for the optional keep-awake workflow).
- **No revenue tracking.** No payment integrations, so revenue is always zero.
- **Live updates.** The event stream polls the audit log every 1.5 s rather than using `LISTEN/NOTIFY`.
- **Sessions.** JWTs live in `localStorage`. A stricter deployment would use httpOnly cookies with CSRF protection.

## Differences from the original blueprint, and why

| Blueprint | ACOS today | Reason |
| --- | --- | --- |
| Redis + Celery task queue | PostgreSQL queue (`SKIP LOCKED`) | One less service to host and pay for on a £0–100 budget; transactions cover task results and follow-ups atomically |
| LangGraph agent graphs | Explicit handlers and a fixed pipeline | Easier to audit and test; limits and evidence rules are enforced in plain code. Graph-style flows can be added once agents build products |
| pgvector memory | Not yet | Not needed yet; planned with per-company memory |
| Agents build and launch products | Build via pull requests and CI; launch with a landing page and waitlist first | All code runs in GitHub Actions rather than on the platform, so no sandbox is needed on a free host. A static landing page on GitHub Pages costs nothing and measures real demand before anything is hosted |
| Marketing and support agents act on external channels | Agents draft; the owner posts and sends | No paid APIs or account credentials for social networks are needed, and nothing goes out under the owner's name without them |
| Revenue dashboards | Spend only; revenue shown as £0 | The platform reports real figures only, and there are no payment integrations yet |
