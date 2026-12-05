"""ACOS API application."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app import __version__
from app.api import (
    approvals,
    auth,
    builds,
    companies,
    events,
    launches,
    memory,
    public,
    revenue,
    system,
    workspace,
)
from app.config import get_settings
from app.db import Scope, dispose_engine, new_session
from app.memory import store as _memory_store  # noqa: F401 - registers the hook that remembers decisions
from app.orchestration.worker import notify_work

log = logging.getLogger("acos")

PUBLIC_PREFIX = "/api/v1/public/"
PUBLIC_CORS = {"Access-Control-Allow-Origin": "*", "Cache-Control": "no-store"}


async def check_database_role() -> None:
    """Row-level security is bypassed by superusers and BYPASSRLS roles. Refuse to run as one."""
    async with new_session(Scope()) as session:
        row = (await session.execute(text(
            "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
        ))).one()
    if (row.rolsuper or row.rolbypassrls) and not get_settings().allow_privileged_db_role:
        raise RuntimeError(
            f"Database role '{row.current_user}' bypasses row-level security (superuser or BYPASSRLS), so "
            "company data would not be isolated. Connect as a dedicated non-superuser role (see README), or "
            "set ALLOW_PRIVILEGED_DB_ROLE=true for throwaway local experiments only."
        )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    settings.validate_for_runtime()
    await check_database_role()
    worker_task: asyncio.Task | None = None
    stop = asyncio.Event()
    if settings.run_worker_in_api:
        from app.orchestration.worker import Worker

        worker_task = asyncio.create_task(Worker().run_forever(stop))
        log.info("embedded worker started")
    try:
        yield
    finally:
        stop.set()
        if worker_task:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(worker_task, timeout=30)
        await dispose_engine()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="ACOS — Autonomous Company Operating System",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )
    @app.middleware("http")
    async def wake_worker(request: Request, call_next):
        response = await call_next(request)
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and response.status_code < 400 and \
                not request.url.path.startswith(PUBLIC_PREFIX):
            notify_work()  # the owner may have started, resumed or approved work
        return response

    @app.middleware("http")
    async def public_cors(request: Request, call_next):
        """Landing pages on any origin may call the public endpoints (no credentials are involved). This runs
        outside the dashboard's CORS policy, which only allows the dashboard's own origins."""
        if not request.url.path.startswith(PUBLIC_PREFIX):
            return await call_next(request)
        if request.method == "OPTIONS":
            return Response(status_code=204, headers={**PUBLIC_CORS, "Access-Control-Allow-Methods": "POST",
                                                      "Access-Control-Allow-Headers": "Content-Type",
                                                      "Access-Control-Max-Age": "86400"})
        response = await call_next(request)
        response.headers.update(PUBLIC_CORS)
        return response

    routers = (auth.router, companies.router, workspace.router, approvals.router, events.router, system.router,
               builds.integrations, builds.builds, launches.router, public.router, revenue.integrations,
               revenue.router, memory.router)
    for router in routers:
        app.include_router(router, prefix="/api/v1")
    if settings.static_dir:
        mount_frontend(app, Path(settings.static_dir))
    return app


def mount_frontend(app: FastAPI, root: Path) -> None:
    """Serve the built dashboard from the API process (single-service hosting). Unknown paths get index.html
    so client-side routes work; /api paths never do."""
    root = root.resolve()
    index = root / "index.html"
    if not index.is_file():
        raise RuntimeError(f"STATIC_DIR is set to {root}, but it has no index.html (build the frontend first)")
    if (root / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=root / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, "Not found")
        candidate = (root / path).resolve()
        if path and candidate.is_file() and root in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


app = create_app()
