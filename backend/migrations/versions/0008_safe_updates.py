"""Safe updates: the function that wakes the agents' runner works under Supabase's API.

Supabase's API connections load the safeupdate extension, which rejects any UPDATE or DELETE without a WHERE clause,
even inside a function. acos_wake() updated the single row of runner_state without one, so every dashboard change,
the Run now button and account linking failed with "UPDATE requires a WHERE clause" whenever the runner was not
already running. tests/test_db_schema.py now checks every function for such statements.

Revision ID: 0008_safe_updates
Revises: 0007_memory_tools
Create Date: 2026-12-05
"""

from alembic import op

revision = "0008_safe_updates"
down_revision = "0007_memory_tools"
branch_labels = None
depends_on = None

WAKE_SQL = r"""
CREATE OR REPLACE FUNCTION acos_wake() RETURNS BOOLEAN LANGUAGE plpgsql AS $$
DECLARE
    s runner_state%ROWTYPE;
BEGIN
    SELECT * INTO s FROM runner_state WHERE id FOR UPDATE;
    IF s.heartbeat_at > now() - interval '45 seconds'
       OR (s.woken_at > now() - interval '3 minutes' AND (s.started_at IS NULL OR s.started_at < s.woken_at)) THEN
        RETURN false;
    END IF;
    UPDATE runner_state SET woken_at = now() WHERE id;
    IF to_regprocedure('acos_ops.dispatch()') IS NOT NULL THEN
        BEGIN
            EXECUTE 'SELECT acos_ops.dispatch()';
        EXCEPTION WHEN OTHERS THEN
            RAISE WARNING 'acos_ops.dispatch() failed: %', SQLERRM;
        END;
    END IF;
    RETURN true;
END
$$
"""

# CREATE OR REPLACE keeps the owner and the grants but not the function's settings: pin its search path again.
PIN_SQL = """
DO $do$
BEGIN
    EXECUTE format('ALTER FUNCTION acos_wake() SET search_path = pg_catalog, %I, pg_temp', current_schema());
END
$do$
"""


def upgrade() -> None:
    op.execute(WAKE_SQL)
    op.execute(PIN_SQL)


def downgrade() -> None:
    op.execute(WAKE_SQL.replace(" WHERE id FOR UPDATE", " FOR UPDATE").replace(" WHERE id;", ";"))
    op.execute(PIN_SQL)
