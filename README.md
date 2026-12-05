# ACOS: Autonomous Company Operating System

ACOS is a web platform where teams of AI agents run software companies. Each company has an AI CEO and directors.
They research IT markets from live sources, pick the best-evidenced opportunity, turn it into a product specification
and architecture, and then **build it**: coding agents write the product in its own GitHub repository, one tested pull
request at a time. Then a growth team **launches it**: a landing page with a waitlist on GitHub Pages, launch posts and
replies drafted for you to send, and real visit and signup numbers. Once the waitlist proves demand, the engineers
**ship it**: the product becomes a browser app published next to its landing page, and the waitlist is invited. With
your approval, the finance team **sells it** through your own Stripe account, and revenue is only what Stripe
reports. You watch everything from one dashboard and step in only when they reach the limits you set.

**Website:** <https://muhammadhaiderabbas.github.io/Autonomous-AI-Company-Platform/> (the dashboard is at
[`/app/`](https://muhammadhaiderabbas.github.io/Autonomous-AI-Company-Platform/app/). It runs on Supabase and GitHub
Actions with no server ([serverless mode](docs/SERVERLESS.md)), or connects to your own ACOS server
([docs/VPS.md](docs/VPS.md))).

![Company overview](docs/screenshots/company.png)

**Version 0.8.0** runs on a small server of your own, or with no server at all:

- Owner login; multiple companies, each fully isolated from the others.
- A gateway that works with several AI providers.
- A founding team that plans, delegates, researches, decides and reports.
- Coding agents that build the chosen product in a GitHub repository through pull requests, with CI as the gate, a
  code review by the CTO and your approval before each merge.
- Free hosting from this repository (Render + Neon), deployed by GitHub Actions after CI passes.
- A growth team that publishes a landing page with a waitlist for each built product on GitHub Pages (free), counts
  visits and signups without cookies, and drafts launch posts and replies to waitlist messages for you to edit and
  send yourself.
- Once the waitlist reaches its goal, coding agents build the product as a browser app through the same pull
  requests, CI and reviews. With your approval it is published on GitHub Pages under a strict security policy, the
  landing page gets an "Open the app" button, app opens are counted, and an invitation to the waitlist is drafted for
  you to send. Later changes go through the same steps.
- This repository's own website: a public ACOS homepage and the dashboard, on GitHub Pages.
- Serverless mode. Run everything on GitHub and Supabase for free, with nothing to host:
  - the dashboard on GitHub Pages signs in with Supabase Auth;
  - the data lives in its own schema in your Supabase database;
  - the agents run in a GitHub Actions workflow that starts on a schedule and when you use the dashboard;
  - landing pages and apps send signups straight to Supabase.

  See [docs/SERVERLESS.md](docs/SERVERLESS.md).
- A server of its own. One command sets up ACOS on a small VPS (free on Oracle Cloud, or about €6 a month on
  Hetzner), with HTTPS, nightly backups and automatic updates, and the agents running all the time. It keeps using
  your Supabase database, so moving from serverless mode loses nothing. See [docs/VPS.md](docs/VPS.md).
- Selling with Stripe. Connect your own Stripe account with a restricted key. The Finance Director proposes
  a one-time offer within the maximum price you set, and you approve it (and can change the price). ACOS then creates
  a Stripe Payment Link and adds a Buy button to the landing page. Revenue is read back from Stripe: paid checkouts
  minus refunds and disputes, with test-mode payments kept apart. See [docs/REVENUE.md](docs/REVENUE.md).
- **New: memory and tools.** Each company remembers its decisions, outcomes, your feedback on approvals and the
  lessons its agents draw, and shows each agent what is relevant to its task. You can add notes, pin, search and
  forget on the new **Memory** page. Each agent has a set of tools (web research, GitHub, publishing, Stripe, memory)
  that you switch on and off on the Organisation page, and the platform enforces them. Research has two more live
  sources: GitHub issues and npm. See [docs/MEMORY.md](docs/MEMORY.md).
