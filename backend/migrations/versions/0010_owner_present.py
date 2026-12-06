"""The agents stay awake while the owner has the dashboard open.

Without a working wake-up token (docs/SERVERLESS.md, step 5) a change made in the dashboard waited for GitHub's
schedule, which can be hours. The dashboard asks for the agents' status every 8 to 30 seconds while it is open (and
not while its tab is hidden); acos_dashboard_session() now records when a linked owner last did, in
runner_state.owner_seen_at (at most every 20 seconds, so a dashboard left open doesn't write on every poll). While
that is recent the runner stays, and when its time budget runs out it starts the next run with the workflow's own
token, so the owner's changes are picked up within seconds for as long as they are there.

Revision ID: 0010_owner_present
Revises: 0009_wake_status
Create Date: 2026-12-06
"""

import sqlalchemy as sa
from alembic import op

revision = "0010_owner_present"
down_revision = "0009_wake_status"
branch_labels = None
depends_on = None

SESSION_SQL = r"""
CREATE OR REPLACE FUNCTION public.acos_dashboard_session(JSONB) RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER AS $$
DECLARE
    auth JSONB := acos_request_auth();
    claim owner_claims%ROWTYPE;
    s runner_state%ROWTYPE;
    linked BOOLEAN;
    wake JSONB;
BEGIN
    IF auth IS NULL THEN
        RETURN acos_fail(401, 'Sign in first');
    END IF;
    PERFORM set_config('app.auth_id', auth ->> 'sub', true);
    SELECT * INTO claim FROM owner_claims WHERE auth_id = (auth ->> 'sub')::uuid ORDER BY created_at DESC LIMIT 1;
    linked := acos_request_user() IS NOT NULL;
    IF linked THEN  -- the owner is watching: the runner stays awake (see the runner's owner_present)
        UPDATE runner_state SET owner_seen_at = now()
        WHERE id AND (owner_seen_at IS NULL OR owner_seen_at < now() - interval '20 seconds');
    END IF;
    SELECT * INTO s FROM runner_state;
    IF linked AND to_regprocedure('acos_ops.wake_status()') IS NOT NULL THEN
        BEGIN
            EXECUTE 'SELECT acos_ops.wake_status()' INTO wake;
        EXCEPTION WHEN OTHERS THEN
            wake := NULL;  -- the dashboard works without it
        END;
    END IF;
    RETURN jsonb_build_object(
        'ok', true,
        'email', auth ->> 'email',
        'linked', linked,
        'claim', CASE WHEN claim.id IS NULL THEN NULL ELSE jsonb_build_object(
            'status', claim.status, 'error', claim.error, 'created_at', claim.created_at) END,
        'runner', jsonb_build_object(
            'heartbeat_at', s.heartbeat_at, 'woken_at', s.woken_at, 'started_at', s.started_at,
            'finished_at', s.finished_at, 'refreshed_at', s.refreshed_at, 'run_url', s.run_url, 'now', now(),
            'wake', wake));
END
$$
"""

# The function as 0009_wake_status left it.
OLD_SESSION_SQL = r"""
CREATE OR REPLACE FUNCTION public.acos_dashboard_session(JSONB) RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER AS $$
DECLARE
    auth JSONB := acos_request_auth();
    claim owner_claims%ROWTYPE;
    s runner_state%ROWTYPE;
    linked BOOLEAN;
    wake JSONB;
BEGIN
    IF auth IS NULL THEN
        RETURN acos_fail(401, 'Sign in first');
    END IF;
    PERFORM set_config('app.auth_id', auth ->> 'sub', true);
    SELECT * INTO claim FROM owner_claims WHERE auth_id = (auth ->> 'sub')::uuid ORDER BY created_at DESC LIMIT 1;
    SELECT * INTO s FROM runner_state;
    linked := acos_request_user() IS NOT NULL;
    IF linked AND to_regprocedure('acos_ops.wake_status()') IS NOT NULL THEN
        BEGIN
            EXECUTE 'SELECT acos_ops.wake_status()' INTO wake;
        EXCEPTION WHEN OTHERS THEN
            wake := NULL;  -- the dashboard works without it
        END;
    END IF;
    RETURN jsonb_build_object(
        'ok', true,
        'email', auth ->> 'email',
        'linked', linked,
        'claim', CASE WHEN claim.id IS NULL THEN NULL ELSE jsonb_build_object(
            'status', claim.status, 'error', claim.error, 'created_at', claim.created_at) END,
        'runner', jsonb_build_object(
            'heartbeat_at', s.heartbeat_at, 'woken_at', s.woken_at, 'started_at', s.started_at,
            'finished_at', s.finished_at, 'refreshed_at', s.refreshed_at, 'run_url', s.run_url, 'now', now(),
            'wake', wake));
END
$$
"""

# CREATE OR REPLACE keeps the owner and the grants but not the function's settings: pin its search path again.
PIN_SQL = """
DO $do$
BEGIN
    EXECUTE format('ALTER FUNCTION public.acos_dashboard_session(jsonb) SET search_path = pg_catalog, %I, pg_temp',
                   current_schema());
END
$do$
"""


def upgrade() -> None:
    op.add_column("runner_state", sa.Column("owner_seen_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(SESSION_SQL)
    op.execute(PIN_SQL)


def downgrade() -> None:
    op.execute(OLD_SESSION_SQL)
    op.execute(PIN_SQL)
    op.drop_column("runner_state", "owner_seen_at")
