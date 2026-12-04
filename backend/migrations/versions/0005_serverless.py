"""Serverless mode: run ACOS without a server, on Supabase and GitHub Actions (docs/SERVERLESS.md).

Published pages and apps call database functions through Supabase's API instead of an ACOS server, and the dashboard
on GitHub Pages reads data the agents' runner cached for it and leaves commands for the runner to carry out.

Every function callable through the API lives in the ``public`` schema (the one Supabase exposes) with an ``acos_``
prefix, runs as the owner of ACOS's tables with a fixed search path, and takes one JSON argument, so it is called by
POSTing a JSON body to ``/rest/v1/rpc/<name>``. The tables stay in ACOS's own schema, which the API cannot reach.
Errors come back as ``{"ok": false, "status": <HTTP status>, "error": "..."}`` with HTTP status 200.

Revision ID: 0005_serverless
Revises: 0004_ship_phase
Create Date: 2026-12-03
"""

import re

from alembic import op

revision = "0005_serverless"
down_revision = "0004_ship_phase"
branch_labels = None
depends_on = None

SCHEMA_SQL = r"""
-- The Supabase Auth account linked to an ACOS user (who signs in to the dashboard in serverless mode).
ALTER TABLE users ADD COLUMN auth_id UUID UNIQUE;

-- The public API key a landing page or app sends with its requests when it calls Supabase directly. Empty: the page
-- calls an ACOS server at api_base instead.
ALTER TABLE launches ADD COLUMN api_key TEXT NOT NULL DEFAULT '';

-- A request to link a Supabase Auth account to ACOS, checked by the runner against REGISTRATION_CODE.
CREATE TABLE owner_claims (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    auth_id UUID NOT NULL,
    email VARCHAR(255) NOT NULL,
    code_hash VARCHAR(64) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'linked', 'rejected')),
    error TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    processed_at TIMESTAMPTZ
);
CREATE INDEX owner_claims_auth_idx ON owner_claims (auth_id, created_at DESC);
CREATE INDEX owner_claims_pending_idx ON owner_claims (created_at) WHERE status = 'pending';

-- API responses the runner fetched for a user (status NULL: wanted, not fetched yet).
CREATE TABLE dashboard_cache (
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    path VARCHAR(500) NOT NULL,
    status SMALLINT,
    content_type VARCHAR(100) NOT NULL DEFAULT '',
    body TEXT,
    refreshed_at TIMESTAMPTZ,
    wanted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, path)
);

-- Changes the owner asked for in the dashboard, carried out by the runner through the API as that user.
CREATE TABLE dashboard_commands (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    method VARCHAR(10) NOT NULL CHECK (method IN ('POST', 'PUT', 'PATCH', 'DELETE')),
    path VARCHAR(500) NOT NULL,
    body JSONB,
    status VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done')),
    response_status SMALLINT,
    response_body TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
);
CREATE INDEX dashboard_commands_pending_idx ON dashboard_commands (created_at) WHERE status = 'pending';
CREATE INDEX dashboard_commands_user_idx ON dashboard_commands (user_id, created_at DESC);

-- The one row describing the agents' runner: when it last reported in, when it was last woken, its run's page.
CREATE TABLE runner_state (
    id BOOLEAN PRIMARY KEY DEFAULT true CHECK (id),
    heartbeat_at TIMESTAMPTZ,
    woken_at TIMESTAMPTZ,
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    -- When the latest refresh of the dashboard cache started (a change is reported done once it is cached).
    refreshed_at TIMESTAMPTZ,
    run_url TEXT NOT NULL DEFAULT '',
    -- Hashes visitors' addresses for rate limiting, so the stored counters cannot be matched to an address.
    salt TEXT NOT NULL DEFAULT replace(gen_random_uuid()::text || gen_random_uuid()::text, '-', '')
);
INSERT INTO runner_state DEFAULT VALUES;

-- Fixed-window request counters for the public functions (no addresses, only salted hashes).
CREATE TABLE rate_limits (
    bucket VARCHAR(100) PRIMARY KEY,
    window_start TIMESTAMPTZ NOT NULL,
    hits INTEGER NOT NULL
);
"""

