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
 GitHub Actions "Agents" workflow ──► Supabase Edge Function acos-runner-credentials
   (GitHub identity token)               checks the token, returns the runner's secrets from Vault
        │
        └──► the same database (acos schema, as the acos_app role)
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
  - Without the wake-up token from step 5, the runner only starts on its schedule. GitHub runs scheduled workflows
    when it has capacity, so the gap can be hours rather than 20 minutes.
  - **The agents stay awake while your dashboard is open** (in a visible tab). The dashboard checks on them every 8
    to 30 seconds, and a run doesn't end while it does: when its 20 minutes are up, it starts the next run itself,
    with the workflow's own token. So after one start, whether by the wake-up token, the schedule or **Run workflow**
    on GitHub, changes keep being picked up in seconds until you close the tab or switch away from it for about a
    minute and a half. `RUNNER_OWNER_SECONDS` in the workflow sets that time; `0` turns this off.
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

### 2. Keep the runner's secrets in Supabase Vault

The runner needs a database password, an encryption key and a registration code. Generate them inside the database,
so they never pass through your clipboard. Run this once in the SQL editor:

```sql
do $$
declare
  pw   text := encode(extensions.gen_random_bytes(24), 'hex');
  code text := encode(extensions.gen_random_bytes(12), 'hex');
begin
  execute format('alter role acos_app with password %L', pw);
  if exists (select 1 from vault.secrets where name = 'acos_app_password') then
    perform vault.update_secret((select id from vault.secrets where name = 'acos_app_password'), pw);
  else
    perform vault.create_secret(pw, 'acos_app_password');
  end if;
  if not exists (select 1 from vault.secrets where name = 'acos_secrets_key') then
    perform vault.create_secret(encode(extensions.gen_random_bytes(32), 'hex'), 'acos_secrets_key');
  end if;
  if not exists (select 1 from vault.secrets where name = 'acos_registration_code') then
    perform vault.create_secret(code, 'acos_registration_code');
  end if;
  -- Who may fetch them: this repository's Agents workflow, on main. Use your own repository id and path.
  if not exists (select 1 from vault.secrets where name = 'acos_runner_repository_id') then
    perform vault.create_secret('<repository-id>', 'acos_runner_repository_id');
    perform vault.create_secret('<owner>/<repository>/.github/workflows/agents.yml@refs/heads/main',
                                'acos_runner_workflow_ref');
  end if;
end $$;
```

The repository id is a number: `gh api repos/<owner>/<repository> --jq .id`, or open
`https://api.github.com/repos/<owner>/<repository>` and look for `"id"`. The id stays the same if the repository is
renamed; a fork has its own.

