"""Initial ACOS schema with tenant isolation (row-level security) and an append-only audit log.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-03
"""

from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

# Tables that belong to exactly one company. Each gets FORCE ROW LEVEL SECURITY and the
# tenant_isolation policy below.
TENANT_TABLES = [
    "departments",
    "agents",
    "tasks",
    "agent_messages",
    "research_sources",
    "opportunities",
    "decisions",
    "products",
    "approvals",
    "model_usage",
]

SCHEMA_SQL = r"""
CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role VARCHAR(30) NOT NULL DEFAULT 'owner',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE companies (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID NOT NULL REFERENCES users(id),
    name VARCHAR(255) NOT NULL,
    slug VARCHAR(100) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    objective TEXT NOT NULL DEFAULT '',
    industry VARCHAR(100) NOT NULL DEFAULT 'information_technology',
    status VARCHAR(30) NOT NULL DEFAULT 'idle' CHECK (status IN ('idle', 'running', 'paused')),
    pause_reason VARCHAR(50),
    stage VARCHAR(40) NOT NULL DEFAULT 'founding',
    autonomy_level VARCHAR(30) NOT NULL DEFAULT 'bounded',
    ai_budget_limit NUMERIC(12, 4) NOT NULL CHECK (ai_budget_limit >= 0),
    ai_spend NUMERIC(12, 6) NOT NULL DEFAULT 0 CHECK (ai_spend >= 0),
    currency CHAR(3) NOT NULL DEFAULT 'GBP',
    settings JSONB NOT NULL DEFAULT '{}',
    current_cycle_id UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (owner_id, slug)
);

CREATE TABLE departments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id),
    key VARCHAR(50) NOT NULL,
    name VARCHAR(100) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (company_id, key),
    UNIQUE (company_id, id)
);

CREATE TABLE agents (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id),
    department_id UUID,
    manager_id UUID,
    name VARCHAR(100) NOT NULL,
    role VARCHAR(60) NOT NULL,
    title VARCHAR(120) NOT NULL,
    level VARCHAR(20) NOT NULL DEFAULT 'specialist' CHECK (level IN ('executive', 'director', 'specialist')),
    model_tier VARCHAR(20) NOT NULL DEFAULT 'economy' CHECK (model_tier IN ('strategic', 'economy')),
    model_route VARCHAR(300),
    system_prompt TEXT NOT NULL DEFAULT '',
    responsibilities JSONB NOT NULL DEFAULT '[]',
    status VARCHAR(30) NOT NULL DEFAULT 'idle' CHECK (status IN ('idle', 'working', 'disabled')),
    max_tokens_per_task INTEGER NOT NULL DEFAULT 200000 CHECK (max_tokens_per_task > 0),
    tasks_completed INTEGER NOT NULL DEFAULT 0,
    tasks_failed INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_active_at TIMESTAMPTZ,
    UNIQUE (company_id, id),
    -- Composite keys: an agent's department and manager must belong to the same company.
    FOREIGN KEY (company_id, department_id) REFERENCES departments (company_id, id),
    FOREIGN KEY (company_id, manager_id) REFERENCES agents (company_id, id)
);

CREATE TABLE tasks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id),
    cycle_id UUID,
    parent_task_id UUID,
    assigned_agent_id UUID,
    created_by_agent_id UUID,
    created_by_user_id UUID REFERENCES users(id),
    kind VARCHAR(60) NOT NULL,
    title VARCHAR(255) NOT NULL,
    objective TEXT NOT NULL DEFAULT '',
    acceptance_criteria JSONB NOT NULL DEFAULT '[]',
    priority INTEGER NOT NULL DEFAULT 50,
    status VARCHAR(30) NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'blocked', 'cancelled')),
    depth INTEGER NOT NULL DEFAULT 0 CHECK (depth >= 0),
    input JSONB NOT NULL DEFAULT '{}',
    output JSONB NOT NULL DEFAULT '{}',
    error TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3 CHECK (max_attempts > 0),
    run_after TIMESTAMPTZ NOT NULL DEFAULT now(),
    locked_by VARCHAR(100),
    locked_at TIMESTAMPTZ,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (company_id, id),
    FOREIGN KEY (company_id, parent_task_id) REFERENCES tasks (company_id, id),
    FOREIGN KEY (company_id, assigned_agent_id) REFERENCES agents (company_id, id),
    FOREIGN KEY (company_id, created_by_agent_id) REFERENCES agents (company_id, id)
);

CREATE TABLE agent_messages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id),
    task_id UUID,
    sender_agent_id UUID,
    recipient_agent_id UUID,
    message_type VARCHAR(40) NOT NULL CHECK (message_type IN (
        'task_assignment', 'task_update', 'research_result', 'decision_proposal',
        'decision_approved', 'decision_rejected', 'escalation', 'error_report', 'completion_report')),
    priority VARCHAR(20) NOT NULL DEFAULT 'normal',
    payload JSONB NOT NULL DEFAULT '{}',
    requires_response BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (company_id, task_id) REFERENCES tasks (company_id, id),
    FOREIGN KEY (company_id, sender_agent_id) REFERENCES agents (company_id, id),
    FOREIGN KEY (company_id, recipient_agent_id) REFERENCES agents (company_id, id)
);

CREATE TABLE research_sources (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id),
    task_id UUID,
    provider VARCHAR(40) NOT NULL,
    query TEXT NOT NULL,
    url TEXT NOT NULL,
    title TEXT NOT NULL,
    snippet TEXT NOT NULL DEFAULT '',
    metrics JSONB NOT NULL DEFAULT '{}',
    published_at TIMESTAMPTZ,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (company_id, id),
    UNIQUE (company_id, provider, url),
    FOREIGN KEY (company_id, task_id) REFERENCES tasks (company_id, id)
);

CREATE TABLE opportunities (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id),
    task_id UUID,
    research_round INTEGER NOT NULL DEFAULT 1,
    title VARCHAR(255) NOT NULL,
    category VARCHAR(100) NOT NULL DEFAULT '',
    problem TEXT NOT NULL DEFAULT '',
    target_customer TEXT NOT NULL DEFAULT '',
    proposed_solution TEXT NOT NULL DEFAULT '',
    mvp_description TEXT NOT NULL DEFAULT '',
    mvp_feasible BOOLEAN NOT NULL DEFAULT FALSE,
    ratings JSONB NOT NULL DEFAULT '{}',
    score NUMERIC(5, 2) NOT NULL DEFAULT 0 CHECK (score >= 0 AND score <= 100),
    evidence JSONB NOT NULL DEFAULT '[]',
    verified_source_count INTEGER NOT NULL DEFAULT 0,
    distinct_providers INTEGER NOT NULL DEFAULT 0,
    critical_risks JSONB NOT NULL DEFAULT '[]',
    assumptions JSONB NOT NULL DEFAULT '[]',
    uncertainty TEXT NOT NULL DEFAULT '',
    qualifies BOOLEAN NOT NULL DEFAULT FALSE,
    disqualification_reasons JSONB NOT NULL DEFAULT '[]',
    status VARCHAR(30) NOT NULL DEFAULT 'candidate' CHECK (status IN ('candidate', 'selected', 'rejected')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (company_id, id),
    FOREIGN KEY (company_id, task_id) REFERENCES tasks (company_id, id)
);

CREATE TABLE decisions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id),
    agent_id UUID,
    task_id UUID,
    decision_type VARCHAR(50) NOT NULL,
    title VARCHAR(255) NOT NULL,
    rationale TEXT NOT NULL DEFAULT '',
    decision JSONB NOT NULL DEFAULT '{}',
    evidence JSONB NOT NULL DEFAULT '[]',
    risk_level VARCHAR(20) NOT NULL DEFAULT 'low',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (company_id, agent_id) REFERENCES agents (company_id, id),
    FOREIGN KEY (company_id, task_id) REFERENCES tasks (company_id, id)
);

CREATE TABLE products (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id),
    opportunity_id UUID,
    name VARCHAR(255) NOT NULL,
    tagline TEXT NOT NULL DEFAULT '',
    status VARCHAR(40) NOT NULL DEFAULT 'specification',
    spec JSONB NOT NULL DEFAULT '{}',
    architecture JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (company_id, opportunity_id) REFERENCES opportunities (company_id, id)
);

CREATE TABLE approvals (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id),
    requested_by_agent_id UUID,
    task_id UUID,
    action_type VARCHAR(60) NOT NULL,
    title VARCHAR(255) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    action_payload JSONB NOT NULL DEFAULT '{}',
    status VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
    resolved_by UUID REFERENCES users(id),
    resolution_note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at TIMESTAMPTZ,
    FOREIGN KEY (company_id, requested_by_agent_id) REFERENCES agents (company_id, id),
    FOREIGN KEY (company_id, task_id) REFERENCES tasks (company_id, id)
);

CREATE TABLE model_usage (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id),
    agent_id UUID,
    task_id UUID,
    purpose VARCHAR(80) NOT NULL DEFAULT '',
    provider VARCHAR(50) NOT NULL,
    model VARCHAR(150) NOT NULL,
    input_tokens BIGINT NOT NULL DEFAULT 0,
    output_tokens BIGINT NOT NULL DEFAULT 0,
    cost NUMERIC(12, 6) NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    success BOOLEAN NOT NULL DEFAULT TRUE,
    error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (company_id, agent_id) REFERENCES agents (company_id, id),
    FOREIGN KEY (company_id, task_id) REFERENCES tasks (company_id, id)
);

CREATE TABLE audit_logs (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    company_id UUID REFERENCES companies(id),
    actor_type VARCHAR(20) NOT NULL CHECK (actor_type IN ('user', 'agent', 'system')),
    actor_id UUID,
    actor_name VARCHAR(120) NOT NULL DEFAULT '',
    action VARCHAR(120) NOT NULL,
    resource_type VARCHAR(60),
    resource_id VARCHAR(60),
    summary TEXT NOT NULL DEFAULT '',
    metadata JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE worker_heartbeats (
    worker_id VARCHAR(100) PRIMARY KEY,
    last_seen TIMESTAMPTZ NOT NULL DEFAULT now(),
    current_task_id UUID,
    processed_count INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX idx_companies_owner ON companies (owner_id);
CREATE INDEX idx_agents_company ON agents (company_id);
CREATE INDEX idx_tasks_claim ON tasks (status, run_after, priority DESC) WHERE status = 'queued';
CREATE INDEX idx_tasks_company_status ON tasks (company_id, status);
CREATE INDEX idx_tasks_cycle ON tasks (cycle_id);
CREATE INDEX idx_messages_company ON agent_messages (company_id, created_at DESC);
CREATE INDEX idx_sources_company ON research_sources (company_id, fetched_at DESC);
CREATE INDEX idx_opportunities_company ON opportunities (company_id, score DESC);
CREATE INDEX idx_decisions_company ON decisions (company_id, created_at DESC);
CREATE INDEX idx_approvals_company_status ON approvals (company_id, status);
CREATE INDEX idx_usage_company ON model_usage (company_id, created_at DESC);
CREATE INDEX idx_audit_company ON audit_logs (company_id, id);

-- ---------------------------------------------------------------------------
-- Tenant isolation
-- ---------------------------------------------------------------------------
-- The application sets three transaction-local settings on every transaction:
--   app.user_id     the authenticated owner (API requests)
--   app.company_id  the company currently in scope (company routes, worker tasks)
--   app.system      'on' only for the worker's cross-company queue claim
-- A row of a tenant table is visible when its company is the company in scope, or, when no
-- company is in scope, when the company belongs to the current user.
CREATE FUNCTION acos_company_visible(cid UUID) RETURNS BOOLEAN
LANGUAGE sql STABLE AS $$
    SELECT
        coalesce(current_setting('app.system', true), '') = 'on'
        OR cid = NULLIF(current_setting('app.company_id', true), '')::uuid
        OR (
            NULLIF(current_setting('app.company_id', true), '') IS NULL
            AND EXISTS (
                SELECT 1 FROM companies c
                WHERE c.id = cid
                  AND c.owner_id = NULLIF(current_setting('app.user_id', true), '')::uuid
            )
        )
$$;

ALTER TABLE companies ENABLE ROW LEVEL SECURITY;
ALTER TABLE companies FORCE ROW LEVEL SECURITY;
CREATE POLICY company_access ON companies
    USING (
        coalesce(current_setting('app.system', true), '') = 'on'
        OR owner_id = NULLIF(current_setting('app.user_id', true), '')::uuid
        OR id = NULLIF(current_setting('app.company_id', true), '')::uuid
    )
    WITH CHECK (
        coalesce(current_setting('app.system', true), '') = 'on'
        OR owner_id = NULLIF(current_setting('app.user_id', true), '')::uuid
        OR id = NULLIF(current_setting('app.company_id', true), '')::uuid
    );

ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_logs FORCE ROW LEVEL SECURITY;
CREATE POLICY audit_access ON audit_logs
    USING (
        CASE WHEN company_id IS NULL THEN
            coalesce(current_setting('app.system', true), '') = 'on'
            OR actor_id = NULLIF(current_setting('app.user_id', true), '')::uuid
        ELSE acos_company_visible(company_id) END
    )
    WITH CHECK (
        CASE WHEN company_id IS NULL THEN
            coalesce(current_setting('app.system', true), '') = 'on'
            OR actor_id = NULLIF(current_setting('app.user_id', true), '')::uuid
        ELSE acos_company_visible(company_id) END
    );

-- The audit log is append-only.
CREATE FUNCTION acos_audit_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_logs is append-only (% rejected)', TG_OP;
END;
$$;
CREATE TRIGGER audit_logs_no_update BEFORE UPDATE OR DELETE ON audit_logs
    FOR EACH ROW EXECUTE FUNCTION acos_audit_immutable();
CREATE TRIGGER audit_logs_no_truncate BEFORE TRUNCATE ON audit_logs
    FOR EACH STATEMENT EXECUTE FUNCTION acos_audit_immutable();
"""


def _statements(sql: str) -> list[str]:
    """Split SQL on semicolons, keeping $$-quoted function bodies intact (asyncpg runs one statement
    per call)."""
    statements, current, in_dollar = [], [], False
    for line in sql.splitlines():
        if line.strip().startswith("--") and not in_dollar:
            continue
        current.append(line)
        if line.count("$$") % 2 == 1:
            in_dollar = not in_dollar
        if not in_dollar and line.rstrip().endswith(";"):
            statements.append("\n".join(current).strip())
            current = []
    tail = "\n".join(current).strip()
    if tail:
        statements.append(tail)
    return statements


def upgrade() -> None:
    for statement in _statements(SCHEMA_SQL):
        op.execute(statement)
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (acos_company_visible(company_id)) WITH CHECK (acos_company_visible(company_id))"
        )


def downgrade() -> None:
    op.execute(
        "DROP TABLE IF EXISTS worker_heartbeats, audit_logs, model_usage, approvals, products, decisions, "
        "opportunities, research_sources, agent_messages, tasks, agents, departments, companies, users CASCADE"
    )
    op.execute("DROP FUNCTION IF EXISTS acos_company_visible(UUID)")
    op.execute("DROP FUNCTION IF EXISTS acos_audit_immutable()")
