"""A stand-in for the parts of Supabase that serverless mode uses, for trying the dashboard and landing pages locally.

* Auth (``/auth/v1``): sign up, sign in with a password, refresh and sign out. Accounts live in memory and need no
  email confirmation; tokens are opaque.
* The API's database functions (``/rest/v1/rpc/acos_*``): each call runs ``public.<name>(jsonb)`` in a transaction
  whose settings carry the caller's claims and request headers, as Supabase's API (PostgREST) does. It connects with
  DATABASE_URL, so it runs as the owner of ACOS's tables rather than as Supabase's ``anon`` role; the functions are the
  same either way.

Usage: ``DATABASE_URL=... python -m tests.fake_supabase --port 8790 --key sb_publishable_local``
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import time
import uuid
from dataclasses import dataclass, field

import asyncpg
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "POST, OPTIONS",
        "Access-Control-Allow-Headers": "apikey, authorization, content-type, x-client-info",
        "Access-Control-Max-Age": "86400"}


@dataclass
class State:
    key: str
    database_url: str
    users: dict[str, dict] = field(default_factory=dict)       # email -> {id, password}
    sessions: dict[str, dict] = field(default_factory=dict)    # access token -> {user, expires}
    refresh: dict[str, str] = field(default_factory=dict)      # refresh token -> email
    pool: asyncpg.Pool | None = None


def create_app(state: State) -> FastAPI:
    app = FastAPI(title="Fake Supabase")

    @app.on_event("startup")
    async def connect() -> None:
        dsn = state.database_url.replace("+asyncpg", "").split("?")[0]
        state.pool = await asyncpg.create_pool(dsn, min_size=1, max_size=5)

    @app.middleware("http")
    async def cors(request: Request, call_next):
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=CORS)
        response = await call_next(request)
        response.headers.update(CORS)
        return response

    def check_key(request: Request) -> JSONResponse | None:
        if request.headers.get("apikey") != state.key:
            return JSONResponse({"message": "Invalid API key"}, status_code=401)
        return None

    def issue(email: str) -> dict:
        user = state.users[email]
        token, refresh = "fake-" + secrets.token_hex(16), secrets.token_hex(16)
        state.sessions[token] = {"user": user | {"email": email}, "expires": time.time() + 3600}
        state.refresh[refresh] = email
        return {"access_token": token, "token_type": "bearer", "expires_in": 3600,
                "expires_at": int(time.time()) + 3600, "refresh_token": refresh,
                "user": {"id": user["id"], "email": email}}

    @app.post("/auth/v1/signup")
    async def signup(request: Request):
        if bad := check_key(request):
            return bad
        body = await request.json()
        email, password = str(body.get("email", "")).lower(), str(body.get("password", ""))
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email) or len(password) < 6:
            return JSONResponse({"code": 400, "msg": "Signup requires a valid email and password"}, status_code=400)
        if email in state.users:
            return JSONResponse({"code": 422, "msg": "User already registered"}, status_code=422)
        state.users[email] = {"id": str(uuid.uuid4()), "password": password}
        return issue(email)

    @app.post("/auth/v1/token")
    async def token(request: Request):
        if bad := check_key(request):
            return bad
        body = await request.json()
        grant = request.query_params.get("grant_type")
        if grant == "password":
            email = str(body.get("email", "")).lower()
            if state.users.get(email, {}).get("password") != body.get("password"):
                return JSONResponse({"error": "invalid_grant", "error_description": "Invalid login credentials"},
                                    status_code=400)
            return issue(email)
        if grant == "refresh_token":
            email = state.refresh.pop(str(body.get("refresh_token", "")), None)
            if email is None:
                return JSONResponse({"error": "invalid_grant", "error_description": "Invalid Refresh Token"},
                                    status_code=400)
            return issue(email)
        return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)

    @app.post("/auth/v1/logout")
    async def logout(request: Request):
        state.sessions.pop(request.headers.get("authorization", "").removeprefix("Bearer "), None)
        return Response(status_code=204)

    @app.post("/rest/v1/rpc/{name}")
    async def rpc(name: str, request: Request):
        if bad := check_key(request):
            return bad
        if not re.fullmatch(r"acos_[a-z_]+", name):
            return JSONResponse({"message": f"Could not find the function public.{name}"}, status_code=404)
        claims: dict = {"role": "anon"}
        bearer = request.headers.get("authorization", "").removeprefix("Bearer ")
        if bearer and bearer != state.key:
            session = state.sessions.get(bearer)
            if session is None or session["expires"] < time.time():
                return JSONResponse({"code": "PGRST301", "message": "JWT expired"}, status_code=401)
            claims = {"role": "authenticated", "sub": session["user"]["id"], "email": session["user"]["email"]}
        raw = await request.body()
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            return JSONResponse({"message": "Invalid JSON"}, status_code=400)
        forwarded = request.client.host if request.client else "127.0.0.1"
        headers = {"x-forwarded-for": forwarded, "user-agent": request.headers.get("user-agent", "")}
        assert state.pool is not None
        async with state.pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT set_config('request.jwt.claims', $1, true), "
                               "set_config('request.headers', $2, true)", json.dumps(claims), json.dumps(headers))
            try:
                result = await conn.fetchval(f"SELECT public.{name}($1::jsonb)", json.dumps(body))
            except asyncpg.UndefinedFunctionError:
                return JSONResponse({"message": f"Could not find the function public.{name}"}, status_code=404)
        return Response(result, media_type="application/json")

    return app


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--key", default="sb_publishable_local")
    args = parser.parse_args()
    state = State(key=args.key, database_url=os.environ["DATABASE_URL"])
    print(f"Fake Supabase on http://127.0.0.1:{args.port} (publishable key: {args.key})")
    uvicorn.run(create_app(state), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
