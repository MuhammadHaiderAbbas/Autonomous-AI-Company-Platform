# Running ACOS without a server (GitHub + Supabase)

Serverless mode runs all of ACOS on free services you already have, with nothing to host:

| Part | Where it runs |
| --- | --- |
| Dashboard | GitHub Pages: this repository's website at `/app/` |
| Sign-in | Supabase Auth |
| Data | Your Supabase database, in its own `acos` schema |
| The agents | GitHub Actions: the **Agents** workflow (`.github/workflows/agents.yml`) |
| Landing pages and apps | GitHub Pages. They send signups and anonymous counts straight to Supabase |

When you outgrow it, move the agents to a server (a small VPS) and keep the same database. See
[Moving to a server later](#moving-to-a-server-later).

## How it works

```
 Owner ──► Dashboard (GitHub Pages) ──► Supabase: Auth + nine ACOS database functions
                                             │  reads: API responses cached by the runner
                                             │  changes: queued for the runner
                                             │  "wake up": GitHub workflow_dispatch (pg_net, token in Vault)
                                             ▼
 GitHub Actions "Agents" workflow ──► the same database (acos schema, as the acos_app role)
   links accounts, carries out queued changes through the ACOS API in-process, runs the agents' tasks,
   refreshes the dashboard's cache, then stops

 Visitors ──► landing pages and apps (GitHub Pages) ──► Supabase: signup / visit / app-open functions
```

- **The dashboard never talks to an ACOS server.** It reads API responses that the runner cached in the database.
  Your changes (create a company, approve a merge, and so on) are saved as commands, and the runner carries them out
  through the same API code a server would use, as you.
- **The runner** is `python -m app.serverless` in GitHub Actions. It starts every 20 minutes, and when the dashboard
  asks for it. Each run:
  - keeps going while tasks are due or you are active, up to 20 minutes;
  - starts the next run itself if work is still waiting.
- **Only nine database functions are reachable** through Supabase's API:
  - `acos_public_signup`, `acos_public_visit` and `acos_public_app_open`, for landing pages and apps;
  - six `acos_dashboard_*` functions, for signed-in owners.

  The tables live in the `acos` schema, which Supabase's API does not expose. Row-level security still isolates
  every company.

### What to expect

- **Changes are not instant.**
  - While a run is going, a change shows up in seconds to about half a minute.
  - When no run is going, the dashboard starts one (it shows "Agents starting…"). GitHub usually starts it within a
    minute or two, sometimes longer.
  - Without the wake-up token from step 5, the runner only starts on its 20-minute schedule.
- **No live activity stream.** The dashboard polls instead. "Data from …" at the bottom of the menu says how fresh it
  is.
- **Run logs are public** in a public repository. The runner keeps its logs short (`QUIET_LOGS`): counts and timings,
  no SQL parameters or task contents. GitHub masks secrets.
- **GitHub Actions is meant for building and testing software.** Using it as an app's always-on backend may fall
  outside GitHub's acceptable use. Treat this mode as a way to try ACOS at no cost, not as permanent hosting.
- **Scheduled workflows pause.** In a public repository, GitHub disables them after 60 days without activity. Re-enable
  the workflow in the Actions tab if that happens.

## Setup

Allow about 20 minutes. You need:
- admin access to the Supabase project;
- the repository's **Settings** on GitHub.

### 1. Prepare the database

**Skip this if ACOS is already set up in your project.** To check, run this in Supabase's SQL editor; it returns a
row if the setup is done:

```sql
select rolname from pg_roles where rolname = 'acos_app';
```

Otherwise, run the [setup SQL](#appendix-setup-sql) below in **Supabase → SQL Editor**, as the default `postgres`
role. It creates:
- a login role `acos_app` (not a superuser, no `BYPASSRLS`);
- an `acos` schema owned by that role;
- the `acos_ops.dispatch()` function that wakes the runner.

It does not touch any other table in the project. The tables and functions themselves are created by the Agents
workflow on its first run (`alembic upgrade head`).

### 2. Give `acos_app` a password

In the SQL editor (use a long random value, for example from `openssl rand -hex 24`):

```sql
alter role acos_app with password 'paste-the-random-password-here';
```

Then build the database address the runner will use:

1. Open **Supabase → Connect** and copy the **Session pooler** connection string (port 5432). Don't use the direct
   connection, which needs IPv6 that GitHub's runners don't have. Don't use the transaction pooler (port 6543)
   either.
2. Change the user from `postgres.<project-ref>` to `acos_app.<project-ref>`, and put in the password:

```
postgresql://acos_app.<project-ref>:<password>@aws-<n>-<region>.pooler.supabase.com:5432/postgres?sslmode=require
```

### 3. Add the repository secrets

Go to **GitHub → Settings → Secrets and variables → Actions → Secrets**:

| Secret | Value |
| --- | --- |
| `DATABASE_URL` | The address from step 2 |
| `SECRETS_KEY` | A random value (`openssl rand -hex 32`). It encrypts the GitHub token and the Stripe key you connect in the dashboard. Keep it: changing it means reconnecting them |
| `REGISTRATION_CODE` | A long random phrase. You type it once in the dashboard to link your account |
| `GEMINI_API_KEY` | Optional, free: real AI with no card. See [Real AI for free](#real-ai-for-free) |
| `GROQ_API_KEY` | Optional, free: a second free provider, used when the first is busy. Same section |
| `ANTHROPIC_API_KEY` | Optional, paid: Claude models, used first when set |

With none of the AI keys, the agents run on the free simulation: clearly labelled simulated output, so you can try
every screen. Research is always live.

### 4. Add the repository variables

Go to **GitHub → Settings → Secrets and variables → Actions → Variables**:

| Variable | Value |
| --- | --- |
| `SUPABASE_URL` | `https://<project-ref>.supabase.co` (Supabase → Project Settings → Data API) |
| `SUPABASE_PUBLISHABLE_KEY` | The publishable key (`sb_publishable_…`, Supabase → Project Settings → API Keys). It is meant to be public |
| `AI_ROUTE_STRATEGIC`, `AI_ROUTE_ECONOMY` | Optional. The default, `auto`, uses every AI key you added in step 3 (Anthropic, then Gemini, then Groq), and the simulation when there is none. Or name models yourself, e.g. `gemini:gemini-flash-latest,groq:openai/gpt-oss-120b` |
| `AI_FREE_TIER` | Optional; defaults to `true`, which records Gemini and Groq calls at no cost. Set `false`, and add prices in `MODEL_PRICES_JSON`, if you turn on paid billing for those keys |
| `MEMORY_EMBEDDINGS` | Optional; defaults to `local` (free, matches words). `gemini:gemini-embedding-001` matches meaning, with the Gemini key. See [MEMORY.md](MEMORY.md) |
| `RESEARCH_PROVIDERS` | Optional; defaults to all five: `hackernews,github,stackexchange,github_issues,npm` |
| `DATABASE_SCHEMA` | Optional; defaults to `acos` |

Leave `ACOS_URL` unset. Setting `SUPABASE_URL` is what switches on the Agents workflow and serverless mode for the
dashboard.

### 5. Let the dashboard wake the runner (recommended)

Without this, the runner starts only on its 20-minute schedule.

1. Create a **fine-grained personal access token** on GitHub (**Settings → Developer settings**):
   - Repository access: **only this repository**.
   - Permissions: **Actions: Read and write**. Nothing else.
2. Store it in Supabase Vault, in the SQL editor. It never leaves the database except in the call to GitHub:

```sql
select vault.create_secret('github_pat_paste-the-token-here', 'acos_dispatch_token');
```

To replace it later, for example when it expires:

```sql
select vault.update_secret((select id from vault.secrets where name = 'acos_dispatch_token'), 'github_pat_new-token');
```

This token is separate from the one you give the agents in the dashboard (step 8). It can only start workflows in
this repository.

### 6. Rebuild the website and run the agents once

1. **Actions → Pages → Run workflow.** This rebuilds the dashboard with the Supabase settings. Any push to `main`
   does the same.
2. **Actions → Agents → Run workflow.** This first run checks the secrets, connects to the database and brings the
   tables up to date.

If it fails at "Update the database", the `DATABASE_URL` is wrong. Check the user name (`acos_app.<project-ref>`),
the password and the pooler host.

### 7. Create your owner account

1. Open `https://<your-user>.github.io/<repository>/app/` and choose **Create an account**.
2. Confirm your email if your project asks for it.
   - The confirmation link opens the project's own Site URL (for example your portfolio). That's fine: come back to
     the dashboard and sign in.
   - Or skip the email: in **Supabase → Authentication → Users → Add user**, create the account with **Auto Confirm
     User** ticked.
3. Enter the registration code from step 3. The runner checks it and links your account; this takes up to a few
   minutes when the runner has to start. The code links one account: once it is linked, nobody else can claim it.

### 8. Use ACOS

Everything works as on a server:
- **Integrations:** connect GitHub. This is the token the coding agents use for product repositories; see
  [DEPLOY.md, step 4](DEPLOY.md#4-let-the-coding-agents-use-github) for its permissions.
- Then create a company, research, build, launch and ship.
- To sell, connect Stripe under **Integrations** too ([REVENUE.md](REVENUE.md)). Nothing else needs setting up: there
  is no webhook. Each run of the agents' workflow reads new payments from Stripe, so they appear within about 20
  minutes, or sooner when you press **Read now** on the Revenue page (which starts a run if none is going).

Landing pages and apps published from now on send their signups and counts to Supabase.

## Real AI for free

Two providers give a free API key without a card. Add either or both as repository secrets (step 3); with the default
`auto` routes the agents use them at once, from the next run.

| Provider | Where to get the key | Secret |
| --- | --- | --- |
| Google Gemini | [Google AI Studio](https://aistudio.google.com/apikey): sign in, **Create API key** | `GEMINI_API_KEY` |
| Groq | [GroqCloud console](https://console.groq.com/keys): sign up, **Create API Key** | `GROQ_API_KEY` |

With both, each request goes to Gemini first and to Groq when Gemini fails or is busy. The models are:

| Tier | Gemini | Groq |
| --- | --- | --- |
| Strategic (CEO, product, CTO) | `gemini-flash-latest` | `openai/gpt-oss-120b` |
| Economy (research, finance, engineering, growth, support) | `gemini-flash-lite-latest` | `openai/gpt-oss-20b` |

Before you rely on them:

- **Free tiers are small and change.** They allow a limited number of requests a minute and a day, which the providers
  set and change. When a provider answers "too many requests", ACOS waits a minute (`AI_RATE_LIMIT_WAIT_SECONDS`),
  tries once more, then moves to the next model in the route; if none can answer, the task is retried later. A full
  research cycle makes about 8 requests, a build more.
- **Read each provider's terms.** Free tiers may let the provider use what you send to improve its models. Don't put
  anything confidential in company objectives or notes.
- **Model names change.** If a run reports that a model was not found, set `AI_ROUTE_STRATEGIC` and
  `AI_ROUTE_ECONOMY` (step 4) to models the provider lists now, as `gemini:<model>` or `groq:<model>`.
- **Quality varies.** Free models are smaller than paid ones. The platform's checks still apply: every answer must
  match its schema, research must cite stored sources, and you approve merges, publishing and selling.
- **Cost tracking.** Calls are recorded with their tokens at a cost of 0 while `AI_FREE_TIER` is `true`. The company AI
  budget only limits paid models.

## Go-live checklist

Everything above, in order. Nothing to buy; each step is free.

1. Supabase SQL editor: the [setup SQL](#appendix-setup-sql) has been run (step 1), and `acos_app` has a password
   (step 2).
2. GitHub secrets: `DATABASE_URL`, `SECRETS_KEY`, `REGISTRATION_CODE`, plus `GEMINI_API_KEY` and/or `GROQ_API_KEY` for
   real AI (step 3).
3. GitHub variables: `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` (step 4).
4. Supabase Vault: `acos_dispatch_token`, so the dashboard can wake the runner (step 5, recommended).
5. Actions: run **Pages**, then **Agents**. The Agents run should end green, with "Update the database" and "Run the
   agents" passed (step 6).
6. Dashboard: create your account and enter the registration code (step 7). The banner at the top says
   "Simulation mode" until an AI key is in place.
7. Create a company and press **Start**. Research, decisions and the company's memory fill in over the next runs.

## Security

- **What the internet can reach:** the nine functions above.
  - Each one validates its input, checks the caller, and works inside row-level security.
  - The public ones are rate limited per visitor and per page, using a salted hash of the address; addresses are
    never stored.
  - Supabase's security advisor lists them under "security definer function executable", which is expected. The
    advisor also notes two helper functions in `acos` with an unpinned `search_path`. They are not reachable from the
    API and run only with ACOS's own path; pinning it would stop Postgres from inlining the row-level-security check.
- **`acos_app` is a plain role.**
  - It owns only the `acos` schema and the nine functions.
  - It can create functions in `public` (Supabase's API only exposes that schema), but has no rights on your other
    tables.
  - Row-level security applies to it.
- **Anyone can sign up to your Supabase project's Auth** if sign-ups are on (for example for your portfolio). Without
  the registration code such an account sees and changes nothing in ACOS. A linking attempt is limited to five per
  hour per account, and wakes the runner at most once every three minutes.
- **The runner's secrets** live in GitHub Actions secrets. The wake-up token lives in Supabase Vault.

## Moving to a server later

The database stays where it is. [VPS.md](VPS.md) sets up a server with one command and covers the switch:

- point the server at the same `DATABASE_URL`, with `DATABASE_SCHEMA=acos` and the same `SECRETS_KEY`;
- give your account a password with `python -m app.set_password <email>`;
- remove the `SUPABASE_URL` variable, which stops the Agents workflow and switches the dashboard back to server mode;
- set `ACOS_URL` and re-run the Pages workflow.

Landing pages already published keep sending signups to Supabase, which is the same database, so nothing is lost.

## Removing it

```sql
drop owned by acos_app;            -- the acos schema, its tables and the nine public functions
drop schema if exists acos_ops cascade;
delete from vault.secrets where name = 'acos_dispatch_token';
drop role acos_app;
```

## Appendix: setup SQL

Replace `<owner>/<repository>` with this repository, for example `octocat/autonomous-ai-company-platform`. Run it once,
as `postgres`.

```sql
begin;
-- ACOS's own login role: no superuser, no RLS bypass. Its password is set separately (step 2).
create role acos_app login nosuperuser nobypassrls nocreaterole nocreatedb noreplication;
grant acos_app to postgres with inherit false, set true;
create schema acos authorization acos_app;
-- The API functions live in public, the schema Supabase's API exposes; the tables stay in acos.
grant create on schema public to acos_app;

-- Waking the runner: a GitHub workflow_dispatch through pg_net, with a token kept in Vault (step 5).
create schema acos_ops;
revoke all on schema acos_ops from public;
create function acos_ops.dispatch() returns void
language plpgsql security definer set search_path = '' as $fn$
declare
  token text;
begin
  select decrypted_secret into token from vault.decrypted_secrets where name = 'acos_dispatch_token' limit 1;
  if token is null or token = '' then
    return;
  end if;
  perform net.http_post(
    url := 'https://api.github.com/repos/<owner>/<repository>/actions/workflows/agents.yml/dispatches',
    body := '{"ref": "main"}'::jsonb,
    headers := jsonb_build_object(
      'Authorization', 'Bearer ' || token,
      'Accept', 'application/vnd.github+json',
      'Content-Type', 'application/json',
      'User-Agent', 'acos-supabase',
      'X-GitHub-Api-Version', '2022-11-28'),
    timeout_milliseconds := 10000);
end
$fn$;
revoke all on function acos_ops.dispatch() from public, anon, authenticated, service_role;
grant usage on schema acos_ops to acos_app;
grant execute on function acos_ops.dispatch() to acos_app;
commit;
```

The `pg_net` and Supabase Vault extensions must be enabled; they are by default on current Supabase projects (check
under **Database → Extensions**). Without `acos_ops.dispatch()` everything still works, but the runner only starts on
its schedule.

## Trying it locally

`backend/tests/fake_supabase.py` stands in for Supabase's Auth and API on your machine, so you can run the whole flow
without an account:

1. Run the fake Supabase:

   ```bash
   DATABASE_URL=postgresql+asyncpg://acos:acos@localhost:5432/acos DATABASE_SCHEMA=acos uv run python -m tests.fake_supabase --port 8790 --key sb_publishable_local
   ```

2. Build the dashboard with `VITE_SUPABASE_URL=http://127.0.0.1:8790` and `VITE_SUPABASE_KEY=sb_publishable_local`.
3. Run `python -m app.serverless` with the same `DATABASE_URL` and `DATABASE_SCHEMA`, plus `SUPABASE_URL` and
   `SUPABASE_PUBLISHABLE_KEY`, whenever you want the agents to work.

Set `TEST_DATABASE_SCHEMA=acos` to run the test suite with the tables in their own schema, as on Supabase.
