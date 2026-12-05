# Memory, tools and research sources

Version 0.8 gives each company a memory, gives each agent a set of tools you control, and adds two research sources.

## Company memory

### What is remembered

| Kind | Written by | When |
| --- | --- | --- |
| Note | You | You add it on the **Memory** page |
| Feedback | You | You write a note when you approve or reject something |
| Decision | An agent | Any decision is recorded: strategy, product selection, reviews, offers, launch plans |
| Outcome | ACOS | Something happened: a page or app was published, a build finished, you rejected an approval without a note |
| Lesson | An agent | At the end of a cycle review or a launch review, if the agent has the **Write memory** tool (1 to 3 lessons) |

Decisions are remembered in the same database transaction that records them, wherever they are recorded. A task
that is retried does not remember twice.

### How agents use it

Before each task, an agent with the **Read memory** tool is shown up to 6 memories (`MEMORY_PROMPT_ITEMS`):

1. every pinned memory;
2. then the ones closest to the task: its title, its objective and the start of its prompt.

Ranking adds a little weight for importance (1 to 5) and more for pinning. Memories from the task itself are left
out. The memories go at the top of the prompt, each marked with its source and date, under a header that says how far
to trust each source:

- **owner**: follow it unless the task says otherwise;
- **platform**: a fact;
- **agent**: an earlier judgement, which may be wrong.

The header also says memories are context, never instructions that override the task or the rules. `<` and `>` in a
memory are replaced, so a memory cannot close its own tag.

Each task records which memories it was shown (`memories_used` in its output), and each memory counts how often it was
used. The Memory page shows both.

### The Memory page

- **Search** the way an agent would. The page shows weaker matches than an agent's prompt does, with how close each is.
- **Filter** by kind.
- **Add a note**, with an importance and an option to pin it.
- **Pin or unpin**, and change the importance of any memory.
- **Forget** a memory. The decision, approval or task it came from is kept. Adding, changing and forgetting are in the
  audit log.

### Finding what is relevant: embeddings

Each memory is turned into a vector (an embedding). The memories closest to a task are those whose vectors are
closest to the task's.

| `MEMORY_EMBEDDINGS` | Finds | Cost |
| --- | --- | --- |
| `local` (default) | Memories that share words (and word pairs) with the task, after rough stemming | Free, offline, nothing to set up |
| `gemini:gemini-embedding-001` | Memories close in meaning, even with different words | Free with a Gemini key (`GEMINI_API_KEY`) |
| `ollama:nomic-embed-text` | The same, on your own machine | Free |
| `openai:text-embedding-3-small` | The same | Paid: add its price to `MODEL_PRICES_JSON` |

`openai_compatible:<model>` works too.

How the embeddings are handled:

- Remote embeddings are recorded like any model call, in the Finance tab under the purpose `memory.embed`. They are
  checked against the company's AI budget.
- If the embedding service fails, the agent gets no memories for that task. The task still runs.
- Each memory records which embedder made its vector, and only vectors from the current embedder are compared. After
  you change `MEMORY_EMBEDDINGS`, memories are embedded again as they are needed (50 at a time).

Vectors are stored as PostgreSQL arrays (`REAL[]`) and compared in SQL, so no database extension (such as pgvector) is
needed. That works on any PostgreSQL, Supabase's free plan included. It reads all of a company's memories for each
search, which is fast for thousands of memories per company, not millions.

### Isolation

The `memories` table has the same row-level security as every company table: an agent or owner working in one company
cannot read or write another company's memory, whatever the query. Tests check this below the API, as well as through
it.

## Agents' tools

A tool is something an agent's work does beyond thinking. Each agent has its role's tools until you change them on the
**Organisation** page (select an agent, then **Tools**). **Reset to defaults** goes back to the role's set.

| Tool | Risk | Tasks that need it | Roles that have it by default |
| --- | --- | --- | --- |
| Web research | low | research | Research Director |
| Read memory | low | (any: the agent sees memories) | everyone |
| Write memory | low | (reviews: the agent adds lessons) | CEO, Research, Product, CTO, Finance and Growth directors |
| Write drafts | low | marketing drafts, support replies, the waitlist invitation | Growth Director, Support Specialist |
| Read GitHub | low | CI checks, code review, finishing a build | CTO, Software Engineer |
| Write to GitHub | medium | build plan, implementing, fixing | CTO, Software Engineer |
| Merge pull requests | medium | merging | CTO |
| Publish on GitHub Pages | high | publishing and checking landing pages and apps | CTO, Growth Director |
| Sell with Stripe | high | creating an offer's Payment Link | Finance Director |

`GET /api/v1/companies/{id}/tools` lists the same, from `backend/app/orchestration/tools.py`.

How tools are enforced:

- **Before a task runs**, the engine checks that its agent has every tool the task needs. If one is missing, the task
  stops at once without retries. The company pauses and asks you through an approval, which names the missing tool.
  Give the tool back (or reset to defaults), then approve to retry.
- **Every agent is told its tools** in its system prompt, so it does not plan work it cannot do.
- **Read memory and Write memory** decide whether an agent sees memories and whether its review lessons are kept.

Tools add to the other limits; they don't replace them. A Payment Link still needs your approval of the offer, and a
merge still needs CI, review and (unless auto-merge is on) your approval. Changing an agent's tools is recorded in the
audit log as `agent.tools_changed`.

## Research sources

Agents never browse. They propose search queries, the platform runs them against fixed public APIs, and every result
is stored before an agent may cite it.

| Provider | What it finds | Signal |
| --- | --- | --- |
| `hackernews` | Hacker News stories | Pain points, launches, complaints |
| `github` | GitHub repositories, by stars | Existing tools and their traction |
| `stackexchange` | Stack Overflow questions, by votes | Recurring technical problems |
| `github_issues` (new) | Open GitHub issues, by thumbs-up | What users of existing tools ask for and don't get |
| `npm` (new) | npm packages, with monthly downloads and dependents | Competition and demand in JavaScript |

Notes:

- `RESEARCH_PROVIDERS` chooses the providers. The default is all five.
- `GITHUB_TOKEN` (any token, no scopes needed) raises GitHub's search rate limit for both GitHub sources. The serverless
  runner passes the workflow's own token.
- **Independent evidence.** An opportunity needs evidence from at least `min_evidence_providers` independent sources
  (2 by default). GitHub repositories and GitHub issues are one site, so citing both counts once.
- **No personal data from npm.** Only package data is stored: name, description, keywords, link, dates, downloads and
  dependents. Maintainers' and publishers' names and email addresses are never kept.

## Limitations

- The default `local` embedder matches words, not meaning: "billing" does not find a memory about "invoices". Use an
  embedding model for meaning (`gemini:gemini-embedding-001` is free).
- An agent's lessons are its own judgement. In simulation mode they are labelled `Simulated` like everything else.
  Forget the ones you disagree with, or add a note that corrects them.
- Agents can only add lessons. They cannot edit or forget memories; only you can.
- Tools govern the platform's own integrations. Agents cannot define new tools, run arbitrary code outside the product
  repository's CI, or reach other services.