POLICIES_SQL = r"""
CREATE POLICY claim_access ON owner_claims
    USING (coalesce(current_setting('app.system', true), '') = 'on'
           OR auth_id = NULLIF(current_setting('app.auth_id', true), '')::uuid)
    WITH CHECK (coalesce(current_setting('app.system', true), '') = 'on'
                OR auth_id = NULLIF(current_setting('app.auth_id', true), '')::uuid);
CREATE POLICY user_access ON dashboard_cache
    USING (coalesce(current_setting('app.system', true), '') = 'on'
           OR user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (coalesce(current_setting('app.system', true), '') = 'on'
                OR user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY user_access ON dashboard_commands
    USING (coalesce(current_setting('app.system', true), '') = 'on'
           OR user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (coalesce(current_setting('app.system', true), '') = 'on'
                OR user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
"""

# Helpers in ACOS's own schema (not reachable through the API).
HELPERS_SQL = r"""
CREATE FUNCTION acos_fail(status INTEGER, message TEXT) RETURNS JSONB LANGUAGE sql IMMUTABLE AS $$
    SELECT jsonb_build_object('ok', false, 'status', status, 'error', message)
$$;

-- The caller's Supabase Auth claims (from the JWT that the API checked), or NULL for anonymous callers.
CREATE FUNCTION acos_request_auth() RETURNS JSONB LANGUAGE sql STABLE AS $$
    SELECT CASE WHEN c ->> 'role' = 'authenticated'
                 AND c ->> 'sub' ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
                THEN c END
    FROM (SELECT NULLIF(current_setting('request.jwt.claims', true), '')::jsonb AS c) AS claims
$$;

-- The active ACOS user linked to the caller's Supabase Auth account, or NULL.
CREATE FUNCTION acos_request_user() RETURNS UUID LANGUAGE sql STABLE AS $$
    SELECT u.id FROM users u WHERE u.is_active AND u.auth_id = (acos_request_auth() ->> 'sub')::uuid
$$;

-- A salted hash of the caller's address and the page it uses: per-visitor rate limits without storing addresses.
CREATE FUNCTION acos_request_client(site_key TEXT) RETURNS TEXT LANGUAGE sql STABLE AS $$
    SELECT left(encode(sha256(convert_to(
        (SELECT salt FROM runner_state) || '|' || site_key || '|' || coalesce(
            NULLIF(h ->> 'cf-connecting-ip', ''), NULLIF(h ->> 'x-real-ip', ''),
            NULLIF(btrim(split_part(h ->> 'x-forwarded-for', ',', 1)), ''), '?'),
        'UTF8')), 'hex'), 32)
    FROM (SELECT coalesce(NULLIF(current_setting('request.headers', true), ''), '{}')::jsonb AS h) AS headers
$$;

-- Count one request in a fixed window. Returns 0 when it is allowed, else the seconds until the window ends.
CREATE FUNCTION acos_rate_hit(p_bucket TEXT, p_limit INTEGER, p_window INTEGER) RETURNS INTEGER
LANGUAGE plpgsql AS $$
DECLARE
    started TIMESTAMPTZ;
    total INTEGER;
BEGIN
    INSERT INTO rate_limits AS r (bucket, window_start, hits) VALUES (p_bucket, now(), 1)
    ON CONFLICT (bucket) DO UPDATE SET
        window_start = CASE WHEN r.window_start <= now() - make_interval(secs => p_window)
                            THEN now() ELSE r.window_start END,
        hits = CASE WHEN r.window_start <= now() - make_interval(secs => p_window) THEN 1 ELSE r.hits + 1 END
    RETURNING r.window_start, r.hits INTO started, total;
    IF random() < 0.01 THEN
        DELETE FROM rate_limits WHERE window_start < now() - interval '1 day';
    END IF;
    IF total > p_limit THEN
        RETURN greatest(1, ceil(extract(epoch FROM started + make_interval(secs => p_window) - now()))::integer);
    END IF;
    RETURN 0;
END
$$;

-- The same labels as app.launch.guard.normalize_source.
CREATE FUNCTION acos_normalize_source(value TEXT) RETURNS TEXT LANGUAGE sql IMMUTABLE AS $$
    SELECT coalesce(NULLIF(btrim(left(regexp_replace(regexp_replace(
        lower(regexp_replace(coalesce(value, ''), '^\s+|\s+$', '', 'g')), '^www\.', ''),
        '[^a-z0-9._-]', '', 'g'), 60), '.-_'), ''), 'direct')
$$;

-- A string field of a JSON body: its value, '' when it is missing or null, NULL when it is not a string or too long.
CREATE FUNCTION acos_text_field(body JSONB, field TEXT, max_length INTEGER) RETURNS TEXT
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
        WHEN body -> field IS NULL OR jsonb_typeof(body -> field) = 'null' THEN ''
        WHEN jsonb_typeof(body -> field) = 'string' AND char_length(body ->> field) <= max_length THEN body ->> field
    END
$$;

-- A path of the ACOS API that the dashboard may read or change through the runner.
CREATE FUNCTION acos_dashboard_path_ok(path TEXT) RETURNS BOOLEAN LANGUAGE sql IMMUTABLE AS $$
    SELECT path IS NOT NULL AND char_length(path) <= 500 AND path ~ '^/[A-Za-z0-9/_.,=&%?:~-]*$'
        AND path !~ '\.\.' AND path !~ '//' AND path !~ '^/(public|health)(/|$|\?)'
        AND (path !~ '^/auth(/|$|\?)' OR path = '/auth/me') AND path !~ '/events(/|$|\?)'
$$;

-- Start the runner (a GitHub Actions workflow) unless it is running or was just started. The dispatch itself is
-- acos_ops.dispatch(), which the project owner creates (docs/SERVERLESS.md); without it this only records the wish.
CREATE FUNCTION acos_wake() RETURNS BOOLEAN LANGUAGE plpgsql AS $$
DECLARE
    s runner_state%ROWTYPE;
BEGIN
    SELECT * INTO s FROM runner_state FOR UPDATE;
    IF s.heartbeat_at > now() - interval '45 seconds'
       OR (s.woken_at > now() - interval '3 minutes' AND (s.started_at IS NULL OR s.started_at < s.woken_at)) THEN
        RETURN false;
    END IF;
    UPDATE runner_state SET woken_at = now();
    IF to_regprocedure('acos_ops.dispatch()') IS NOT NULL THEN
        BEGIN
            EXECUTE 'SELECT acos_ops.dispatch()';
        EXCEPTION WHEN OTHERS THEN
            RAISE WARNING 'acos_ops.dispatch() failed: %', SQLERRM;
        END;
    END IF;
    RETURN true;
END
$$;

-- Count a visit or an app open (shared by the two public functions).
CREATE FUNCTION acos_public_count(body JSONB, is_app BOOLEAN) RETURNS JSONB LANGUAGE plpgsql AS $$
DECLARE
    key TEXT;
    wait INTEGER;
    src TEXT;
    l launches%ROWTYPE;
    today DATE := (now() AT TIME ZONE 'UTC')::date;
    kind TEXT := CASE WHEN is_app THEN 'app' ELSE 'visit' END;
BEGIN
    IF body IS NULL OR jsonb_typeof(body) <> 'object' THEN
        RETURN acos_fail(400, 'Invalid JSON');
    END IF;
    key := CASE WHEN jsonb_typeof(body -> 'site_key') = 'string' THEN body ->> 'site_key' END;
    IF key IS NULL OR key !~ '^[A-Za-z0-9_-]{20,64}$' THEN
        RETURN acos_fail(404, 'Unknown site');
    END IF;
    wait := acos_rate_hit(kind || ':c:' || acos_request_client(key), 60, 600);
    IF wait = 0 THEN
        wait := acos_rate_hit(kind || ':s:' || key, 5000, 3600);
    END IF;
    IF wait > 0 THEN
        RETURN acos_fail(429, 'Too many requests') || jsonb_build_object('retry_after', wait + 1);
    END IF;
    IF octet_length(body::text) > 8192 THEN
        RETURN acos_fail(413, 'Request too large');
    END IF;
    src := acos_text_field(body, 'source', 200);
    IF src IS NULL OR acos_text_field(body, 'path', 300) IS NULL THEN
        RETURN acos_fail(422, 'Invalid request');
    END IF;
    src := acos_normalize_source(src);

    PERFORM set_config('app.site_key', key, true);
    SELECT * INTO l FROM launches WHERE site_key = key;
    IF NOT FOUND OR l.published_at IS NULL OR (is_app AND l.app_published_at IS NULL) THEN
        RETURN acos_fail(404, 'Unknown site');
    END IF;
    IF l.status = 'cancelled' AND NOT is_app THEN
        RETURN acos_fail(410, 'This waitlist is closed');
    END IF;
    PERFORM set_config('app.site_key', '', true);
    PERFORM set_config('app.company_id', l.company_id::text, true);

    IF is_app THEN
        IF (SELECT count(*) FROM app_opens WHERE launch_id = l.id AND day = today) >= 40
           AND NOT EXISTS (SELECT FROM app_opens WHERE launch_id = l.id AND day = today AND source = src) THEN
            src := 'other';
        END IF;
        INSERT INTO app_opens AS o (company_id, launch_id, day, source, opens)
        VALUES (l.company_id, l.id, today, src, 1)
        ON CONFLICT (launch_id, day, source) DO UPDATE SET opens = o.opens + 1;
    ELSE
        IF (SELECT count(*) FROM page_views WHERE launch_id = l.id AND day = today) >= 40
           AND NOT EXISTS (SELECT FROM page_views WHERE launch_id = l.id AND day = today AND source = src) THEN
            src := 'other';
        END IF;
        INSERT INTO page_views AS v (company_id, launch_id, day, source, views)
        VALUES (l.company_id, l.id, today, src, 1)
        ON CONFLICT (launch_id, day, source) DO UPDATE SET views = v.views + 1;
    END IF;
    RETURN jsonb_build_object('ok', true);
END
$$;
"""

