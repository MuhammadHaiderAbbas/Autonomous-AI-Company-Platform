# ACOS architecture (v0.8.0)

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
                             ├──────► GitHub API: product repositories, pull requests, CI results (GitHub Actions),
                             │        landing-page repositories and GitHub Pages
                             └──────► Stripe API (owner's key): products, prices, Payment Links; reads paid
                                      checkouts, refunds and disputes back

 Visitors ──► Landing page (GitHub Pages, static) ──► API public endpoints: waitlist signup, visit count
          │      └─ Buy button (a plain link) ──► Stripe's hosted checkout ──► back to the page's thanks.html
          └─► Product app (GitHub Pages, /app/, static) ──► API public endpoint: anonymous app-open count
                (data stays in the visitor's browser)

 Owner ──► ACOS website (this repository's GitHub Pages: homepage + dashboard at /app/) ──► API (CORS_ORIGINS)
```

In the single-service deployment (root `Dockerfile`) the API also serves the built dashboard (`STATIC_DIR`) and runs
the worker in-process (`RUN_WORKER_IN_API=true`). [Serverless mode](#serverless-mode) runs the same code with no
server at all.

The [VPS install](VPS.md) runs that same image on one small server (`deploy/vps/compose.yml`):

```
 Internet ──► Caddy (:80 → :443, Let's Encrypt, HSTS) ──► app (the image: dashboard + API + worker, port 8000)
                                                            │
              backup (nightly CSV dump, 14 days) ──────────►├──► Supabase (acos schema, session pooler)
                                                            └──► or db (PostgreSQL 17 on the server, localdb profile)

 GitHub Actions: CI ──► Image workflow ──► ghcr.io/<owner>/<repository>:latest (amd64 + arm64)
                                              ▲
 systemd acos-update.timer (every 10 min) ────┘ pull, then restart on a new image
```

- **Caddy** terminates TLS and sets `X-Forwarded-For` from the connection, ignoring any value the client sent. Uvicorn
  trusts that header, so the public endpoints' rate limits see the visitor's address.
- **Backups** are taken in one session with the system scope on, because row-level security applies to ACOS's own
  role. `restore.sh` loads the tables in foreign-key order inside one transaction, with an admin role.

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
- **Launch layer** (`backend/app/launch`): the landing-page template (`site.py`), the published-app transform and
  security policy (`app_site.py`), the guards for the public endpoints (`guard.py`: rate limits, source
  normalisation) and launch metrics (`metrics.py`).
- **Revenue layer** (`backend/app/revenue`): a small Stripe REST client (`stripe.py`), offer helpers for the landing
  page (`offers.py`), the sync that reads payments back (`sync.py`) and the ledger that totals them (`ledger.py`).
- **Website** (`site/`, `.github/workflows/pages.yml`): the ACOS homepage and a build of the dashboard for GitHub
  Pages (hash routes, server address chosen on the sign-in page, session token kept in memory).

## Data model

| Table | Contents |
| --- | --- |
| `users` | Owners |
| `companies` | Status, stage, budget, spend, limits (in `settings`) |
| `departments`, `agents` | The organisation; each agent has a role, model tier, system prompt, limits and its tools (`tools`: null means the role's defaults) |
| `tasks` | The work queue: kind, input, output, status, attempts, depth, parent; one row per unit of agent work |
| `agent_messages` | Hand-offs between agents (assignment, research result, completion report, error report) |
| `research_sources` | Every fetched source: provider, URL, title, snippet, metrics |
| `opportunities` | Proposed opportunities with ratings, platform-computed score, evidence and qualification result |
| `decisions` | Strategy, product selection and cycle reviews, with rationale and evidence |
| `products` | Spec and architecture for a selected opportunity |
| `approvals` | Requests that need the owner |
| `model_usage` | One row per model call: tokens, cost, latency, success |
| `audit_logs` | Append-only history of everything that happened |
| `integrations` | Per-owner credentials (the GitHub token and the Stripe key, AES-256-GCM encrypted, bound to the owner), with the Stripe key's mode and account ID |
| `builds` | One build of a product: kind (`mvp` or `web_app`), repository, stack, plan (work items and their status), the owner's brief for an app change |
| `pull_requests` | One row per work item's pull request: branch, head commit, CI status and log excerpt, review, fix attempts |
| `launches` | One launch of a product: status, public site key, landing-page repository and URL, plan, copy, latest review, signup goal; the app's status, build, URL, published files and the signup gate recorded when its build started |
| `waitlist_signups` | Email, optional message, source, the consent text shown and when it was given, reply status |
| `page_views` | Anonymous daily visit counts per launch and source (no per-visit rows) |
| `app_opens` | Anonymous daily app-open counts per launch and source |
| `content_drafts` | Launch posts, support replies and the app invitation for the owner to edit and send: channel, text, tracked link, status, posted URL |
| `offers` | Something sold on a landing page: name, description, button label, one-time price, status (`awaiting_approval`, `creating`, `live`, `stopped`, `replaced`, `rejected`), mode, the Stripe product, price and Payment Link IDs, the proposal and when it was last read from Stripe. At most one live and one pending offer per launch |
| `payments` | One row per completed, paid Checkout Session read from Stripe: amount, currency, mode, time, Stripe IDs. No buyer details |
| `payment_adjustments` | Refunds and disputes of those payments, with their current Stripe status |
| `memories` | The company's memory: kind (`note`, `feedback`, `decision`, `outcome`, `lesson`), source (`owner`, `platform`, `agent`), title, content, importance, pinned, the embedding (`REAL[]`) and which embedder made it, use counts, and a dedupe key so retries remember once |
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

## Memory and tools

Details for owners are in [MEMORY.md](MEMORY.md).

- **Tools** (`orchestration/tools.py`). A registry maps each tool to the task kinds that need it, and each role to
  its default tools. `agents.tools` overrides the defaults per agent.
  - Before a handler runs, the engine checks the agent has every tool its task kind needs. A missing tool is a
    non-retryable `TaskFailure`, which pauses the company with an escalation naming the tool.
  - Each prompt's system part ends with the agent's tools, so the agent does not plan work it cannot do.
- **Remembering** (`memory/store.py`).
  - A SQLAlchemy `before_flush` hook adds a memory for every new `Decision`, in the same transaction, wherever the
    decision is recorded. Its dedupe key is the decision's ID.
  - Approval resolution adds the owner's note as feedback, or a rejection without a note as an outcome.
  - Review handlers add the agent's lessons when it has the `memory.write` tool.
  - Inserts with a dedupe key use `ON CONFLICT DO NOTHING`, so a retried task remembers once.
- **Recall.** `TaskContext.ask` fetches memories once per task for agents with `memory.read`. The query is the task's
  title, objective and the start of its prompt.
  - Ranking is one SQL query: the dot product of normalised vectors (`unnest(embedding, :query)`), plus 0.02 per point
    of importance and 0.15 for pinned. Pinned memories always qualify; others need a similarity of at least 0.08.
    Memories from the current task are excluded.
  - The memories are prepended to the prompt, delimited and marked with their source, with a header saying they are
    context, not instructions. Their IDs are saved in the task's output.
- **Embeddings** (`memory/embeddings.py`). The default is a local hashed bag of words and word pairs (384
  dimensions, blake2b), which needs no model and no network. An OpenAI-compatible embedding model can be used instead
  (`MEMORY_EMBEDDINGS`). Remote embeddings are budget-checked and recorded in `model_usage`, and embedding failures
  only cost the task its memories. Vectors made by another embedder are ignored and re-embedded lazily.
- **Why no pgvector.** Arrays and SQL keep memory working on any PostgreSQL, including Supabase projects without the
  extension. Each search reads one company's memories, which is fine at the scale of one company's history.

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
  output budget the provider will send (`max_tokens`, plus Claude's room to think). The call is refused if that
  exceeds the remaining budget. After the call, the actual cost is recorded and added to `companies.ai_spend`. A
  failed call the provider still charges for (a reply cut off at `max_tokens`, a declined one) is recorded at its
  cost too.
- **Unpriced models.** Paid models without a price fail closed.
- **Structured output.** Pydantic models are converted to strict JSON schemas (every field required, no extra
  properties) and passed to each provider's native structured-output feature. Replies are validated again with
  Pydantic. A validation failure is retried with the error included in the next prompt.
- **Anthropic.**
  - Effort is set per task.
  - Replies are streamed, so long answers (a build's change set) don't depend on one HTTP request staying open.
  - Models that always think (Opus 5.x, Haiku 5.x, Sonnet 5.x, Fable, Mythos) get room to think on top of the
    answer's `max_tokens`, scaled by effort, because thinking counts toward `max_tokens`.
  - On models that support it, server-side refusal fallback (`fallbacks: "default"`) re-runs a declined request on a
    fallback model. The served model's price is used.
  - Refusals and truncated replies become explicit errors rather than broken JSON.
- **Simulation provider.** Returns deterministic, clearly labelled output so the whole platform can be run and
  tested for free.
- **Free-key providers.** `gemini` and `groq` are presets of the OpenAI-compatible adapter with fixed base URLs.
  - They are priced at 0 while `AI_FREE_TIER` is true; a price in `MODEL_PRICES_JSON` wins.
  - If a server rejects the strict JSON schema with a 400, the request is sent again in JSON mode with the schema in
    the prompt, and that model uses JSON mode from then on. Replies are still validated against the schema.
  - On HTTP 429 the adapter waits `AI_RATE_LIMIT_WAIT_SECONDS` and tries once more (after the SDK's own retries),
    then gives way to the next entry in the route.
- **`auto` routes.** `auto` resolves per tier to every provider whose key is set (Anthropic, Gemini, Groq, in that
  order), or to the simulation provider when none is. It is the default in the serverless Agents workflow.
  - The strategic tier then falls back to the economy models, so with a single key an overloaded strong model
    (Gemini answers 503 at busy times) gives way to the lighter one instead of failing the attempt.

## Ship phase

```
owner: Build the app ─► build.plan ─► code.implement ─► CI ─► code.review ─► merge ─► … ─► build.complete
 (signup goal, or override)   (web/ only; platform CI: app tests + check-web.mjs)               │
                                                                                                 ▼
          owner approval (ship_app) or auto_publish_app ─► app.publish ─► app.check ─┬─ first release ─► app.invite ─► idle
                │ reject with a note ─► new app build with the note as its brief       └─ update ─────────────────► idle
                └ reject without one ─► idle, nothing published
```

| Task | Agent | What happens |
| --- | --- | --- |
| `build.plan` (app) | CTO | Plans the app (or the owner's change) as work items, with the `web` stack rules and the repository's current files as context. Adds `docs/APP_PLAN.md`, the web CI workflow and `.github/acos/check-web.mjs`, and an app skeleton on the first app build. |
| `code.implement`, `code.fix`, `code.review` | Engineer, CTO | As in the build phase. Change sets outside `web/` are rejected before they are pushed. |
| `app.publish` | (no model) | Reads `web/` at the merged commit, keeps only publishable files (no tests, tooling, dotfiles or `package.json`), secures every HTML page, writes them under `app/` of the site repository with the re-rendered landing page in one commit, deletes any other file under `app/` (such as files the app no longer has), and requests a Pages build. |
| `app.check` | (no model) | Waits for the Pages build of that commit, like `site.check`. Then the app is live, the product is `shipped` and the decision is recorded. |
| `app.invite` | Growth director | Drafts one email to the waitlist with a tracked link (`?utm_source=waitlist`). The model sees the product, its work items and the number of signups, never addresses; the platform inserts the link. |

- **The gate.** The first app build needs signups at or above the owner's goal, or an explicit override that is
  recorded with the counts at the time (`launches.app_gate`, audit log). Later builds need the owner's description of
  the change.
- **The published app's policy.** Every published HTML page starts with platform-written markup, before anything the
  app wrote: a `Content-Security-Policy` meta tag (`default-src 'self'; script-src 'self'; connect-src 'self'
  <app-open endpoint>; object-src 'none'; frame-src 'none'; form-action 'self'; base-uri 'none'`…), `referrer:
  no-referrer` and the counter script. Policies can only tighten, so nothing later in the page can loosen it. The CI
  check mirrors the policy, so violations are fixed during the build instead of breaking in visitors' browsers.
- **The counter** (`acos-app.js`, written by the platform and overwriting any file of that name) posts the source
  and path to `/api/v1/public/sites/{site_key}/app-open`, skipping browsers that send Do Not Track or Global Privacy
  Control. The endpoint answers 404 until the app has been published; it keeps counting after the waitlist closes.
- **Shared origin.** Apps and landing pages for one GitHub account share `<user>.github.io`, as does the ACOS
  website's dashboard. That is why apps cannot reach any server but the counter, and why the dashboard on Pages keeps
  its token in memory instead of `localStorage`.

## Revenue phase

([REVENUE.md](REVENUE.md) is the owner's guide.)

```
owner: Ask for an offer ─► pricing.propose ─► owner approval (start_selling, price may be changed) ─► offer.create ─► site.deploy ─► … ─► idle
                                  ▲                │ reject with a note                                (Stripe: product,    (Buy section,
                                  └────────────────┘ reject without one ─► idle                         price, Payment Link)  thanks.html)

worker every REVENUE_SYNC_SECONDS / each serverless run / "Read now" ─► sync_company ─► payments, payment_adjustments
```

| Task | Agent | What happens |
| --- | --- | --- |
| `pricing.propose` | Finance Director | Proposes one offer from the product, the app's status, the counted visits, signups and app opens, any live or rejected offer and the owner's note. The platform clamps the price to between 1 and the company's `max_offer_price` (at most 10,000), records the offer and asks the owner. |
| `offer.create` | (no model) | Creates the Stripe product, price and Payment Link with idempotency keys derived from the offer ID, saving each ID as soon as it exists so a retry continues where it stopped. Switches off the previous live link, marks the old offer `replaced`, and republishes the landing page. |
| `site.deploy` | (no model) | As in the launch phase; the page now has a Buy section linking to the Payment Link, and a `thanks.html` that buyers return to. |

- **Approval is always required.** There is no automatic selling setting. The owner can change the price when
  approving (within 1 to 10,000); the proposed price is kept in `offers.proposal` and the approved one in the
  approval's payload.
- **Modes.** The key's mode (test or live) is stored with the integration; each offer records the mode it was created
  in. An offer proposed in simulation mode cannot be approved or created with a live key.
- **The Buy link** is a plain `<a href>` to the Payment Link URL, checked to be `https` with no quotes, angle brackets,
  backslashes or whitespace, then escaped into the template. The page loads no Stripe script, so its CSP is
  unchanged.
- **Reading revenue** (`sync.py`) finds, with the system scope, the companies that have an offer with a Payment Link
  that is live or stopped in the last 180 days, then reads each one in that company's own scope:
  - Checkout Sessions of each Payment Link created since the last read, less 25 hours (a session can complete up to
    24 hours after it starts); one stored as a payment only when `status = complete` and `payment_status = paid`.
  - Refunds since the earliest of those reads less three days, and disputes since the earliest offer went live (at
    most 180 days back), matched to stored payments by payment intent.
  - Payments and adjustments are upserted by their Stripe IDs, so reading twice changes nothing. Errors are kept on
    the offer (`sync_error`) and shown to the owner; outages and rate limits are retried on the next read.
- **The ledger** (`ledger.py`) totals per currency and mode: gross, refunded (refunds that are `pending`,
  `requires_action` or `succeeded`), disputed (disputes that are open or `lost`), and net = gross − refunded −
  disputed, never below zero. Only live-mode totals in the company's currency are revenue; test mode is shown apart.
- **Stopping** switches the Payment Link off synchronously (`active=false`) before anything changes in ACOS, so a page
  never says "stopped" while the link still sells. A failure leaves the offer live and tells the owner.
- **No webhook.** Reading by polling needs no public endpoint, works in serverless mode, and leaves nothing for an
  outsider to forge. The cost is latency: payments appear within `REVENUE_SYNC_SECONDS` (or the next serverless run).

## Serverless mode

Serverless mode ([SERVERLESS.md](SERVERLESS.md)) runs ACOS with nothing listening on a port:
- the database is Supabase's PostgreSQL;
- the agents run in GitHub Actions;
- the dashboard and published pages call Supabase's API.

The API and the worker are unchanged; they run inside a short-lived process instead of a server.

```
 Dashboard (GitHub Pages) ──► Supabase Auth (owner sign-in)
        │
        └──► public.acos_dashboard_* (SECURITY DEFINER) ──► dashboard_cache   (reads)
                                                        ──► dashboard_commands (changes)
                                                        ──► owner_claims       (account linking)
                                                        ──► acos_wake() ──► acos_ops.dispatch() ──pg_net──► GitHub
                                                                                         workflow_dispatch
 Landing pages / apps ──► public.acos_public_* (SECURITY DEFINER) ──► waitlist_signups, page_views, app_opens

 GitHub Actions "Agents" (python -m app.serverless, as acos_app, search_path acos):
   1. links owner_claims whose code hash matches REGISTRATION_CODE to an ACOS user (users.auth_id)
   2. carries out dashboard_commands through the FastAPI app in-process (httpx ASGI transport, a JWT minted for
      that user), so every change goes through the same validation, RLS scope and audit log as on a server
   3. runs due tasks with the normal Worker
   4. refreshes dashboard_cache: for each linked user, a set of warm paths plus every path the dashboard asked for
      in the last seven days, by calling the same API in-process
   5. repeats while tasks are due within ten minutes or the owner was active in the last four, up to 20 minutes;
      then it asks GitHub for another run if work remains
```

- **Schema.** The tables live in `DATABASE_SCHEMA` (`acos`), which `app.db` puts on the search path of every
  connection. The schema is owned by the `acos_app` role, which is not a superuser and has no `BYPASSRLS`. Supabase's
  API serves only `public`, where the nine API functions live; each one has its `search_path` pinned and `EXECUTE`
  revoked from `PUBLIC`.
- **Identity.**
  - The functions read the caller from `request.jwt.claims`, which Supabase's API sets after checking the JWT.
  - An owner's Supabase account maps to an ACOS user through `users.auth_id`. Only the runner sets that mapping,
    and only when the SHA-256 of the code typed matches `REGISTRATION_CODE`; the database never sees the code
    itself.
  - Dashboard functions then work in that user's RLS scope (`app.user_id`).
- **Freshness.**
  - A cached response carries `refreshed_at`. `runner_state` records the runner's heartbeat and its last
    refresh.
  - A change counts as done once the runner has refreshed the cache after carrying it out, so the dashboard never
    shows data from before its own change.
  - The dashboard reloads its queries whenever `refreshed_at` moves.
- **Waking the runner.** `acos_wake()` debounces:
  - nothing while a run's heartbeat is under 45 seconds old;
  - nothing within three minutes of the last wake, unless a run has started since.

  It calls `acos_ops.dispatch()` when that function exists. That function is created by the project owner, outside
  ACOS's migrations, and posts GitHub's `workflow_dispatch` through `pg_net` with a token from Supabase Vault.
- **Staying awake for the owner.** `acos_dashboard_session()`, which the dashboard polls every 8 to 30 seconds while
  it is open and visible, sets `runner_state.owner_seen_at` for a linked owner (at most every 20 seconds). While that
  is under `RUNNER_OWNER_SECONDS` (90) old, a run doesn't end for lack of work. When its budget runs out it reports
  `more_work`, and the workflow starts the next run with its own `GITHUB_TOKEN`. A run that hands over this way sets
  `woken_at` as it finishes, so the dashboard shows "starting" for the gap instead of trying to wake the runner.
  This keeps the dashboard responsive without the wake-up token, once a run has started.
- **Public pages.** `acos_public_signup`, `acos_public_visit` and `acos_public_app_open` repeat the checks of the
  server's public endpoints:
  - rate limits, kept in the `rate_limits` table, so they are shared by every caller;
  - an 8 KB cap, validation, the honeypot and consent;
  - the 40-sources-a-day cap.

  Landing pages and apps built while `SUPABASE_URL` is set post to these functions with the publishable key; the
  apps' CSP allows only that one address.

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
| Leaked secrets | Platform secrets only via environment; `.env` is git-ignored. The stored credentials (each owner's GitHub token and Stripe key) are encrypted with AES-256-GCM using a key derived from `SECRETS_KEY`, bound to their owner, never returned by the API, never given to agents, and never included in errors. In serverless mode the command that carries a key is cleared as soon as it has run |
| An agent (or prompt injection in a CI log or repository file) tries to fake a passing build | Agents cannot write `.github/` or `.git/` paths; CI results are read by the platform from GitHub, not reported by agents; merges use the reviewed head commit; owner approval by default |
| Agent tasks tamper with credentials | Integration rows are readable from a company's scope (the worker) but only the owner's own scope can insert, update or delete them (separate RLS policies) |
| Code written by agents runs on the platform | It never does: it runs only in GitHub Actions in the product's repository |
| A public deployment is claimed by a stranger before the owner signs up | `REGISTRATION_CODE` (set in the Render blueprint) is required to create an account; registration closes after the first owner |
| Spam or abuse through the public waitlist endpoints | Unguessable site keys, per-visitor and per-page rate limits, an 8 KB body cap, a honeypot field, server-side validation, and RLS limiting each request to one launch |
| An agent (or prompt injection in a waitlist message) injects script into the landing page or leaks signups | Copy is escaped into a fixed template with a strict CSP; waitlist messages reach the model as delimited untrusted data without email addresses; drafts are never sent automatically |
| Visitors are tracked without consent | No cookies or per-visit records; visits are aggregate counters; GPC and Do Not Track are honoured; signups record the exact consent text shown |
| Agent-written app code (or prompt injection in it) exfiltrates what users type, loads remote code, or attacks other pages on the shared `github.io` origin | Platform-written CSP before the app's markup (own files only; no network except the counter; no inline script, frames, plugins or `<base>`); CI check, CTO review and owner approval before publishing; the dashboard on that origin keeps no token in storage |
| An app build quietly changes the product's server code or CI | Writes outside `web/` are rejected; `.github/` stays platform-only |
| Serverless: a stranger signs up to the Supabase project and claims the ACOS owner account | Linking needs the registration code (checked by the runner against a hash, five attempts an hour per account); a linked ACOS user cannot be linked to a second sign-in |
| Serverless: callers reach ACOS tables through Supabase's API | The tables are in a schema the API does not serve; only nine functions are executable, each validating input and scoping itself with RLS |
| Serverless: abuse of the wake-up to burn GitHub Actions time | Only linked owners and linking attempts wake the runner, at most once every three minutes; the dispatch token can only start workflows in this repository |
| Serverless: secrets or data in public run logs | `QUIET_LOGS` hides SQL parameters and task details; secrets live in Actions secrets (masked) and Supabase Vault |
| Fake revenue: an agent reports sales, or someone forges a payment notice | Revenue is only what the platform reads from Stripe with the owner's key; agents have no way to record a payment, and there is no webhook endpoint to post to |
| An agent (or prompt injection) sells something the owner did not agree to, or at an abusive price | Every offer needs the owner's approval; the proposed price is clamped to the owner's maximum by code; offers are one-time Payment Links only; the offer's text is escaped into the fixed template |
| A Stripe key is misused | A restricted key with six permissions is recommended (a full secret key gets a warning); publishable keys are refused; the key is encrypted, never shown to agents, and only used by platform code for the calls listed in REVENUE.md |
| A retry creates duplicate products or Payment Links | Idempotency keys derived from the offer ID; each Stripe ID is saved as soon as it exists; at most one live and one pending offer per launch (unique indexes) |
| A simulated offer is sold for real money | Offers proposed in simulation mode are refused with a live key, at approval and again when the link is created |
| Buyers' personal data leaks through ACOS | ACOS stores only amounts, dates and Stripe IDs; names, emails and cards stay in Stripe; agents see totals only |
| Prompt injection persists through memory (a fetched page or an agent's output becomes a "lesson" that steers later tasks) | Memories are delimited, markup-neutralised and labelled with their source and how far to trust it, under a header saying they are not instructions; agents can only add lessons (when they have `memory.write`), never edit or delete; the owner sees, searches and forgets memories; every control that matters (budget, approvals, tools, evidence rules) is enforced by code, whatever a memory says |
| One company's memory leaks into another's prompts | `memories` has RLS like every company table; recall runs in the company's scope; tested below the API |
| An agent does work the owner took away from it | Tools are checked by the engine before each task, not by the prompt; a missing tool stops the task and asks the owner |
| Personal data from research sources | npm results keep only package data, never maintainers' or publishers' names or emails; GitHub issue results keep the issue's text and counts, as before for other sources |

## Known limitations in v0.8

- **Audit-log immutability depends on the table owner.** The app role owns the tables (it runs migrations), and a
  table owner can drop triggers. For stronger guarantees, run migrations as a separate owner role and give the app
  role only DML rights.
- **Research uses public developer communities only** (Hacker News, GitHub repositories and issues, Stack Exchange
  and npm). These signals are indirect: willingness to pay is never verified. Treat selected opportunities as
  hypotheses. The GitHub issues and npm formats were checked against the live APIs; Hacker News and Stack Exchange
  were not reachable from where 0.8 was built, and are unchanged since earlier versions.
- **Memory search is linear per company and, by default, word-based.** The local embedder matches shared words, not
  meaning; an embedding model fixes that (`gemini:gemini-embedding-001` is free). Remote embeddings were tested against
  a fake endpoint only.
- **Free AI tiers are unverified here.** The Gemini and Groq adapters were tested against mocked HTTP (request shape,
  JSON-mode fallback, rate-limit handling). Their model names, limits and structured-output support change; confirm
  with a first run on your own keys.
- **Shipped apps are static browser apps.** They keep data in each visitor's browser (localStorage or IndexedDB)
  with export and import; there are no accounts, sync or server-side features. Products that need a server are a
  later step.
- **The published policy is a meta tag.** GitHub Pages cannot send custom headers, so the CSP is delivered in the
  page. It covers scripts, connections, frames and forms, but not directives that only work as headers (such as
  `frame-ancestors`), so an app page could be framed by another site.
- **Rate limits are per process on a server.** The public endpoints' limits live in memory, which suits the
  single-service deployment; several API instances would each apply their own limits. (In serverless mode they are
  kept in the database.)
- **Serverless mode is slow to react and borrows GitHub Actions.**
  - A change waits for the runner, which can take minutes to start; while a run is going, it takes seconds.
  - There is no live event stream; the dashboard polls.
  - GitHub Actions is meant for development work, so long-term use as a backend may fall outside GitHub's
    acceptable use, and scheduled workflows pause after 60 days without repository activity.
  - The pooler connection, a real Actions run and the wake-up with a real token have to be confirmed on the owner's
    own project (see SERVERLESS.md); the database functions were checked on a live Supabase project.
- **A VPS install is one server.**
  - There is no failover.
  - An update restarts ACOS, with a few seconds of downtime.
  - With the local database, backups sit on the same disk until the owner copies them elsewhere.
  - The stack, including HTTPS, registration, the agents, backup and restore, was tested in Docker. A first install on
    a real cloud server (the firewall, a public certificate, and pulling the published image) has to be confirmed by
    the owner.
- **Launch posts are drafts.** ACOS never posts to social networks or sends email; the owner does, and marks each
  draft posted.
- **Visit counts are a lower bound** (privacy opt-outs and blocked scripts are not counted) and are not deduplicated
  per visitor.
- **GitHub Pages was tested against the fake GitHub.** The Pages endpoints follow GitHub's documented REST API. Run a
  first launch on a test product to confirm the token's Pages permission; GitHub Pages on a free account requires
  the site repository to be public. The app check (`check-web.mjs`) ran in the fake CI with real Node.js; it has not
  yet run in GitHub Actions itself.
- **One pull request at a time.** Work items are implemented in order; there is no parallel work within a company.
- **Three stacks.** Generated repositories use Python with pytest or Node with `node --test`; apps use plain
  browser JavaScript with `node --test`.
- **The GitHub integration was tested against an in-memory fake** that mirrors the documented REST API, plus unit
  tests. Run a first build on a test product to confirm your token's permissions.
- **Free hosting sleeps.** On Render's free plan the service, and with it the agents, sleeps after about 15 minutes
  without traffic (see `docs/DEPLOY.md` for the optional keep-awake workflow).
- **Selling is basic.** One-time Payment Links only: no subscriptions, coupons, taxes or quantities, one offer per
  landing page, and nothing is unlocked or delivered after a payment. Stripe's fees are not deducted from revenue,
  inquiries (`warning_*` disputes) are not counted, and payments in another currency are listed but not converted.
- **Stripe was tested against a fake.** The client follows Stripe's documented REST API (checked against the official
  Python library's source) and runs against an in-memory fake Stripe in the tests and the browser check. Stripe's own
  API could not be reached from where ACOS was built, and the restricted-key permission names were taken from Stripe's
  documentation, not the Dashboard. Try test mode first.
- **Revenue arrives by polling.** Payments appear within `REVENUE_SYNC_SECONDS` (ten minutes by default), or on the
  next run in serverless mode, unless the owner presses **Read now**.
- **Live updates.** The event stream polls the audit log every 1.5 s rather than using `LISTEN/NOTIFY`.
- **Sessions.** The dashboard served by ACOS keeps its JWT in `localStorage`; the one on GitHub Pages keeps it in
  memory. A stricter deployment would use httpOnly cookies with CSRF protection.

## Differences from the original blueprint, and why

| Blueprint | ACOS today | Reason |
| --- | --- | --- |
| Redis + Celery task queue | PostgreSQL queue (`SKIP LOCKED`) | One less service to host and pay for on a £0–100 budget; transactions cover task results and follow-ups atomically |
| LangGraph agent graphs | Explicit handlers and a fixed pipeline | Easier to audit and test; limits and evidence rules are enforced in plain code. Graph-style flows can be added once agents build products |
| pgvector memory | Not yet | Not needed yet; planned with per-company memory |
| Agents build and launch products | Build via pull requests and CI; launch with a landing page and waitlist first; then ship a browser app on GitHub Pages | All code runs in GitHub Actions rather than on the platform, so no sandbox is needed on a free host. A static landing page on GitHub Pages costs nothing and measures real demand before anything is hosted, and a static app costs nothing to run either |
| Marketing and support agents act on external channels | Agents draft; the owner posts and sends | No paid APIs or account credentials for social networks are needed, and nothing goes out under the owner's name without them |
| Revenue dashboards | Spend only; revenue shown as £0 | The platform reports real figures only, and there are no payment integrations yet |