| Vault entry | What it is |
| --- | --- |
| `acos_app_password` | The `acos_app` role's password |
| `acos_secrets_key` | Encrypts the GitHub token and the Stripe key you connect in the dashboard. Never change it once used: you would have to reconnect them |
| `acos_registration_code` | You type it once in the dashboard to link your account (step 7) |
| `acos_runner_repository_id`, `acos_runner_workflow_ref` | Which workflow may fetch the entries above |
| `acos_gemini_api_key`, `acos_groq_api_key`, `acos_anthropic_api_key`, `acos_openai_api_key` | Optional AI keys. See [Real AI for free](#real-ai-for-free) and [Use Claude](#use-claude) |

To read one, for example the registration code:

```sql
select decrypted_secret from vault.decrypted_secrets where name = 'acos_registration_code';
```

### 3. Deploy the credentials function

The `acos-runner-credentials` Supabase Edge Function hands the runner its secrets
(`supabase/functions/acos-runner-credentials/index.ts`). How it decides who gets them:

1. Each run of the Agents workflow asks GitHub for an OpenID Connect token. GitHub signs it, and it says which
   repository, workflow file, branch and event the job runs for.
2. The function checks GitHub's signature and the token's audience (`acos-runner`).
3. It compares the repository, workflow and branch with the `acos_runner_*` entries in Vault. A fork, a pull request,
   another workflow or another branch gets nothing.
4. It returns the secrets from Vault. The runner masks them in the log before printing anything.

Deploy it with JWT verification off, because the GitHub token is its authentication:

```bash
supabase functions deploy acos-runner-credentials --no-verify-jwt --project-ref <project-ref>
```

Or, in the dashboard: **Edge Functions → Deploy a new function → Via editor**, name it `acos-runner-credentials`,
paste `index.ts`, and turn off **Verify JWT** in its settings.

### 4. Point the repository at your project

Edit `.github/acos-serverless.json`. Nothing in it is secret:

| Field | Value |
| --- | --- |
| `repository` | `<owner>/<repository>`. In a fork the file is ignored until you change this |
| `supabase_url` | `https://<project-ref>.supabase.co` (Supabase → Project Settings → Data API) |
| `supabase_publishable_key` | The publishable key (`sb_publishable_…`, Supabase → Project Settings → API Keys). It is meant to be public |
| `credentials_function` | `acos-runner-credentials` |
| `database_role` | `acos_app` |
| `database_hosts` | Your project's **session pooler** host from **Supabase → Connect** (port 5432), e.g. `aws-0-eu-west-2.pooler.supabase.com`. The runner tries each in turn. Not the direct host: it needs IPv6, which GitHub's runners don't have |

Pushing it to `main` rebuilds the dashboard in serverless mode and starts the Agents workflow, which creates the
tables.

Optional repository **variables** (GitHub → Settings → Secrets and variables → Actions → Variables):

| Variable | Value |
| --- | --- |
| `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY` | Override the file |
| `AI_ROUTE_STRATEGIC`, `AI_ROUTE_ECONOMY` | The default, `auto`, uses every AI key you added (Anthropic, then Gemini, then Groq), and the simulation when there is none. Or name models yourself, e.g. `gemini:gemini-flash-latest,groq:openai/gpt-oss-120b` |
| `AI_FREE_TIER` | Defaults to `true`, which records Gemini and Groq calls at no cost. Set `false`, and add prices in `MODEL_PRICES_JSON`, if you turn on paid billing for those keys |
| `MEMORY_EMBEDDINGS` | Defaults to `local` (free, matches words). `gemini:gemini-embedding-001` matches meaning, with the Gemini key. See [MEMORY.md](MEMORY.md) |
| `RESEARCH_PROVIDERS` | Defaults to all five: `hackernews,github,stackexchange,github_issues,npm` |
| `DATABASE_SCHEMA` | Defaults to `acos` |

Leave `ACOS_URL` unset: it would switch the dashboard to server mode.

#### Or: repository secrets instead of Vault

If you prefer GitHub secrets, add `DATABASE_URL`, `SECRETS_KEY` and `REGISTRATION_CODE` (and any of
`GEMINI_API_KEY`, `GROQ_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`) under **Secrets**. When all three are set,
the runner uses them and never calls the credentials function. `DATABASE_URL` is the session pooler string with the
user changed to `acos_app.<project-ref>`:

```
postgresql://acos_app.<project-ref>:<password>@aws-<n>-<region>.pooler.supabase.com:5432/postgres?sslmode=require
```

### 5. Let the dashboard wake the runner (recommended)

Without this, the runner starts only on its schedule. GitHub runs scheduled workflows when it has capacity, which in
practice can mean hours between runs, so set this up.

1. Create a **fine-grained personal access token** on GitHub (**Settings → Developer settings**):
   - Repository access: **only this repository**.
   - Permissions: **Actions: Read and write**. Nothing else.
2. Store it in Supabase Vault, in the SQL editor. It never leaves the database except in the call to GitHub:

```sql
select vault.create_secret('github_pat_paste-the-token-here', 'acos_dispatch_token');
```

Check that it worked: `select updated_at from vault.secrets where name = 'acos_dispatch_token';` shows the time you
ran it.

**To replace it later** (it expired, or you regenerated it), paste the new token on the dashboard's **Integrations**
page under **Wake-up token** and press **Save and test**: the card shows GitHub's answer within seconds, and a working
token starts the agents. This needs `acos_ops.set_dispatch_token()` from the appendix's setup SQL; on an older setup,
run its second part again first. Or, in the SQL editor:

```sql
select vault.update_secret((select id from vault.secrets where name = 'acos_dispatch_token'), 'github_pat_new-token');
```

This token is separate from the one you give the agents in the dashboard (step 8). It can only start workflows in
this repository. Regenerating it on GitHub gives it a new value and stops the old one at once: paste the new value
under **Wake-up token**, not on the GitHub card, which holds the agents' token. When GitHub
rejects it, the dashboard's sidebar says so under the agents' status, and its **Run now** button opens the
workflow's page on GitHub, where **Run workflow** starts the agents by hand. Once they are running they stay awake
while the dashboard is open (see "What to expect"); otherwise they start only on GitHub's schedule.

If the sidebar says GitHub won't let the token start the agents (GitHub answers 403, "Resource not accessible by
personal access token"), the token lacks a permission: on GitHub open that token (it is listed with its expiry
date), check that **Repository access** includes this repository and **Actions** is **Read and write**, and save.
Permission changes apply at once, and the token itself doesn't change, so Vault needs no update. Editing a different
token (such as the one you gave the agents in step 8) has no effect here.