# Functions callable through the API (Supabase exposes the public schema).
API_SQL = r"""
-- A waitlist signup from a published landing page: the same checks and answers as POST /public/sites/{key}/signup.
CREATE FUNCTION public.acos_public_signup(JSONB) RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER AS $$
DECLARE
    body JSONB := $1;
    key TEXT;
    wait INTEGER;
    v_email TEXT;
    v_message TEXT;
    v_source TEXT;
    v_website TEXT;
    invalid TEXT[] := '{}';
    l launches%ROWTYPE;
    company_name TEXT;
    product_name TEXT;
BEGIN
    IF body IS NULL OR jsonb_typeof(body) <> 'object' THEN
        RETURN acos_fail(400, 'Invalid JSON');
    END IF;
    key := CASE WHEN jsonb_typeof(body -> 'site_key') = 'string' THEN body ->> 'site_key' END;
    IF key IS NULL OR key !~ '^[A-Za-z0-9_-]{20,64}$' THEN
        RETURN acos_fail(404, 'Unknown site');
    END IF;
    wait := acos_rate_hit('signup:c:' || acos_request_client(key), 5, 600);
    IF wait = 0 THEN
        wait := acos_rate_hit('signup:s:' || key, 120, 3600);
    END IF;
    IF wait > 0 THEN
        RETURN acos_fail(429, 'Too many requests') || jsonb_build_object('retry_after', wait + 1);
    END IF;
    IF octet_length(body::text) > 8192 THEN
        RETURN acos_fail(413, 'Request too large');
    END IF;

    v_email := lower(btrim(acos_text_field(body, 'email', 320)));
    IF v_email IS NULL OR char_length(v_email) > 254 OR v_email !~
        '^[a-z0-9.!#$%&''*+/=?^_`{|}~-]{1,64}@[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$'
        OR v_email ~ '^\.|\.\.|\.@' THEN
        invalid := array_append(invalid, 'email');
    END IF;
    v_message := acos_text_field(body, 'message', 1000);
    IF v_message IS NULL THEN invalid := array_append(invalid, 'message'); END IF;
    v_source := acos_text_field(body, 'source', 200);
    IF v_source IS NULL THEN invalid := array_append(invalid, 'source'); END IF;
    IF body -> 'consent' IS NOT NULL AND jsonb_typeof(body -> 'consent') NOT IN ('boolean', 'null') THEN
        invalid := array_append(invalid, 'consent');
    END IF;
    v_website := acos_text_field(body, 'website', 500);
    IF v_website IS NULL THEN invalid := array_append(invalid, 'website'); END IF;
    IF cardinality(invalid) > 0 THEN
        RETURN acos_fail(422, 'Invalid ' || array_to_string(ARRAY(SELECT unnest(invalid) ORDER BY 1), ', '));
    END IF;
    IF btrim(v_website) <> '' THEN
        RETURN jsonb_build_object('ok', true);  -- a bot filled the hidden field: pretend success, store nothing
    END IF;
    IF coalesce((body ->> 'consent')::boolean, false) IS NOT TRUE THEN
        RETURN acos_fail(422, 'Consent is required to join the waitlist');
    END IF;

    PERFORM set_config('app.site_key', key, true);
    SELECT * INTO l FROM launches WHERE site_key = key;
    IF NOT FOUND OR l.published_at IS NULL THEN
        RETURN acos_fail(404, 'Unknown site');
    END IF;
    IF l.status = 'cancelled' THEN
        RETURN acos_fail(410, 'This waitlist is closed');
    END IF;
    PERFORM set_config('app.site_key', '', true);
    PERFORM set_config('app.company_id', l.company_id::text, true);
    SELECT c.name, p.name INTO company_name, product_name
    FROM companies c JOIN products p ON p.company_id = c.id
    WHERE c.id = l.company_id AND p.id = l.product_id;
    INSERT INTO waitlist_signups (company_id, launch_id, email, message, source, consent_text)
    VALUES (l.company_id, l.id, v_email, btrim(v_message), acos_normalize_source(v_source),
            'I agree that ' || company_name || ' may email me about ' || product_name
            || ', and I can ask for my email to be deleted at any time.')
    ON CONFLICT (launch_id, email) DO NOTHING;
    RETURN jsonb_build_object('ok', true);  -- the same answer whether or not the address was already on the list
END
$$;

CREATE FUNCTION public.acos_public_visit(JSONB) RETURNS JSONB LANGUAGE sql SECURITY DEFINER AS $$
    SELECT acos_public_count($1, false)
$$;

CREATE FUNCTION public.acos_public_app_open(JSONB) RETURNS JSONB LANGUAGE sql SECURITY DEFINER AS $$
    SELECT acos_public_count($1, true)
$$;

-- Who is signed in to the dashboard, whether their account is linked to ACOS yet, and how the runner is doing.
CREATE FUNCTION public.acos_dashboard_session(JSONB) RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER AS $$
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
$$;

-- Ask to link the caller's account to ACOS with the registration code (the runner checks it).
CREATE FUNCTION public.acos_dashboard_claim(JSONB) RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER AS $$
DECLARE
    auth JSONB := acos_request_auth();
    code TEXT := acos_text_field($1, 'code', 200);
BEGIN
    IF auth IS NULL THEN
        RETURN acos_fail(401, 'Sign in first');
    END IF;
    IF acos_request_user() IS NOT NULL THEN
        RETURN jsonb_build_object('ok', true, 'linked', true);
    END IF;
    IF code IS NULL OR btrim(code) = '' THEN
        RETURN acos_fail(422, 'Enter the registration code');
    END IF;
    IF coalesce(auth ->> 'email', '') = '' THEN
        RETURN acos_fail(422, 'This account has no email address');
    END IF;
    PERFORM set_config('app.auth_id', auth ->> 'sub', true);
    IF (SELECT count(*) FROM owner_claims
        WHERE auth_id = (auth ->> 'sub')::uuid AND created_at > now() - interval '1 hour') >= 5 THEN
        RETURN acos_fail(429, 'Too many attempts. Try again in an hour.');
    END IF;
    INSERT INTO owner_claims (auth_id, email, code_hash)
    VALUES ((auth ->> 'sub')::uuid, left(lower(auth ->> 'email'), 255),
            encode(sha256(convert_to(btrim(code), 'UTF8')), 'hex'));
    PERFORM acos_wake();
    RETURN jsonb_build_object('ok', true, 'linked', false);
END
$$;

-- Read an API response the runner cached ({"pending": true} until it has fetched that path for the first time).
CREATE FUNCTION public.acos_dashboard_get(JSONB) RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER AS $$
DECLARE
    uid UUID := acos_request_user();
    p TEXT := acos_text_field($1, 'path', 500);
    cached dashboard_cache%ROWTYPE;
BEGIN
    IF uid IS NULL THEN
        RETURN acos_fail(401, 'Sign in first');
    END IF;
    IF NOT acos_dashboard_path_ok(p) THEN
        RETURN acos_fail(400, 'Invalid path');
    END IF;
    PERFORM set_config('app.user_id', uid::text, true);
    SELECT * INTO cached FROM dashboard_cache WHERE user_id = uid AND path = p;
    IF NOT FOUND THEN
        IF (SELECT count(*) FROM dashboard_cache WHERE user_id = uid) >= 2000 THEN
            RETURN acos_fail(429, 'Too many different pages');
        END IF;
        INSERT INTO dashboard_cache (user_id, path) VALUES (uid, p) ON CONFLICT DO NOTHING;
        RETURN jsonb_build_object('ok', true, 'pending', true);
    END IF;
    IF cached.wanted_at < now() - interval '10 minutes' THEN
        UPDATE dashboard_cache SET wanted_at = now() WHERE user_id = uid AND path = p;
    END IF;
    IF cached.status IS NULL THEN
        RETURN jsonb_build_object('ok', true, 'pending', true);
    END IF;
    RETURN jsonb_build_object('ok', true, 'pending', false, 'status', cached.status,
                              'content_type', cached.content_type, 'body', cached.body,
                              'refreshed_at', cached.refreshed_at);
END
$$;

-- Leave a change (POST, PUT, PATCH or DELETE on an API path) for the runner, and wake it.
CREATE FUNCTION public.acos_dashboard_send(JSONB) RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER AS $$
DECLARE
    uid UUID := acos_request_user();
    v_method TEXT := upper(coalesce(acos_text_field($1, 'method', 10), ''));
    p TEXT := acos_text_field($1, 'path', 500);
    payload JSONB := $1 -> 'body';
    wait INTEGER;
    new_id UUID;
BEGIN
    IF uid IS NULL THEN
        RETURN acos_fail(401, 'Sign in first');
    END IF;
    IF v_method NOT IN ('POST', 'PUT', 'PATCH', 'DELETE') OR NOT acos_dashboard_path_ok(p) THEN
        RETURN acos_fail(400, 'Invalid request');
    END IF;
    IF payload IS NOT NULL AND octet_length(payload::text) > 65536 THEN
        RETURN acos_fail(413, 'Request too large');
    END IF;
    PERFORM set_config('app.user_id', uid::text, true);
    wait := acos_rate_hit('cmd:' || uid::text, 240, 3600);
    IF wait > 0 OR (SELECT count(*) FROM dashboard_commands WHERE user_id = uid AND status = 'pending') >= 50 THEN
        RETURN acos_fail(429, 'Too many changes are waiting. Try again shortly.');
    END IF;
    INSERT INTO dashboard_commands (user_id, method, path, body)
    VALUES (uid, v_method, p, CASE WHEN jsonb_typeof(payload) = 'null' THEN NULL ELSE payload END)
    RETURNING id INTO new_id;
    PERFORM acos_wake();
    RETURN jsonb_build_object('ok', true, 'id', new_id);
END
$$;

-- The outcome of a change once the runner has carried it out and cached what it changed (or 30 seconds later).
CREATE FUNCTION public.acos_dashboard_result(JSONB) RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER AS $$
DECLARE
    uid UUID := acos_request_user();
    raw TEXT := acos_text_field($1, 'id', 36);
    cmd dashboard_commands%ROWTYPE;
BEGIN
    IF uid IS NULL THEN
        RETURN acos_fail(401, 'Sign in first');
    END IF;
    IF raw IS NULL OR raw !~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN
        RETURN acos_fail(404, 'Unknown change');
    END IF;
    PERFORM set_config('app.user_id', uid::text, true);
    SELECT * INTO cmd FROM dashboard_commands WHERE id = raw::uuid AND user_id = uid;
    IF NOT FOUND THEN
        RETURN acos_fail(404, 'Unknown change');
    END IF;
    RETURN jsonb_build_object(
        'ok', true,
        'done', cmd.status = 'done' AND (cmd.finished_at < now() - interval '30 seconds'
                                         OR (SELECT refreshed_at FROM runner_state) >= cmd.finished_at),
        'status', cmd.response_status, 'body', cmd.response_body);
END
$$;

-- Start the runner now (for "Refresh" in the dashboard).
CREATE FUNCTION public.acos_dashboard_wake(JSONB) RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER AS $$
BEGIN
    IF acos_request_user() IS NULL THEN
        RETURN acos_fail(401, 'Sign in first');
    END IF;
    RETURN jsonb_build_object('ok', true, 'woken', acos_wake());
END
$$;
"""

