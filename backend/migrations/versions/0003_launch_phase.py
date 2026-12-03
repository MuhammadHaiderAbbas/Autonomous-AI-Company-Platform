"""Launch phase: landing-page launches on GitHub Pages, waitlist signups, anonymous visit counts and content
drafts (launch posts and support replies) that the owner reviews and sends.

Revision ID: 0003_launch_phase
Revises: 0002_build_phase
Create Date: 2026-12-03
"""

from alembic import op

revision = "0003_launch_phase"
down_revision = "0002_build_phase"
branch_labels = None
depends_on = None

SCHEMA_SQL = r"""
CREATE TABLE launches (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id),
    product_id UUID NOT NULL,
    cycle_id UUID,
    status VARCHAR(30) NOT NULL DEFAULT 'planning'
        CHECK (status IN ('planning', 'awaiting_approval', 'publishing', 'live', 'revising', 'cancelled')),
    -- Public, unguessable identifier the landing page uses to submit signups and visits.
    site_key VARCHAR(64) NOT NULL UNIQUE,
    contact_email VARCHAR(255) NOT NULL,
    api_base TEXT NOT NULL,
    requested_repo_name VARCHAR(100),
    repo_owner VARCHAR(100),
    repo_full_name VARCHAR(255),
    repo_url TEXT,
    site_url TEXT,
    site_commit VARCHAR(64),
    pages_status VARCHAR(30),
    plan JSONB NOT NULL DEFAULT '{}',
    landing_copy JSONB NOT NULL DEFAULT '{}',
    review JSONB NOT NULL DEFAULT '{}',
    signup_goal INTEGER NOT NULL DEFAULT 50 CHECK (signup_goal > 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at TIMESTAMPTZ,
    closed_at TIMESTAMPTZ,
    UNIQUE (company_id, id),
    FOREIGN KEY (company_id, product_id) REFERENCES products (company_id, id)
);
CREATE INDEX launches_company_idx ON launches (company_id, created_at DESC);
-- At most one launch per product that has not been cancelled.
CREATE UNIQUE INDEX launches_one_per_product ON launches (product_id) WHERE status <> 'cancelled';

-- Waitlist signups: only what the visitor typed, the page they came from and when they consented.
-- No IP addresses, user agents or cookies are stored.
CREATE TABLE waitlist_signups (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id),
    launch_id UUID NOT NULL,
    email VARCHAR(254) NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    source VARCHAR(60) NOT NULL DEFAULT 'direct',
    consent_text TEXT NOT NULL,
    consented_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    reply_status VARCHAR(20) NOT NULL DEFAULT 'none' CHECK (reply_status IN ('none', 'drafted', 'replied')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (company_id, id),
    UNIQUE (launch_id, email),
    FOREIGN KEY (company_id, launch_id) REFERENCES launches (company_id, id) ON DELETE CASCADE
);
CREATE INDEX waitlist_signups_launch_idx ON waitlist_signups (company_id, launch_id, created_at DESC);

-- Anonymous, aggregated page views: one counter per launch, day and traffic source.
CREATE TABLE page_views (
    company_id UUID NOT NULL REFERENCES companies(id),
    launch_id UUID NOT NULL,
    day DATE NOT NULL,
    source VARCHAR(60) NOT NULL,
    views INTEGER NOT NULL DEFAULT 0 CHECK (views >= 0),
    PRIMARY KEY (launch_id, day, source),
    FOREIGN KEY (company_id, launch_id) REFERENCES launches (company_id, id) ON DELETE CASCADE
);

-- Text agents wrote for the owner to review, edit and send themselves. Nothing here is posted automatically.
CREATE TABLE content_drafts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id),
    launch_id UUID NOT NULL,
    signup_id UUID,
    kind VARCHAR(30) NOT NULL CHECK (kind IN ('launch_post', 'support_reply')),
    channel VARCHAR(30) NOT NULL,
    target VARCHAR(255) NOT NULL DEFAULT '',
    title VARCHAR(300) NOT NULL DEFAULT '',
    body TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    link TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'posted', 'discarded')),
    posted_url TEXT,
    created_by_agent_id UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    approved_at TIMESTAMPTZ,
    posted_at TIMESTAMPTZ,
    UNIQUE (company_id, id),
    FOREIGN KEY (company_id, launch_id) REFERENCES launches (company_id, id) ON DELETE CASCADE,
    FOREIGN KEY (company_id, signup_id) REFERENCES waitlist_signups (company_id, id) ON DELETE CASCADE,
    FOREIGN KEY (company_id, created_by_agent_id) REFERENCES agents (company_id, id)
);
CREATE INDEX content_drafts_launch_idx ON content_drafts (company_id, launch_id, created_at);
"""

TENANT_TABLES = ["launches", "waitlist_signups", "page_views", "content_drafts"]

# A public request to a landing page's endpoints carries only the page's site key. It may read that one launch
# (to find its company) and nothing else; the signup or visit is then written in that company's scope.
PUBLIC_POLICY = """
CREATE POLICY launches_public_read ON launches FOR SELECT
    USING (site_key = NULLIF(current_setting('app.site_key', true), ''))
"""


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
    op.execute(PUBLIC_POLICY)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS content_drafts, page_views, waitlist_signups, launches CASCADE")