### 6. Rebuild the website and run the agents once

1. **Actions → Pages → Run workflow.** This rebuilds the dashboard with the Supabase settings. Any push to `main`
   does the same.
2. **Actions → Agents → Run workflow.** This first run fetches its credentials, connects to the database and brings
   the tables up to date. A push of `.github/acos-serverless.json` does both by itself.

If it fails:
- at **Get the runner's credentials**, the message says why. A refusal (403) means the `acos_runner_*` entries in
  Vault don't match this repository and workflow; the function's logs in Supabase say which part. "Could not connect
  to the database" lists each pooler host it tried: "Tenant or user not found" means a wrong host, "password
  authentication failed" means `acos_app_password` is not the role's password (run step 2 again).
- at **Update the database**, the database was reached but the tables could not be updated; the error is in the log.

### 7. Create your owner account

1. Open `https://<your-user>.github.io/<repository>/app/` and choose **Create an account**.
2. Confirm your email if your project asks for it.
   - Supabase's emails link back to the dashboard when **Authentication → URL Configuration → Redirect URLs** lists
     its address (`https://<your-user>.github.io/<repository>/app/`). Otherwise they open the project's Site URL,
     which may be another app on the same project: add the address there.
   - Or skip the email: in **Supabase → Authentication → Users → Add user**, create the account with **Auto Confirm
     User** ticked.
3. Enter the registration code (Vault: `acos_registration_code`, step 2). The runner checks it and links your account; this takes up to a few
   minutes when the runner has to start. The code links one account: once it is linked, nobody else can claim it.

**Forgot your password?** Use **Forgot password?** on the dashboard's sign-in page. Its link brings you back to the
dashboard to choose a new one. (A password reset sent from Supabase's own dashboard goes to the project's Site URL
instead.) Supabase's built-in email service sends only a few emails an hour; each link works once.

