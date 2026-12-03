"""ACOS API application."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.api import approvals, auth, companies, events, system, workspace
from app.config import get_settings
from app.db import Scope, dispose_engine, new_session

log = logging.getLogger("acos")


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
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH"],
        allow_headers=["Authorization", "Content-Type"],
    )
    for router in (auth.router, companies.router, workspace.router, approvals.router, events.router, system.router):
        app.include_router(router, prefix="/api/v1")
    return app


app = create_app()
