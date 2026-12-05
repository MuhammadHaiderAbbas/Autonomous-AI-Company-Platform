"""Wake-up status: the dashboard says when GitHub refuses to start the agents' runner.

The dashboard wakes the runner through acos_ops.dispatch(), which asks GitHub to start the Agents workflow with the
wake-up token kept in Supabase Vault (docs/SERVERLESS.md, step 5). pg_net sends that request after the transaction
ends, so nobody saw GitHub's answer: with an expired or revoked token the dashboard said "Agents starting…" and then
"asleep", and the owner's changes waited hours for GitHub's schedule.

The project's setup SQL now also creates acos_ops.wake_status(), which reports whether a wake-up token is set and
GitHub's answer to the latest wake-up. acos_dashboard_session() passes it on to linked accounts, and the dashboard
explains what to do. Without that function (an older setup, or outside Supabase) the field is null.

Revision ID: 0009_wake_status
Revises: 0008_safe_updates
Create Date: 2026-12-05
"""

from alembic import op

revision = "0009_wake_status"
down_revision = "0008_safe_updates"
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

# The function as 0005_serverless created it.
OLD_SESSION_SQL = r"""
CREATE OR REPLACE FUNCTION public.acos_dashboard_session(JSONB) RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER AS $$
DECLARE
    auth JSONB := acos_request_auth();
    claim owner_claims%ROWTYPE;
    s runner_state%ROWTYPE;
BEGIN
    IF auth IS NULL THEN
        RETURN acos_fail(401, 'Sign in first');
    END IF;
    PERFORM set_config('app.auth_id', auth ->> 'sub', true);
    SELECT * INTO claim FROM owner_claims WHERE auth_id = (auth ->> 'sub')::uuid ORDER BY created_at DESC LIMIT 1;
    SELECT * INTO s FROM runner_state;
    RETURN jsonb_build_object(
        'ok', true,
        'email', auth ->> 'email',
        'linked', acos_request_user() IS NOT NULL,
        'claim', CASE WHEN claim.id IS NULL THEN NULL ELSE jsonb_build_object(
            'status', claim.status, 'error', claim.error, 'created_at', claim.created_at) END,
        'runner', jsonb_build_object(
            'heartbeat_at', s.heartbeat_at, 'woken_at', s.woken_at, 'started_at', s.started_at,
            'finished_at', s.finished_at, 'refreshed_at', s.refreshed_at, 'run_url', s.run_url, 'now', now()));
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
    op.execute(SESSION_SQL)
    op.execute(PIN_SQL)


def downgrade() -> None:
    op.execute(OLD_SESSION_SQL)
    op.execute(PIN_SQL)