PUBLIC_FUNCTIONS = ("acos_public_signup", "acos_public_visit", "acos_public_app_open")
DASHBOARD_FUNCTIONS = ("acos_dashboard_session", "acos_dashboard_claim", "acos_dashboard_get", "acos_dashboard_send",
                       "acos_dashboard_result", "acos_dashboard_wake")
HELPERS = ("acos_fail(integer, text)", "acos_request_auth()", "acos_request_user()", "acos_request_client(text)",
           "acos_rate_hit(text, integer, integer)", "acos_normalize_source(text)",
           "acos_text_field(jsonb, text, integer)", "acos_dashboard_path_ok(text)", "acos_wake()",
           "acos_public_count(jsonb, boolean)")


def _grants_sql() -> str:
    """Pin every function's search path to ACOS's schema (wherever the tables are), keep them from PUBLIC, and let
    Supabase's API roles call the API functions when those roles exist (they don't outside Supabase)."""
    api = [f"public.{name}(jsonb)" for name in PUBLIC_FUNCTIONS + DASHBOARD_FUNCTIONS]
    everything = api + list(HELPERS)
    signatures = ", ".join(f"'{s}'" for s in everything)
    public_list = ", ".join(f"public.{name}(jsonb)" for name in PUBLIC_FUNCTIONS)
    dashboard_list = ", ".join(f"public.{name}(jsonb)" for name in DASHBOARD_FUNCTIONS)
    return f"""
DO $do$
DECLARE
    fn TEXT;
BEGIN
    FOREACH fn IN ARRAY ARRAY[{signatures}] LOOP
        EXECUTE format('ALTER FUNCTION %s SET search_path = pg_catalog, %I, pg_temp', fn, current_schema());
        EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', fn);
    END LOOP;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN
        GRANT EXECUTE ON FUNCTION {public_list} TO anon;
    END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN
        GRANT EXECUTE ON FUNCTION {public_list}, {dashboard_list} TO authenticated;
    END IF;
END
$do$
"""


