# ACOS: Autonomous Company Operating System

ACOS is a web platform where teams of AI agents run software companies. Each company has an AI CEO and directors.
They research IT markets from live sources, pick the best-evidenced opportunity, turn it into a product specification
and architecture, and then **build it**: coding agents write the product in its own GitHub repository, one tested pull
request at a time. You watch everything from one dashboard and step in only when they reach the limits you set.

![Company overview](docs/screenshots/company.png)

**Version 0.2.0** adds the build phase to the v0.1 foundation:

- Owner login; multiple companies, each fully isolated from the others.
- A gateway that works with several AI providers.
- A founding team that plans, delegates, researches, decides and reports.
- **New:** coding agents that build the chosen product in a GitHub repository through pull requests, with CI as the
  gate, a code review by the CTO and your approval before each merge.
- **New:** free hosting from this repository (Render + Neon), deployed by GitHub Actions after CI passes.

Deploying the products themselves, marketing and payments are later phases (see [Roadmap](#roadmap)).

## What it does

When you press **Start** on a company, its founding team runs one cycle:

1. **Atlas (CEO)** sets the cycle strategy and briefs the research director.
2. **Scout (Research Director)** generates search queries and fetches live sources from Hacker News, GitHub and Stack
   Exchange, then proposes opportunities. Each proposal must cite those sources.
3. The **platform** checks each proposal and scores it itself. The score is a weighted sum of eight ratings, and the
   checks cover verified sources, independent providers, target customer, MVP feasibility and critical risks.
4. **Atlas** selects a qualifying opportunity, or sends research back with a new brief (up to the round limit).
5. **Iris (Product Director)** writes the MVP spec: users, scope, user stories and a pricing hypothesis.
6. **Forge (CTO)** designs the architecture: components, data model, API, infrastructure cost and a build plan.
7. **Ledger (Finance Director)** reviews AI spend and forecasts the next cycle.
8. **Atlas** reviews the cycle and proposes the next objective.

Every step is a task in a queue, every hand-off is a message between agents, and every action lands in an append-only
audit log. The dashboard shows all of it live.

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

![Research and evidence](docs/screenshots/research.png)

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

Agents never see or set their own budget, and the platform enforces the limits itself, not the agents' prompts.

### Honest numbers

- **AI spend** is recorded per call from real token usage.
- **Revenue** is always £0: there are no payment integrations yet, and the platform never invents figures.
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
| OpenAI | `openai:<model>` | `OPENAI_API_KEY`, plus a price in `MODEL_PRICES_JSON` |
| Any OpenAI-compatible API (OpenRouter, Groq, vLLM, LM Studio…) | `openai_compatible:<model>` | `OPENAI_COMPATIBLE_BASE_URL`, `OPENAI_COMPATIBLE_API_KEY`, plus a price |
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
tests as its CI) and the simulation provider, so they spend nothing.

To try the build phase locally without a GitHub account, start the fake GitHub (inside `backend`):

```bash
uv run python -m tests.fake_github --port 8765
```

Then start the API and the worker with `GITHUB_API_URL=http://127.0.0.1:8765` set in both terminals, and connect any
token starting with `ghp_test` under **Integrations**.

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

### Free: Render + Neon, deployed from GitHub

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/MuhammadHaiderAbbas/Autonomous-AI-Company-Platform)

The root [`Dockerfile`](Dockerfile) builds one container with the dashboard, the API and the worker.
[`render.yaml`](render.yaml) runs it as a free Render web service with a free Neon PostgreSQL database, and
[`.github/workflows/deploy.yml`](.github/workflows/deploy.yml) deploys each commit on `main` after CI passes.
**[docs/DEPLOY.md](docs/DEPLOY.md)** walks through it step by step (about 20 minutes), including the limits of the
free tiers: the service sleeps after about 15 minutes without traffic, which pauses the agents until you return.

### A small VPS (a few pounds a month)

For agents that never sleep, run `docker compose up` on a small VPS and put a TLS reverse proxy such as Caddy in front
of port 8080.

### Any other host

- Point `DATABASE_URL` at the database. `postgres://`, `postgresql://` and `sslmode=` URLs are converted
  automatically.
- **Use a dedicated role that is not a superuser and has no `BYPASSRLS`.** Some managed databases give you a
  privileged default role. The API checks this and refuses to start rather than run without isolation.
- Migrations run on start. Run the worker as a second service (`python -m app.orchestration.worker`), or set
  `RUN_WORKER_IN_API=true` on a single-service plan.

**Production settings**

- `ENVIRONMENT=production`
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
- Passwords are hashed with Argon2; sessions use signed JWTs.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design, the threat model and the known limitations.

## Project layout

```
backend/              FastAPI API, worker, orchestration, AI gateway (Python, uv)
  app/api/            HTTP endpoints
  app/ai/             AI gateway, providers (anthropic, openai, ollama, mock), pricing
  app/orchestration/  task engine, agent handlers (research cycle and build), company lifecycle, worker
  app/build/          GitHub client, repository scaffold and CI templates, change validation
  app/research/       live research sources
  migrations/         Alembic migrations (schema, RLS policies, audit triggers)
  tests/              isolation, lifecycle, build, gateway and provider tests; fake_github.py
frontend/             React dashboard (Vite, TypeScript, Tailwind)
deploy/               database init script for Docker
docs/                 architecture notes, deployment guide and screenshots
Dockerfile            single-service image (dashboard + API + worker) for free hosting
render.yaml           Render blueprint
```

## Roadmap

1. ~~**Build:** coding agents that open pull requests against a product repository, with CI as the gate and owner
   approval before merges.~~ Done in v0.2.
2. **Launch:** deploy each built product (with owner approval), landing pages, analytics, marketing and support
   agents, all within the approval limits.
3. **Revenue:** payment integrations (e.g. Stripe), with revenue recorded only from verified payment events.
4. **Memory and tools:** vector memory per company, more research sources, per-agent tool permissions.
5. **Scale:** a separate migration-owner database role, rate limits, and multiple workers per company.