- **New: real AI for free.** Free Gemini and Groq keys (no card) work out of the box, also in serverless mode. See
  [Using real AI models](#using-real-ai-models).

## What it does

When you press **Start** on a company, its founding team runs one cycle:

1. **Atlas (CEO)** sets the cycle strategy and briefs the research director.
2. **Scout (Research Director)** generates search queries and fetches live sources from Hacker News, GitHub
   repositories and issues, Stack Exchange and npm, then proposes opportunities. Each proposal must cite those
   sources.
3. The **platform** checks each proposal and scores it itself. The score is a weighted sum of eight ratings, and the
   checks cover verified sources, independent providers, target customer, MVP feasibility and critical risks.
4. **Atlas** selects a qualifying opportunity, or sends research back with a new brief (up to the round limit).
5. **Iris (Product Director)** writes the MVP spec: users, scope, user stories and a pricing hypothesis.
6. **Forge (CTO)** designs the architecture: components, data model, API, infrastructure cost and a build plan.
7. **Ledger (Finance Director)** reviews AI spend and forecasts the next cycle.
8. **Atlas** reviews the cycle and proposes the next objective.

Every step is a task in a queue, every hand-off is a message between agents, and every action lands in an append-only
audit log. The dashboard shows all of it live.

Every decision is also kept in the company's **memory**. Before each task, an agent with the "Read memory" tool sees
the memories most relevant to it (and every pinned note), each marked with who wrote it: you, the platform, or an
agent ([docs/MEMORY.md](docs/MEMORY.md)).

### Building the product

When a product is ready, open **Products → Build this product** (after connecting GitHub under **Integrations**):

1. **Forge (CTO)** plans the MVP as a few small pull requests, creates a repository for the product (private by
   default) and pushes a scaffold: README, product and architecture docs, the build plan and a CI workflow.
2. **Byte (Software Engineer)** implements the first work item as one pull request: code plus tests for its
   acceptance criteria.
3. **GitHub Actions** runs the tests. If CI fails, Byte reads the log and pushes a fix, up to the fix-attempt limit.
4. **Forge** reviews the diff against the work item: acceptance criteria, security and no weakened tests. Blockers go
   back to Byte.
5. **You** approve the merge from the dashboard (or send it back with a note). Then the next work item starts.
6. When every item is merged, the product is marked **built**.

Agents cannot change the CI workflow or anything under `.github/`; the platform reads CI results itself, so passing
tests cannot be faked. Nothing is built or executed on the ACOS server: all code runs in GitHub Actions.

![Build in progress](docs/screenshots/build.png)

### Launching the product

When a product is built, open **Launch** (the company overview links to it). You give a contact email for the page's
privacy notice; everything else is the agents' work:

1. **Nova (Growth Director)** writes a launch plan: positioning, audience, channels and 30-day targets for visits and
   signups.
2. Nova writes the landing page copy. The platform renders it into a fixed, accessible template: the copy is always
   escaped, the page runs one small first-party script, sets no cookies and has a privacy notice.
3. **You** check the preview and approve it (or reject with a note to have it rewritten). Auto-publish can be turned on
   in Settings.
4. The platform creates a **separate public repository** that holds only the landing page (the product's code stays
   private) and publishes it with **GitHub Pages**, then waits until GitHub reports the build as live.
5. Nova drafts **launch posts** for the planned channels (Hacker News, Reddit, LinkedIn, X, Product Hunt and others),
   each with a tracked link. Nothing is posted for you: you edit, copy, post, and mark each draft posted.
6. Signups and visits arrive back in ACOS. **Echo (Support Specialist)** drafts replies to waitlist messages; you send
   them from your own email. **Review results** asks Nova to assess the numbers and recommend what to do next.

The decision to build the real app waits for real demand: a review can only recommend it once the waitlist reaches
the signup goal you set.

![Launch results](docs/screenshots/launch.png)

![A published landing page (simulation mode)](docs/screenshots/landing-page.png)

### Shipping the app

When the waitlist reaches its signup goal, the Launch tab's app card offers **Build the app** (before that, **Build
it anyway** asks you to confirm). The app is a static browser app: it runs in each visitor's browser and keeps their
data there, so there is no server to host or pay for.

