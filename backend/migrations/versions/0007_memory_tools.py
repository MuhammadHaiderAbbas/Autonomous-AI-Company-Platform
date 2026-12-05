"""Memory and tools: each company's memory (notes, decisions, outcomes and lessons, with embeddings for finding the
ones relevant to a task), and the tools each agent may use.

Embeddings are stored as plain arrays and compared in SQL, so no database extension (such as pgvector) is needed.

Revision ID: 0007_memory_tools
Revises: 0006_revenue
Create Date: 2026-12-05
"""

from alembic import op

revision = "0007_memory_tools"
down_revision = "0006_revenue"
branch_labels = None
depends_on = None

SCHEMA_SQL = r"""
-- The tools the owner allows this agent. NULL: its role's defaults (app/orchestration/tools.py).
ALTER TABLE agents ADD COLUMN tools JSONB;

CREATE TABLE memories (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id),
    -- note: written by the owner; feedback: the owner's note on an approval; decision: a recorded decision;
    -- outcome: something that happened, recorded by the platform; lesson: an agent's own takeaway.
    kind VARCHAR(20) NOT NULL CHECK (kind IN ('note', 'feedback', 'decision', 'outcome', 'lesson')),
    -- Who wrote the text, which is how much an agent should trust it.
    source VARCHAR(10) NOT NULL CHECK (source IN ('owner', 'platform', 'agent')),
    agent_id UUID,
    task_id UUID,
    ref_type VARCHAR(30),
    ref_id UUID,
    dedupe_key VARCHAR(120),
    title VARCHAR(200) NOT NULL,
    content TEXT NOT NULL,
    importance SMALLINT NOT NULL DEFAULT 3 CHECK (importance BETWEEN 1 AND 5),
    pinned BOOLEAN NOT NULL DEFAULT false,
    embedding REAL[],
    embedding_model VARCHAR(100),
    uses INTEGER NOT NULL DEFAULT 0,
    last_used_at TIMESTAMPTZ,
    created_by UUID REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (company_id, id),
    FOREIGN KEY (company_id, agent_id) REFERENCES agents (company_id, id)
);
CREATE UNIQUE INDEX memories_dedupe ON memories (company_id, dedupe_key) WHERE dedupe_key IS NOT NULL;
CREATE INDEX memories_company_created ON memories (company_id, created_at DESC)
"""


def _statements(sql: str) -> list[str]:
    lines = [line for line in sql.splitlines() if not line.strip().startswith("--")]
    return [part.strip() for part in "\n".join(lines).split(";") if part.strip()]


def upgrade() -> None:
    for statement in _statements(SCHEMA_SQL):
        op.execute(statement)
    op.execute("ALTER TABLE memories ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE memories FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON memories "
        "USING (acos_company_visible(company_id)) WITH CHECK (acos_company_visible(company_id))"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS memories")
    op.execute("ALTER TABLE agents DROP COLUMN tools")