**Deleted your Supabase account?** Create a new one with the same email and enter the registration code again. The
runner moves your ACOS account, with its companies, to the new sign-in, but only once the old one no longer exists
(it asks `acos_ops.auth_user_exists()`, in the appendix's setup SQL): nobody can take over a sign-in that still works.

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

Two providers give a free API key without a card. Add either or both to Supabase Vault; with the default `auto`
routes the agents use them from the next run.

| Provider | Where to get the key | Vault entry (or repository secret) |
| --- | --- | --- |
| Google Gemini | [Google AI Studio](https://aistudio.google.com/apikey): sign in, **Create API key** | `acos_gemini_api_key` (`GEMINI_API_KEY`) |
| Groq | [GroqCloud console](https://console.groq.com/keys): sign up, **Create API Key** | `acos_groq_api_key` (`GROQ_API_KEY`) |

In the SQL editor, with your key between the first quotes:

```sql
select vault.create_secret('paste-your-gemini-key', 'acos_gemini_api_key');
```

To replace a key later:

```sql
select vault.update_secret((select id from vault.secrets where name = 'acos_gemini_api_key'), 'new-key');
```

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

## Use Claude

Claude is Anthropic's paid model and the agents' first choice when its key is set. With the default `auto` routes,
every request goes to Claude first and to Gemini or Groq (if their keys are set) only when Claude can't answer:

| Tier | Claude | Price per million tokens (input / output) |
| --- | --- | --- |
| Strategic (CEO, product, CTO, coding agents) | `claude-opus-5-5` | $4 / $20 |
| Economy (research, finance, engineering, growth, support) | `claude-haiku-5-5` | $0.10 / $0.50 |

1. Sign in to the [Claude Console](https://platform.claude.com/), add credit under **Billing**, then open
   **API keys** and **Create key**. Copy the key (it starts with `sk-ant-`); the Console shows it once.
2. In the Supabase SQL editor, with your key between the first quotes:

   ```sql
   select vault.create_secret('sk-ant-paste-your-key', 'acos_anthropic_api_key');
   ```

   The secret comes first and the name second, exactly `acos_anthropic_api_key`. To replace it later:

   ```sql
   select vault.update_secret((select id from vault.secrets where name = 'acos_anthropic_api_key'), 'sk-ant-new-key');
   ```

3. The next run uses Claude. Each call and its cost appear on the company's **Finance** page.

What it costs, and how ACOS keeps it in check:

- **The company AI budget is a hard limit** (set when you create the company; £5 by default). Before each call the
  gateway prices the most it could cost and refuses it if that would pass the budget. When the budget runs out the
  company pauses and asks you for a budget increase, which you approve or reject under **Approvals**.
- **Claude thinks before it answers.** Its thinking is billed as output. ACOS gives it room to think on top of each
  answer's budget (more at higher effort), and counts a reply that still stops short, or that Claude declines, at its
  real cost.
- **Expect pence for research and pounds for builds.** Research mostly runs on Haiku. The CEO, product, CTO and
  coding agents run on Opus; a build writes code in several large steps. Watch the first cycle's spend on the
  Finance page before raising the budget.
- **Choose models per company** under the company's **Settings → AI model routes**, for example
  `anthropic:claude-haiku-5-5` for both tiers to keep costs low.
- **If Claude declines a request,** Opus asks Anthropic's recommended fallback model to answer instead, inside the
  same call. Haiku has no such fallback; the request moves to the next model in the route.

## Go-live checklist

Everything above, in order. Nothing to buy; each step is free.

1. Supabase SQL editor: the [setup SQL](#appendix-setup-sql) has been run (step 1), and the runner's secrets are in
   Vault (step 2).
2. Supabase: the `acos-runner-credentials` function is deployed with JWT verification off (step 3).
3. `.github/acos-serverless.json` names your project and pooler host, and is pushed to `main` (step 4).
4. Supabase Vault: `acos_dispatch_token`, so the dashboard can wake the runner (step 5, recommended).
5. Actions: **Pages** and **Agents** ran green; the Agents run shows "Get the runner's credentials", "Update the
   database" and "Run the agents" passed (step 6).
6. Dashboard: create your account and enter the registration code (step 7). The banner at the top says
   "Simulation mode" until an AI key is in place.
7. Optional: a free Gemini or Groq key in Vault for real AI ([Real AI for free](#real-ai-for-free)), or a
   Claude key ([Use Claude](#use-claude)).
8. Create a company and press **Start**. Research, decisions and the company's memory fill in over the next runs.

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
- **The runner's secrets** live in Supabase Vault (or GitHub secrets, if you chose those).
  - Only the credentials function reads them, and it answers only a token that GitHub signed for this repository's
    Agents workflow on `main`. Forks, pull requests and other workflows can't get one; neither can anyone who can only
    read the repository.
  - Anyone who can push to `main` can change the workflow, and so could get the secrets. That was already true with
    GitHub secrets.
  - The runner masks every secret in the job's log before it prints anything.
- **The wake-up token** lives in Supabase Vault and can only start workflows in this repository.

## Moving to a server later

The database stays where it is. [VPS.md](VPS.md) sets up a server with one command and covers the switch:

- point the server at the same `DATABASE_URL`, with `DATABASE_SCHEMA=acos` and the same `SECRETS_KEY`;
- give your account a password with `python -m app.set_password <email>`;
- the server needs `DATABASE_URL`, `SECRETS_KEY` and `REGISTRATION_CODE` itself: read them from Vault (step 2);
- empty `supabase_url` in `.github/acos-serverless.json` (and remove the `SUPABASE_URL` variable if you set it), which
  stops the Agents workflow and switches the dashboard back to server mode;
- set `ACOS_URL` and re-run the Pages workflow.

Landing pages already published keep sending signups to Supabase, which is the same database, so nothing is lost.

## Removing it

```sql
drop owned by acos_app;            -- the acos schema, its tables and the ten public functions
drop schema if exists acos_ops cascade;
delete from vault.secrets where name like 'acos\_%';  -- the runner's secrets and the wake-up token
drop role acos_app;
```

Then delete the `acos-runner-credentials` function under **Edge Functions**.

## Appendix: setup SQL

Run it as `postgres`, in two parts. First ACOS's role and schema, once:

```sql
begin;
-- ACOS's own login role: no superuser, no RLS bypass. Its password is set separately (step 2).
create role acos_app login nosuperuser nobypassrls nocreaterole nocreatedb noreplication;
grant acos_app to postgres with inherit false, set true;
create schema acos authorization acos_app;
-- The API functions live in public, the schema Supabase's API exposes; the tables stay in acos.
grant create on schema public to acos_app;
commit;
```

Then the functions that wake the runner and check sign-ins. Waking the runner is a GitHub workflow_dispatch
through pg_net, with the token kept in Vault (step 5). It also notes the request, so the dashboard can show GitHub's answer: when the token has expired or been
revoked, the dashboard says so instead of waiting. Replace `<owner>/<repository>` with this repository, for example
`octocat/autonomous-ai-company-platform`. This part is safe to run again, for example to update an older setup.

```sql
begin;
create schema if not exists acos_ops;
revoke all on schema acos_ops from public;
-- The latest wake-up call (one row), for acos_ops.wake_status().
create table if not exists acos_ops.last_dispatch (
  id boolean primary key default true check (id),
  request_id bigint not null,
  at timestamptz not null default now());
revoke all on acos_ops.last_dispatch from public, anon, authenticated, service_role;

create or replace function acos_ops.dispatch() returns void
language plpgsql security definer set search_path = '' as $fn$
declare
  token text;
  request bigint;
begin
  select decrypted_secret into token from vault.decrypted_secrets where name = 'acos_dispatch_token' limit 1;
  if token is null or token = '' then
    return;
  end if;
  request := net.http_post(
    url := 'https://api.github.com/repos/<owner>/<repository>/actions/workflows/agents.yml/dispatches',
    body := '{"ref": "main"}'::jsonb,
    headers := jsonb_build_object(
      'Authorization', 'Bearer ' || token,
      'Accept', 'application/vnd.github+json',
      'Content-Type', 'application/json',
      'User-Agent', 'acos-supabase',
      'X-GitHub-Api-Version', '2022-11-28'),
    timeout_milliseconds := 10000);
  insert into acos_ops.last_dispatch (id, request_id, at) values (true, request, now())
    on conflict (id) do update set request_id = excluded.request_id, at = excluded.at;
end
$fn$;

-- Whether a wake-up token is set, and GitHub's answer to the latest wake-up (pg_net keeps answers for 6 hours).
create or replace function acos_ops.wake_status() returns jsonb
language sql stable security definer set search_path = '' as $fn$
  select jsonb_build_object(
    'token', exists (select from vault.decrypted_secrets
                     where name = 'acos_dispatch_token' and coalesce(decrypted_secret, '') <> ''),
    'at', d.at,
    'status', r.status_code,
    'error', left(r.error_msg, 200))
  from (select) as one
  left join acos_ops.last_dispatch d on true
  left join net._http_response r on r.id = d.request_id
$fn$;

-- Replace the wake-up token: the dashboard's Integrations page calls this for a linked owner (only the database
-- owner can write to Vault).
create or replace function acos_ops.set_dispatch_token(token text) returns void
language plpgsql security definer set search_path = '' as $fn$
declare
  secret uuid;
begin
  if token is null or token !~ '^(github_pat_[A-Za-z0-9_]{20,255}|ghp_[A-Za-z0-9]{20,255})$' then
    raise exception 'not a GitHub personal access token' using errcode = '22023';
  end if;
  select id into secret from vault.secrets where name = 'acos_dispatch_token' limit 1;
  if secret is null then
    perform vault.create_secret(token, 'acos_dispatch_token', 'Starts the ACOS Agents workflow');
  else
    perform vault.update_secret(secret, token);
  end if;
end
$fn$;

-- Whether a Supabase Auth account still exists: an owner who deleted theirs can link a new one (step 7).
create or replace function acos_ops.auth_user_exists(uuid) returns boolean
language sql stable security definer set search_path = '' as $fn$
  select exists (select from auth.users where id = $1)
$fn$;

revoke all on function acos_ops.dispatch(), acos_ops.wake_status(), acos_ops.auth_user_exists(uuid),
  acos_ops.set_dispatch_token(text) from public, anon, authenticated, service_role;
grant usage on schema acos_ops to acos_app;
grant execute on function acos_ops.dispatch(), acos_ops.wake_status(), acos_ops.auth_user_exists(uuid),
  acos_ops.set_dispatch_token(text) to acos_app;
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