1. **Forge (CTO)** plans the app as a few pull requests in `web/` of the product repository and adds its CI: the app's
   own unit tests plus a platform check that fails on anything the published app's security policy would block
   (inline scripts, remote files, network requests, `eval`, npm dependencies, binary files).
2. **Byte** writes each pull request; CI and Forge's review gate it as in the build phase, and agents may change
   nothing outside `web/`.
3. **You** approve shipping it (**Approve and ship**), or reject it with a note to have the engineers change it first.
   Automatic shipping can be turned on in Settings.
4. The platform copies the app (not its tests or tooling) to `app/` of the landing page's repository and publishes it
   at `<landing page>/app/`. Every HTML page gets a Content-Security-Policy written by the platform, placed before the
   app's own markup: the app can load only its own files and cannot send what people type to any server. The only
   request allowed is an anonymous "app opened" count back to ACOS.
5. The landing page gets an **Open the app** button, and **Nova** drafts an invitation email to the waitlist, with a
   tracked link, for you to send from your own email.
6. **Request a change** on the app card sends your note to the engineers; the update goes through pull requests and
   your approval again, and files the app no longer has are removed from the site.

![The app card on the Launch tab](docs/screenshots/app-live.png)

![A shipped app on GitHub Pages (simulation mode)](docs/screenshots/app.png)

![Research and evidence](docs/screenshots/research.png)

### Selling

Once a landing page is live, the company can sell through **your own Stripe account**
([docs/REVENUE.md](docs/REVENUE.md)):

1. **You** connect Stripe under **Integrations** with a restricted key, and ask for an offer on the company's
   **Revenue** page.
2. **Ledger (Finance Director)** proposes one offer: what the buyer gets and a one-time price, using the visits and
   signups ACOS counted. The platform caps the price at the maximum you set in Settings.
3. **You** approve it, at that price or one you type in. Nothing is sold before that, and you can send it back with a
   note.
4. The platform creates the product, price and **Payment Link** in Stripe and republishes the landing page with a
   **Buy** section. Buyers pay on Stripe's checkout page and come back to a thanks page.
5. ACOS **reads the payments back** from Stripe every few minutes (or when you press **Read now**): paid checkouts
   minus refunds and disputes. Test-mode payments are shown apart and never counted.
6. **Stop selling** switches the Payment Link off and removes the Buy section.

![The Revenue page with an offer on sale (test mode)](docs/screenshots/revenue.png)

![The Buy section on a landing page (test mode)](docs/screenshots/buy.png)

### Autonomy within limits

Agents act on their own inside limits you control per company:

- AI budget
- research rounds
- tasks per cycle
- delegation depth
- retries
- minimum score
- evidence rules

When a limit is reached, the company **pauses and asks you** through an approval:

| Situation | What happens | If you approve |
| --- | --- | --- |
| The next AI call could exceed the budget | The call is not made; the company pauses | The budget increases and blocked work resumes |
| A task fails after all retries | The company pauses | The task is retried |
| No opportunity meets the evidence bar | The company pauses instead of picking a weak idea | Two more research rounds run |
| A pull request passed CI and review | The build waits for you (unless auto-merge is on) | It is merged and the next item starts; reject with a note to send it back |
| A pull request still fails after its fix attempts | The build pauses | The engineer gets more attempts, with your note as guidance |
| A landing page (or a revision) is ready | It waits for you (unless auto-publish is on) | It is published on GitHub Pages; reject with a note to have it rewritten |
| GitHub Pages fails to publish | The launch pauses | Publishing is retried |
| You start the app build before the waitlist reaches its goal | You are asked to confirm, and the decision is recorded | The app is built |
| The app (or a change to it) passed CI and review | It waits for you (unless automatic shipping is on) | It is published; reject with a note to have it changed, or without one to keep it unpublished |
| An offer is ready to sell | It always waits for you; the price is capped at your maximum | The Stripe Payment Link is created (at the price you approve) and the landing page gets a Buy button; reject with a note for a new proposal |

