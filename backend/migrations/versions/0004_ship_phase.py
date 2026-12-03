"""Ship phase: web-app builds in the product repository, published next to the landing page on GitHub Pages,
anonymous app-open counts and invitation drafts for the waitlist.

Revision ID: 0004_ship_phase
Revises: 0003_launch_phase
Create Date: 2026-12-03
"""

from alembic import op

revision = "0004_ship_phase"
down_revision = "0003_launch_phase"
branch_labels = None
depends_on = None

SCHEMA_SQL = r"""
-- A build is either the product's MVP or its browser app (written under web/ in the same repository).
ALTER TABLE builds ADD COLUMN kind VARCHAR(20) NOT NULL DEFAULT 'mvp' CHECK (kind IN ('mvp', 'web_app'));
-- What the owner asked to change, for an app build that improves a shipped app.
ALTER TABLE builds ADD COLUMN brief TEXT NOT NULL DEFAULT '';

ALTER TABLE launches ADD COLUMN app_status VARCHAR(30) NOT NULL DEFAULT 'none'
    CHECK (app_status IN ('none', 'building', 'awaiting_approval', 'publishing', 'live'));
ALTER TABLE launches ADD COLUMN app_build_id UUID;
ALTER TABLE launches ADD COLUMN app_url TEXT;
-- The site-repository commit that published the app, and the product-repository commit it was built from.
ALTER TABLE launches ADD COLUMN app_commit VARCHAR(64);
ALTER TABLE launches ADD COLUMN app_source_sha VARCHAR(64);
-- Paths published under app/ (so files the app no longer has are removed on the next publish).
ALTER TABLE launches ADD COLUMN app_files JSONB NOT NULL DEFAULT '[]';
-- The waitlist numbers when the owner started the first app build, and whether they overrode the goal.
ALTER TABLE launches ADD COLUMN app_gate JSONB NOT NULL DEFAULT '{}';
ALTER TABLE launches ADD COLUMN app_published_at TIMESTAMPTZ;
ALTER TABLE launches ADD COLUMN app_updated_at TIMESTAMPTZ;
ALTER TABLE launches ADD CONSTRAINT launches_app_build_fk
    FOREIGN KEY (company_id, app_build_id) REFERENCES builds (company_id, id);

ALTER TABLE content_drafts DROP CONSTRAINT content_drafts_kind_check;
ALTER TABLE content_drafts ADD CONSTRAINT content_drafts_kind_check
    CHECK (kind IN ('launch_post', 'support_reply', 'app_invite'));

-- Anonymous, aggregated app opens: one counter per launch, day and traffic source.
CREATE TABLE app_opens (
    company_id UUID NOT NULL REFERENCES companies(id),
    launch_id UUID NOT NULL,
    day DATE NOT NULL,
    source VARCHAR(60) NOT NULL,
    opens INTEGER NOT NULL DEFAULT 0 CHECK (opens >= 0),
    PRIMARY KEY (launch_id, day, source),
    FOREIGN KEY (company_id, launch_id) REFERENCES launches (company_id, id) ON DELETE CASCADE
);
"""


def _statements(sql: str) -> list[str]:
    lines = [line for line in sql.splitlines() if not line.strip().startswith("--")]
    return [part.strip() for part in "\n".join(lines).split(";") if part.strip()]


def upgrade() -> None:
    for statement in _statements(SCHEMA_SQL):
        op.execute(statement)
    op.execute("ALTER TABLE app_opens ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app_opens FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON app_opens "
        "USING (acos_company_visible(company_id)) WITH CHECK (acos_company_visible(company_id))"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app_opens")
    op.execute("DELETE FROM content_drafts WHERE kind = 'app_invite'")
    op.execute("ALTER TABLE content_drafts DROP CONSTRAINT content_drafts_kind_check")
    op.execute("ALTER TABLE content_drafts ADD CONSTRAINT content_drafts_kind_check "
               "CHECK (kind IN ('launch_post', 'support_reply'))")
    op.execute("ALTER TABLE launches DROP CONSTRAINT launches_app_build_fk")
    for column in ("app_status", "app_build_id", "app_url", "app_commit", "app_source_sha", "app_files", "app_gate",
                   "app_published_at", "app_updated_at"):
        op.execute(f"ALTER TABLE launches DROP COLUMN {column}")
    op.execute("ALTER TABLE builds DROP COLUMN kind")
    op.execute("ALTER TABLE builds DROP COLUMN brief")