def _statements(sql: str) -> list[str]:
    lines = [line for line in sql.splitlines() if not line.strip().startswith("--")]
    return [part.strip() for part in "\n".join(lines).split(";") if part.strip()]


def _functions(sql: str) -> list[str]:
    """Split a script of CREATE FUNCTION statements (whose bodies contain semicolons) into single statements."""
    parts = re.split(r"^\$\$;$", sql, flags=re.MULTILINE)
    return [part.strip() + "\n$$" for part in parts if part.strip()]


def upgrade() -> None:
    for statement in _statements(SCHEMA_SQL):
        op.execute(statement)
    for table in ("owner_claims", "dashboard_cache", "dashboard_commands"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    for statement in _statements(POLICIES_SQL):
        op.execute(statement)
    for definition in _functions(HELPERS_SQL) + _functions(API_SQL):
        op.execute(definition)
    op.execute(_grants_sql())


def downgrade() -> None:
    for name in PUBLIC_FUNCTIONS + DASHBOARD_FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS public.{name}(jsonb)")
    for signature in HELPERS:
        op.execute(f"DROP FUNCTION IF EXISTS {signature}")
    for table in ("rate_limits", "runner_state", "dashboard_commands", "dashboard_cache", "owner_claims"):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute("ALTER TABLE launches DROP COLUMN api_key")
    op.execute("ALTER TABLE users DROP COLUMN auth_id")