Agents never see or set their own budget, and the platform enforces the limits itself, not the agents' prompts.

The same goes for **tools**. Each agent has its role's tools until you change them on the Organisation page: web
research, reading and writing GitHub, merging, publishing on GitHub Pages, selling with Stripe, writing drafts, and
reading and writing memory. A task that needs a tool its agent lacks stops before it starts and comes to you as an
approval.

### Honest numbers

- **AI spend** is recorded per call from real token usage.
- **Revenue** is read from Stripe by ACOS itself: completed, paid checkouts of the company's Payment Links, minus
  refunds and disputes. Agents cannot record a payment, test-mode payments are shown apart and never counted, and
  Stripe's fees are not deducted. Without Stripe, revenue is £0; the platform never invents figures.
- **Visits and signups** are counted by ACOS itself from the landing page, never reported by an agent. Visits are a
  lower bound: they are not counted for browsers that send Do Not Track or Global Privacy Control. Landing pages are
  told never to invent testimonials, user counts or logos.
- **App opens** are counted the same way, per source (`?utm_source=landing` from the landing page's button,
  `waitlist` from the invitation).
- In **simulation mode**, agents produce clearly labelled `Simulated` output at no cost. Simulation is the default
  until you configure an AI provider. Research sources are still fetched live.

## Quick start (Docker)

You need Docker with Compose.

```bash
cp .env.example .env
```

Set the four required values in `.env` (`JWT_SECRET`, `SECRETS_KEY`, `POSTGRES_PASSWORD`, `ACOS_DB_PASSWORD`).
Generate each one with:

```bash
openssl rand -hex 32
```

```bash
docker compose up --build
```

Open <http://localhost:8080> and create the owner account. The first account can always register; after that,
registration is closed unless `ALLOW_REGISTRATION=true`.

Then create a company and press **Start**.

## Using real AI models

**Free, with no card: Gemini and Groq**

