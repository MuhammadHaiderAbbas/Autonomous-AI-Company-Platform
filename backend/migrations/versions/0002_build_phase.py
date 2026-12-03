"""Build phase: owner integrations (encrypted GitHub token), builds and pull requests.

Revision ID: 0002_build_phase
Revises: 0001_initial
Create Date: 2026-12-03
"""

from alembic import op

revision = "0002_build_phase"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

SCHEMA_SQL = r"""
ALTER TABLE products ADD CONSTRAINT products_company_id_id_key UNIQUE (company_id, id);

CREATE TABLE integrations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID NOT NULL REFERENCES users(id),
    provider VARCHAR(30) NOT NULL CHECK (provider IN ('github')),
    account_login VARCHAR(255) NOT NULL,
    token_ciphertext TEXT NOT NULL,
    token_hint VARCHAR(20) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (owner_id, provider)
);

-- An owner sees their own integrations. A company-scoped session (the worker running that company's
-- tasks) sees only the integrations of that company's owner. Nobody else sees anything.
ALTER TABLE integrations ENABLE ROW LEVEL SECURITY;
ALTER TABLE integrations FORCE ROW LEVEL SECURITY;
CREATE POLICY integrations_read ON integrations FOR SELECT
    USING (
        coalesce(current_setting('app.system', true), '') = 'on'
        OR owner_id = NULLIF(current_setting('app.user_id', true), '')::uuid
        OR owner_id = (
            SELECT c.owner_id FROM companies c
            WHERE c.id = NULLIF(current_setting('app.company_id', true), '')::uuid
        )
    );
-- Only the owner (or system maintenance) may create, change or remove a credential; a company-scoped
-- session (the worker running agent tasks) can read it but never alter it.
CREATE POLICY integrations_insert ON integrations FOR INSERT
    WITH CHECK (
        coalesce(current_setting('app.system', true), '') = 'on'
        OR owner_id = NULLIF(current_setting('app.user_id', true), '')::uuid
    );
CREATE POLICY integrations_update ON integrations FOR UPDATE
    USING (
        coalesce(current_setting('app.system', true), '') = 'on'
        OR owner_id = NULLIF(current_setting('app.user_id', true), '')::uuid
    )
    WITH CHECK (
        coalesce(current_setting('app.system', true), '') = 'on'
        OR owner_id = NULLIF(current_setting('app.user_id', true), '')::uuid
    );
CREATE POLICY integrations_delete ON integrations FOR DELETE
    USING (
        coalesce(current_setting('app.system', true), '') = 'on'
        OR owner_id = NULLIF(current_setting('app.user_id', true), '')::uuid
    );

CREATE TABLE builds (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id),
    product_id UUID NOT NULL,
    cycle_id UUID,
    status VARCHAR(30) NOT NULL DEFAULT 'planning'
        CHECK (status IN ('planning', 'in_progress', 'completed', 'failed', 'cancelled')),
    requested_repo_name VARCHAR(100),
    repo_owner VARCHAR(100),
    private BOOLEAN NOT NULL DEFAULT TRUE,
    repo_full_name VARCHAR(255),
    repo_url TEXT,
    default_branch VARCHAR(100),
    scaffold_sha VARCHAR(64),
    stack VARCHAR(30),
    summary TEXT NOT NULL DEFAULT '',
    plan JSONB NOT NULL DEFAULT '[]',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    UNIQUE (company_id, id),
    FOREIGN KEY (company_id, product_id) REFERENCES products (company_id, id)
);
CREATE INDEX builds_company_idx ON builds (company_id, created_at DESC);
-- At most one active build per product.
CREATE UNIQUE INDEX builds_one_active_per_product ON builds (product_id)
    WHERE status IN ('planning', 'in_progress');

CREATE TABLE pull_requests (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id),
    build_id UUID NOT NULL,
    item_index INTEGER NOT NULL CHECK (item_index >= 0),
    number INTEGER,
    url TEXT,
    branch VARCHAR(255) NOT NULL,
    title VARCHAR(255) NOT NULL DEFAULT '',
    head_sha VARCHAR(64),
    status VARCHAR(30) NOT NULL DEFAULT 'open' CHECK (status IN (
        'open', 'ci_running', 'ci_failed', 'ci_passed', 'changes_requested', 'awaiting_approval', 'merged',
        'closed')),
    ci_status VARCHAR(30) NOT NULL DEFAULT 'pending',
    ci_summary TEXT NOT NULL DEFAULT '',
    ci_url TEXT,
    review JSONB NOT NULL DEFAULT '{}',
    files JSONB NOT NULL DEFAULT '[]',
    fix_attempts INTEGER NOT NULL DEFAULT 0 CHECK (fix_attempts >= 0),
    pushed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    merged_at TIMESTAMPTZ,
    UNIQUE (company_id, id),
    FOREIGN KEY (company_id, build_id) REFERENCES builds (company_id, id)
);
CREATE INDEX pull_requests_build_idx ON pull_requests (company_id, build_id, item_index);
"""

TENANT_TABLES = ["builds", "pull_requests"]


def _statements(sql: str) -> list[str]:
    """One statement per call (asyncpg); this migration has no $$-quoted bodies."""
    lines = [line for line in sql.splitlines() if not line.strip().startswith("--")]
    return [part.strip() for part in "\n".join(lines).split(";") if part.strip()]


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
    op.execute("DROP TABLE IF EXISTS pull_requests, builds, integrations CASCADE")
    op.execute("ALTER TABLE products DROP CONSTRAINT IF EXISTS products_company_id_id_key")
