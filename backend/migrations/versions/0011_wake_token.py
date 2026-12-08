"""The owner can replace the wake-up token from the dashboard.

The wake-up token (docs/SERVERLESS.md, step 5) lets the dashboard start the agents. It lived only in Supabase Vault,
so replacing it, for example after regenerating it on GitHub, meant running SQL in Supabase's editor. Owners pasted
it into the dashboard's GitHub card instead, which holds the agents' own token, and the agents stayed asleep.

acos_dashboard_wake_token() takes the token from a linked owner, stores it through acos_ops.set_dispatch_token()
(the project's setup SQL: only the database owner can write to Vault) and tries it at once, so the dashboard shows
GitHub's answer within seconds. Without that function (an older setup) it says what to run.

Revision ID: 0011_wake_token
Revises: 0010_owner_present
Create Date: 2026-12-08
"""

from alembic import op

revision = "0011_wake_token"
down_revision = "0010_owner_present"
branch_labels = None
depends_on = None

FUNCTION_SQL = r"""
CREATE FUNCTION public.acos_dashboard_wake_token(JSONB) RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER AS $$
DECLARE
    uid UUID := acos_request_user();
    token TEXT := btrim(coalesce(acos_text_field($1, 'token', 300), ''), E' \t\r\n');  -- as pasted
    wait INTEGER;
BEGIN
    IF uid IS NULL THEN
        RETURN acos_fail(401, 'Sign in first');
    END IF;
    wait := acos_rate_hit('wake-token:' || uid::text, 10, 3600);
    IF wait > 0 THEN
        RETURN acos_fail(429, format('Too many tries. Try again in %s minutes.', ceil(wait / 60.0)));
    END IF;
    IF token !~ '^(github_pat_[A-Za-z0-9_]{20,255}|ghp_[A-Za-z0-9]{20,255})$' THEN
        RETURN acos_fail(422, 'That isn''t a GitHub personal access token: it starts with github_pat_ (fine-grained) '
                              'or ghp_ (classic). Paste the whole token.');
    END IF;
    IF to_regprocedure('acos_ops.set_dispatch_token(text)') IS NULL THEN
        RETURN acos_fail(501, 'This Supabase project''s setup SQL is older than the dashboard. Run its second part '
                              'again (docs/SERVERLESS.md, appendix), then save the token again.');
    END IF;
    EXECUTE 'SELECT acos_ops.set_dispatch_token($1)' USING token;
    -- Try it now: GitHub's answer shows in the dashboard within seconds, and a working token starts the agents.
    UPDATE runner_state SET woken_at = now() WHERE id;
    IF to_regprocedure('acos_ops.dispatch()') IS NOT NULL THEN
        EXECUTE 'SELECT acos_ops.dispatch()';
    END IF;
    RETURN jsonb_build_object('ok', true);
END
$$
"""

GRANTS_SQL = """
DO $do$
BEGIN
    EXECUTE format('ALTER FUNCTION public.acos_dashboard_wake_token(jsonb) SET search_path = pg_catalog, %I, pg_temp',
                   current_schema());
    REVOKE ALL ON FUNCTION public.acos_dashboard_wake_token(jsonb) FROM PUBLIC;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN
        GRANT EXECUTE ON FUNCTION public.acos_dashboard_wake_token(jsonb) TO authenticated;
    END IF;
END
$do$
"""


def upgrade() -> None:
    op.execute(FUNCTION_SQL)
    op.execute(GRANTS_SQL)


def downgrade() -> None:
    op.execute("DROP FUNCTION public.acos_dashboard_wake_token(jsonb)")