Get a free key from [Google AI Studio](https://aistudio.google.com/apikey) or the
[GroqCloud console](https://console.groq.com/keys) (or both), and set:

```dotenv
GEMINI_API_KEY=...
GROQ_API_KEY=...
AI_ROUTE_STRATEGIC=auto
AI_ROUTE_ECONOMY=auto
```

`auto` uses every provider whose key is set (Anthropic, then Gemini, then Groq), and the simulation when there is
none. In serverless mode `auto` is the default, so adding the keys to Supabase Vault is all it takes. Free tiers
allow few requests a minute and may use what you send to improve their models; when one is busy, ACOS waits, retries
once and moves on to the next provider. Details: [docs/SERVERLESS.md](docs/SERVERLESS.md#real-ai-for-free).

**Routes**

Routes are comma-separated fallback chains of `provider:model`, set per tier:

- `strategic`: CEO, product and CTO.
- `economy`: research and finance.

Defaults go in `.env`. You can override them per company (Settings tab) and per agent.

**Claude (recommended)**

```dotenv
AI_ROUTE_STRATEGIC=anthropic:claude-opus-5-5
AI_ROUTE_ECONOMY=anthropic:claude-haiku-5-5
```

Credentials:

- **Docker:** set `ANTHROPIC_API_KEY`.
- **Running the backend directly on your own machine:** sign in with the Anthropic CLI instead of creating a key:

  ```bash
  ant auth login
  ```

  You can also set `ANTHROPIC_API_KEY` there.

**Other providers**

| Provider | Route example | Configure |
| --- | --- | --- |
| Google Gemini (free key) | `gemini:gemini-flash-latest` | `GEMINI_API_KEY`; free while `AI_FREE_TIER=true` |
| Groq (free key) | `groq:openai/gpt-oss-120b` | `GROQ_API_KEY`; free while `AI_FREE_TIER=true` |
| OpenAI | `openai:<model>` | `OPENAI_API_KEY`, plus a price in `MODEL_PRICES_JSON` |
| Any OpenAI-compatible API (OpenRouter, Together, vLLM, LM Studio…) | `openai_compatible:<model>` | `OPENAI_COMPATIBLE_BASE_URL`, `OPENAI_COMPATIBLE_API_KEY`, plus a price |
| Ollama (free, local) | `ollama:qwen3:8b` | `OLLAMA_BASE_URL` |

Mixing providers is how you keep costs down. For example, a free local model with Claude as the fallback:

```dotenv
AI_ROUTE_ECONOMY=ollama:qwen3:8b,anthropic:claude-haiku-5-5
```

**Cost control**

- Before each call, the gateway prices the worst case: the prompt plus the maximum output, in GBP. If that could
  exceed the company's remaining budget, the call is refused.
- Claude prices are built in.
- For other paid models, add prices to `MODEL_PRICES_JSON`. Paid models without a price are refused, so spend can
  never go untracked.
- The **Finance** tab shows actual spend per agent, model and call.

## Local development

You need Python 3.12+, [uv](https://docs.astral.sh/uv/), Node 22+ and PostgreSQL 15+.

**1. Create an ordinary database role.** Row-level security does not apply to superusers, so the API refuses to start
with one:

```bash
psql -U postgres -c "CREATE ROLE acos LOGIN PASSWORD 'acos' NOSUPERUSER NOBYPASSRLS CREATEDB"
```

```bash
psql -U postgres -c "CREATE DATABASE acos OWNER acos"
```

**2. Start the backend.** These defaults match the role above, so no `.env` is needed:

```bash
cd backend
```

```bash
uv sync
```

```bash
uv run alembic upgrade head
```

```bash
uv run uvicorn app.main:app --reload
```

**3. Start the worker** in a second terminal, inside `backend`:

```bash
uv run python -m app.orchestration.worker
```

**4. Start the frontend** in a third terminal:

```bash
cd frontend
```

```bash
npm ci
```

```bash
npm run dev
```

Open <http://localhost:5173>. The dev server proxies `/api` to port 8000.

API docs are at <http://localhost:8000/api/docs>.

### Tests

The backend tests need a PostgreSQL role like the one above. They create and drop the `acos_test` database
themselves, and use a fake research network, an in-memory fake GitHub (which really runs the generated repositories'
tests as its CI), an in-memory fake Stripe and the simulation provider, so they spend nothing.

To try the build phase locally without a GitHub account, start the fake GitHub (inside `backend`):

```bash
uv run python -m tests.fake_github --port 8765
```

Then start the API and the worker with `GITHUB_API_URL=http://127.0.0.1:8765` set in both terminals, and connect any
token starting with `ghp_test` under **Integrations**. The fake also stands in for GitHub Pages: published landing
pages are served at `http://127.0.0.1:8765/pages-site/<owner>/<repo>/` (and shipped apps under `app/` there), and
their forms and counters post to your local API, so you can try a whole launch and ship offline.

To try selling, also start the fake Stripe (inside `backend`) and set `STRIPE_API_URL=http://127.0.0.1:8766` for the
API and the worker. Any well-formed key works, such as `rk_test_` followed by twenty letters and digits, and its
checkout page has a **Pay** button (see [docs/REVENUE.md](docs/REVENUE.md#trying-it-locally-without-a-stripe-account)):

```bash
uv run python -m tests.fake_stripe --port 8766
```

```bash
cd backend
```

```bash
uv run pytest
```

```bash
uv run ruff check .
```

To type-check and build the frontend:

```bash
cd frontend
```

```bash
npm run build
```

CI runs all of this, plus a Docker build, on every push.

## Deploying

### Free, with no server: GitHub + Supabase

[docs/SERVERLESS.md](docs/SERVERLESS.md) runs ACOS entirely on this repository and a Supabase project:
- the dashboard on GitHub Pages;
- sign-in with Supabase Auth;
- the data in an `acos` schema of your database;
- the agents in the **Agents** workflow ([`.github/workflows/agents.yml`](.github/workflows/agents.yml)), which
  starts every 20 minutes and whenever you use the dashboard.

Setup is a few SQL statements, one Supabase function and one settings file, about 20 minutes. No secret is copied into
GitHub: the runner proves with GitHub's identity token that it is this repository's Agents workflow, and a Supabase
function hands it its credentials from Vault. Changes in the dashboard
take seconds to a few minutes, because the agents' runner has to start first. GitHub Actions is meant for
development work, so treat this as a free way to run ACOS while you try it, then move to a server.

### Free: Render + Neon, deployed from GitHub

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/MuhammadHaiderAbbas/Autonomous-AI-Company-Platform)

The root [`Dockerfile`](Dockerfile) builds one container with the dashboard, the API and the worker.
[`render.yaml`](render.yaml) runs it as a free Render web service with a free Neon PostgreSQL database, and
[`.github/workflows/deploy.yml`](.github/workflows/deploy.yml) deploys each commit on `main` after CI passes.
**[docs/DEPLOY.md](docs/DEPLOY.md)** walks through it step by step (about 20 minutes), including the limits of the
free tiers: the service sleeps after about 15 minutes without traffic, which pauses the agents until you return.

### The ACOS website on GitHub Pages

[`.github/workflows/pages.yml`](.github/workflows/pages.yml) publishes this repository's website on every push to
`main` that changes it:

- `/`: the ACOS homepage ([`site/`](site/)), plain HTML and CSS.
- `/app/`: the dashboard, built for GitHub Pages. Your session token stays in memory only, because product apps are
  published on the same `github.io` origin; reloading the page signs you out. It connects in one of two ways:
  - **Serverless mode:** with a Supabase project in [`.github/acos-serverless.json`](.github/acos-serverless.json)
    (or the `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` repository variables), it signs in with Supabase and needs
    no server ([docs/SERVERLESS.md](docs/SERVERLESS.md)).
  - **Server mode:** otherwise it talks to an ACOS server: the `ACOS_URL` repository variable by default, or one you
    enter on the sign-in page. That server must allow the origin `https://<your-user>.github.io` in `CORS_ORIGINS`
    (the Render blueprint sets it for this repository).

**One-time setup:** in the repository's **Settings → Pages**, set **Source** to **GitHub Actions**. With the default
"Deploy from a branch", GitHub shows this README instead of the website. [docs/DEPLOY.md](docs/DEPLOY.md#7-the-acos-website-on-github-pages)
has the details.

### A small VPS: free on Oracle, or about €6 a month

For agents that run all the time, [docs/VPS.md](docs/VPS.md) sets up ACOS on one small server with one command:

```bash
curl -fsSLo setup.sh https://raw.githubusercontent.com/MuhammadHaiderAbbas/autonomous-ai-company-platform/main/deploy/vps/setup.sh
```

```bash
sudo bash setup.sh
```

- **What runs:** the image from GitHub's container registry, behind Caddy, which gets the HTTPS certificate by itself.
  A free `<ip>.sslip.io` address works without a domain.
- **Database:** your free Supabase project, or PostgreSQL on the server.
- **Upkeep:** nightly backups, automatic security updates, and new ACOS versions installed within 10 minutes of
  passing CI. [`.github/workflows/image.yml`](.github/workflows/image.yml) builds them for x86 and ARM, so the server
  never builds anything.
- **Size:** a 1 GB server is enough (Oracle Cloud Always Free, or a Hetzner CX23 or CAX11).

Coming from serverless mode, the data stays in Supabase and you set a password for your account; the guide covers
the switch.

### Any other host

- Point `DATABASE_URL` at the database. `postgres://`, `postgresql://` and `sslmode=` URLs are converted
  automatically.
- **Use a dedicated role that is not a superuser and has no `BYPASSRLS`.** Some managed databases give you a
  privileged default role. The API checks this and refuses to start rather than run without isolation.
- Migrations run on start. Run the worker as a second service (`python -m app.orchestration.worker`), or set
  `RUN_WORKER_IN_API=true` on a single-service plan.

**Production settings**

- `ENVIRONMENT=production`
- `PUBLIC_URL`: the public HTTPS address of ACOS (on Render, `RENDER_EXTERNAL_URL` is used automatically). Landing
  pages and apps send signups and anonymous counts to it, so it must be reachable from the internet.
- `CORS_ORIGINS`: the origins allowed to use the dashboard API from a browser, such as `https://<your-user>.github.io`
  for the dashboard on GitHub Pages. The dashboard served by ACOS itself needs no entry.
- Strong random `JWT_SECRET` and `SECRETS_KEY`
- `ALLOW_REGISTRATION=false`, and `REGISTRATION_CODE` if the URL is public before you create your account
- HTTPS

## Security model

- **Tenant isolation in the database.**
  - Every company-owned table has PostgreSQL row-level security with `FORCE ROW LEVEL SECURITY`.
  - Each transaction is scoped to one owner or one company; another company's rows are invisible and cannot be
    written.
  - Composite foreign keys stop rows referencing another company's records.
  - Tests check all of this, including direct SQL attempts.
- **Owner-only access.** Every company endpoint returns 404 for companies you do not own.
- **Append-only audit log.** Database triggers reject `UPDATE`, `DELETE` and `TRUNCATE` on `audit_logs`.
- **Untrusted research content.**
  - Fetched text is passed to models inside delimited blocks, with markup neutralised, and agents are told it is
    data, not instructions.
  - Agents can only cite sources the platform fetched itself.
  - Scores and qualification are computed by the platform, not by the agent.
- **Spend limits** are enforced before each model call (see above).
- **Coding agents are boxed in.**
  - Their GitHub token is stored encrypted (AES-256-GCM, bound to its owner) and never returned by the API. Agent
    tasks can read it but database policies stop them changing or deleting it.
  - Changes are validated before they are pushed: no paths outside the repository, no `.github/` or `.git/`, size and
    file-count limits.
  - CI results are read by the platform from GitHub, merges need CI, the CTO's review and (by default) your
    approval, and all code runs in GitHub Actions, never on the ACOS server.
- **Public landing-page endpoints are narrow.**
  - The only unauthenticated writes are a waitlist signup and an anonymous visit count. A request names its landing
    page by an unguessable key, and a database policy lets it read only that one launch.
  - Requests are rate limited per visitor and per page, capped at 8 KB, and filtered with a honeypot field. Replies
    never reveal whether an address is already on the list.
  - Visits are stored only as daily counts per source; no IP addresses, cookies or user agents are kept.
  - Signup emails are never sent to AI models (the support agent sees messages only) or written to the audit log.
    You can export the list as CSV or delete an address on request.
- **Shipped apps are boxed in too.** Agent-written app code is published only after CI, review and (by default) your
  approval, and every page carries a platform-written Content-Security-Policy before any of the app's markup: no
  scripts or files from other servers, no inline scripts, and no network requests except an anonymous open count.
  What people type into an app stays in their browser.
- **Payments stay in Stripe.**
  - Your Stripe key is stored encrypted like the GitHub token, never returned by the API and never given to agents. A
    restricted key with six permissions is enough ([docs/REVENUE.md](docs/REVENUE.md#1-create-a-restricted-key)).
  - Nothing is sold without your approval, and the platform caps the proposed price.
  - Buyers pay on Stripe's checkout page. The Buy button is a plain link, so landing pages still load no outside
    scripts. ACOS stores only amounts, dates and Stripe IDs; buyers' details stay in Stripe.
  - Revenue is only what ACOS reads from Stripe with your key. There is no webhook endpoint to forge.
- Passwords are hashed with Argon2; sessions use signed JWTs.
- **Serverless mode exposes nine database functions and nothing else.**
  - The tables sit in a schema that Supabase's API does not serve. They are owned by a plain role, not a superuser
    and without `BYPASSRLS`.
  - The dashboard functions need a Supabase sign-in that the agents' runner has linked with the registration code.
  - The landing-page functions repeat the server's checks: rate limits, size caps, the honeypot, validation and
    consent.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design, the threat model and the known limitations.

## Project layout

```
backend/              FastAPI API, worker, orchestration, AI gateway (Python, uv)
  app/api/            HTTP endpoints
  app/ai/             AI gateway, providers (anthropic, openai, gemini, groq, ollama, mock), pricing
  app/memory/         company memory: storing, embedding and finding what is relevant to a task
  app/orchestration/  task engine, agent handlers (research, build, launch, ship), agents' tools (tools.py),
                      company lifecycle, worker
  app/build/          GitHub client, repository scaffold and CI templates (web.py for apps), change validation
  app/launch/         landing-page template, published-app security (app_site.py), public endpoint guards, metrics
  app/research/       live research sources
  app/revenue/        Stripe client, offers, the sync that reads payments back, and the ledger
  app/serverless.py   the agents' runner for serverless mode (GitHub Actions + Supabase)
  app/runner_credentials.py  the runner's credentials: repository secrets, or Supabase Vault via GitHub's OIDC token
  app/set_password.py set an owner's password from the command line
  migrations/         Alembic migrations (schema, RLS policies, audit triggers)
  tests/              isolation, lifecycle, build, launch, ship, serverless, revenue, memory and tools, research
                      source, gateway and provider tests; fake_github.py, fake_supabase.py and fake_stripe.py
frontend/             React dashboard (Vite, TypeScript, Tailwind)
site/                 the ACOS homepage, published with the dashboard by .github/workflows/pages.yml
deploy/               database init script for Docker
  vps/                the VPS install: setup.sh, compose.yml, Caddyfile, backup, restore and update scripts
docs/                 architecture notes, deployment guides (DEPLOY.md, SERVERLESS.md, VPS.md), selling with
                      Stripe (REVENUE.md), memory and tools (MEMORY.md) and screenshots
Dockerfile            single-service image (dashboard + API + worker) for free hosting
render.yaml           Render blueprint
.github/workflows/    CI, the image for VPS installs, Render deploys, the website, and the serverless Agents runner
.github/acos-serverless.json  public settings of serverless mode (Supabase project, pooler hosts)
supabase/functions/   the Edge Function that gives the serverless runner its credentials from Vault
```

## Roadmap

1. ~~**Build:** coding agents that open pull requests against a product repository, with CI as the gate and owner
   approval before merges.~~ Done in v0.2.
2. ~~**Launch:** landing pages with a waitlist, privacy-friendly analytics, and marketing and support agents that
   draft for the owner.~~ Done in v0.3.
3. ~~**Ship the app:** once a waitlist reaches its goal, deploy the product itself (with owner approval) and invite
   the waitlist.~~ Done in v0.4, as browser apps on GitHub Pages. Apps that need a server of their own are a later
   step.
4. ~~**No server:** run on GitHub and Supabase alone.~~ Done in v0.5 ([serverless mode](docs/SERVERLESS.md)).
5. ~~**A server of its own:** a VPS deployment (Docker, Caddy, backups) for agents that run all the time, moving
   from serverless mode without losing data.~~ Done in v0.6 ([docs/VPS.md](docs/VPS.md)).
6. ~~**Revenue:** payment integrations (e.g. Stripe), with revenue recorded only from verified payment events.~~
   Done in v0.7 ([selling with Stripe](docs/REVENUE.md)): one-time offers through Payment Links, with revenue read
   back from Stripe. Subscriptions and delivering what was bought are later steps.
7. ~~**Memory and tools:** vector memory per company, more research sources, per-agent tool permissions.~~ Done in
   v0.8 ([docs/MEMORY.md](docs/MEMORY.md)), with embeddings stored in PostgreSQL arrays so no extension is needed.
   Agents that write their own tools, and tools reaching beyond the platform's integrations, are later steps.
8. **Scale:** a separate migration-owner database role, shared rate limits across instances, and multiple workers
   per company.
