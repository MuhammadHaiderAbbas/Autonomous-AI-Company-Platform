# ACOS: Autonomous Company Operating System

ACOS is a web platform where teams of AI agents run software companies. Each company has an AI CEO and directors.
They research IT markets from live sources, pick the best-evidenced opportunity, and turn it into a product
specification and technical build plan. You watch everything from one dashboard and step in only when they reach the
limits you set.

![Company overview](docs/screenshots/company.png)

**Version 0.1.0** is the foundation:

- Owner login.
- Multiple companies, each fully isolated from the others.
- A gateway that works with several AI providers.
- A founding team that plans, delegates, researches, decides and reports.

It deliberately stops at a **build-ready product**: writing and deploying the product's code, marketing and payments
are later phases (see [Roadmap](#roadmap)).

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

Agents never see or set their own budget, and the platform enforces the limits itself, not the agents' prompts.

### Honest numbers

- **AI spend** is recorded per call from real token usage.
- **Revenue** is always £0 in v0.1: there are no payment integrations, and the platform never invents figures.
- In **simulation mode**, agents produce clearly labelled `Simulated` output at no cost. Simulation is the default
  until you configure an AI provider. Research sources are still fetched live.

## Quick start (Docker)

You need Docker with Compose.

```bash
cp .env.example .env
```

Set the three required values in `.env`. Generate each one with:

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
themselves, and use a fake research network and the simulation provider, so they spend nothing.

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

## Deploying on a small budget (£0–100)

The worker must run continuously, so the simplest and cheapest reliable setup is **one small VPS running
`docker compose`**. Put a TLS reverse proxy such as Caddy in front of port 8080. A small VPS from most providers costs
a few pounds a month.

**Managed services** (for example a container host for the API and worker, plus managed PostgreSQL) also work:

- Point `DATABASE_URL` at the database (format: `postgresql+asyncpg://user:pass@host:5432/db`).
- Run `alembic upgrade head` on deploy.
- Run the worker as a second service. On a single-service plan, set `RUN_WORKER_IN_API=true` instead.
- **Use a dedicated role that is not a superuser and has no `BYPASSRLS`.** Some managed databases give you a
  privileged default role. The API checks this and refuses to start rather than run without isolation.
- Free tiers that sleep when idle will also pause your companies' work.
- Serve the built frontend from any static host. Set `VITE_API_URL` at build time, or proxy `/api` to the API, and
  set `CORS_ORIGINS` accordingly.

**Production settings**

- `ENVIRONMENT=production`
- A strong `JWT_SECRET`
- `ALLOW_REGISTRATION=false`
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
- Passwords are hashed with Argon2; sessions use signed JWTs.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design, the threat model and the known limitations.

## Project layout

```
backend/              FastAPI API, worker, orchestration, AI gateway (Python, uv)
  app/api/            HTTP endpoints
  app/ai/             AI gateway, providers (anthropic, openai, ollama, mock), pricing
  app/orchestration/  task engine, agent handlers, company lifecycle, worker
  app/research/       live research sources
  migrations/         Alembic migrations (schema, RLS policies, audit triggers)
  tests/              isolation, lifecycle, gateway and provider tests
frontend/             React dashboard (Vite, TypeScript, Tailwind)
deploy/               database init script for Docker
docs/                 architecture notes and screenshots
```

## Roadmap

1. **Build:** coding agents in sandboxes that open pull requests against a product repository, with CI as the gate
   and owner approval before deploys.
2. **Launch:** landing pages, analytics, marketing and support agents, all within the approval limits.
3. **Revenue:** payment integrations (e.g. Stripe), with revenue recorded only from verified payment events.
4. **Memory and tools:** vector memory per company, more research sources, per-agent tool permissions.
5. **Scale:** a separate migration-owner database role, rate limits, and multiple workers per company.
