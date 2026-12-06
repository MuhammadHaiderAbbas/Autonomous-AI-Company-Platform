"""The agents' runner for serverless mode: ACOS without a server, on Supabase and GitHub Actions (docs/SERVERLESS.md).

A GitHub Actions workflow (.github/workflows/agents.yml) starts ``python -m app.serverless`` on a schedule and
whenever the dashboard asks for it. One run:

* links Supabase Auth accounts to ACOS users when they typed the right registration code,
* carries out the changes the owner asked for in the dashboard, through the ACOS API in this process, as that user,
* runs the agents' tasks that are due (the same worker as on a server),
* caches the API responses the dashboard reads, so it can show them without a server,

and keeps doing so while there is work or the owner is active, up to a time budget. Nothing listens on a port: the
dashboard and published pages talk to Supabase, and the runner reads and writes the same database.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert

from app.config import get_settings
from app.db import Scope, dispose_engine, new_session
from app.models import DashboardCache, DashboardCommand, OwnerClaim, RateLimit, RunnerState, User
from app.security import create_access_token, hash_password

log = logging.getLogger("acos.serverless")

API_PREFIX = "/api/v1"
# Paths the dashboard reads on most screens, fetched ahead of time so the first look is instant.
USER_PATHS = ("/auth/me", "/companies", "/approvals", "/system/overview", "/system/status", "/integrations/github",
              "/integrations/stripe")
COMPANY_PATHS = ("", "/overview", "/agents", "/approvals", "/audit", "/builds", "/decisions", "/departments",
                 "/finance", "/launches", "/memory", "/messages", "/opportunities", "/products", "/revenue", "/sources",
                 "/tasks", "/tools")
LAUNCH_PATHS = ("/metrics?days=30", "/signups", "/drafts", "/preview")
# The same rule as acos_dashboard_path_ok() in migration 0005, checked again here.
PATH_RE = re.compile(r"^/[A-Za-z0-9/_.,=&%?:~-]*$")
MAX_BODY_CHARS = 2_000_000
REFRESH_CONCURRENCY = 6  # pages fetched at once when refreshing the cache (the pool has 5 + 10 connections)
KEEP_WANTED = timedelta(days=7)


def path_allowed(path: str) -> bool:
    if not path or len(path) > 500 or not PATH_RE.match(path) or ".." in path or "//" in path:
        return False
    if re.match(r"^/(public|health)(/|$|\?)", path) or re.search(r"/events(/|$|\?)", path):
        return False
    return not re.match(r"^/auth(/|$|\?)", path) or path == "/auth/me"


def code_hash(code: str) -> str:
    return hashlib.sha256(code.strip().encode()).hexdigest()


async def _sign_in_exists(session, auth_id: uuid.UUID) -> bool | None:  # noqa: ANN001
    """Whether a Supabase Auth account still exists, through acos_ops.auth_user_exists() from the project's setup
    SQL (docs/SERVERLESS.md); None when the project does not have that function (or outside Supabase)."""
    if await session.scalar(text("SELECT to_regprocedure('acos_ops.auth_user_exists(uuid)') IS NOT NULL")):
        try:
            async with session.begin_nested():  # a failing call is rolled back without ending the claims' transaction
                return bool(await session.scalar(text("SELECT acos_ops.auth_user_exists(:id)"), {"id": auth_id}))
        except Exception:  # noqa: BLE001 - e.g. no permission: treat it like an older setup
            log.warning("acos_ops.auth_user_exists() failed")
    return None


class Runner:
    def __init__(self, *, budget: float = 1200, linger: float = 240, poll: float = 3, max_wait: float = 600,
                 beat: float = 15, owner_window: float = 90, run_url: str = "", worker: Any = None, app: Any = None):
        self.budget = budget        # seconds this run may take
        self.linger = linger        # seconds to stay after the owner's last change, for their next one
        self.poll = poll            # seconds between looks at the queue while waiting
        self.max_wait = max_wait    # longest wait for a task scheduled later before leaving it to the next run
        self.beat = beat            # seconds between reports while the run lasts (the dashboard allows 45)
        # The owner counts as present for this long after their dashboard last asked for the agents' status (it asks
        # every 8 to 30 seconds while open and visible). While they are, the run stays, and the next one follows it.
        self.owner_window = owner_window
        self.run_url = run_url
        if worker is None:
            from app.orchestration.worker import Worker
            worker = Worker(worker_id="serverless-runner")
        self.worker = worker
        if app is None:
            from app.main import app
        self._transport = httpx.ASGITransport(app=app)
        self.stats = {"claims": 0, "commands": 0, "tasks": 0, "refreshes": 0}
        self.more_work = False
        self._last_activity = time.monotonic()  # the owner's last change
        self._last_refresh = 0.0
        self._dirty = True  # the dashboard's cache is behind

    # --- the run ------------------------------------------------------------------------------------------------

    async def run(self) -> dict[str, int]:
        started = time.monotonic()
        self._last_activity, self._last_refresh, self._dirty = started, 0.0, True  # refresh at least once per run
        await self._mark_started()
        await self._housekeeping()
        try:
            await self.worker.engine.recover_stale()
        except Exception:
            log.exception("could not recover stale tasks")
        await self.worker.sync_revenue()  # each run reads new payments from Stripe (there is no webhook)
        stop_reporting = asyncio.Event()
        reporting = asyncio.create_task(self._keep_reporting_in(stop_reporting))
        try:
            while True:
                await self._heartbeat()
                acted = await self._serve_owner()
                worked = await self._work_and_serve(deadline=started + self.budget)
                now = time.monotonic()
                if worked:
                    self._dirty = True
                # Also every so often while the run lasts: signups and visits arrive without going through here.
                if (self._dirty and (acted or not worked or now - self._last_refresh > 20)) \
                        or now - self._last_refresh > 30:
                    await self._refresh()
                remaining = started + self.budget - time.monotonic()
                if remaining <= 0:
                    break
                if worked:
                    continue  # more may be runnable right away
                due = await self.worker.next_due_in()
                if due is not None and due <= min(remaining, self.max_wait):
                    await asyncio.sleep(max(0.2, min(self.poll, due)))
                    continue
                if time.monotonic() - self._last_activity < self.linger or await self.owner_present():
                    await asyncio.sleep(self.poll)
                    continue
                break
            due = await self.worker.next_due_in()
            # The workflow starts the next run with its own token, so the owner's dashboard keeps working without
            # a wake-up token for as long as they have it open.
            self.more_work = (due is not None and due < self.max_wait) or await self.owner_present()
        finally:
            if self._dirty:
                await self.refresh_cache()
            stop_reporting.set()
            await reporting
            await self._mark_finished()
        # A change sent while this run was finishing found it still reporting in, so the database did not wake a new
        # run for it. Ask the workflow to start one (it can, with its own token, even with no wake-up token).
        if not self.more_work and await self.pending():
            self.more_work = True
            await self._state(woken_at=func.now())
        return self.stats

    async def owner_present(self) -> bool:
        """Whether the owner's dashboard asked for the agents' status in the last ``owner_window`` seconds."""
        if self.owner_window <= 0:
            return False
        async with new_session(Scope(system=True)) as session:
            seen = (await session.execute(select(
                RunnerState.owner_seen_at >= func.now() - timedelta(seconds=self.owner_window)))).scalar()
        return bool(seen)

    async def _keep_reporting_in(self, stop: asyncio.Event) -> None:
        """Report in on a steady beat for the whole run: the dashboard calls the agents asleep after 45 seconds of
        silence (and tries to wake them), whatever the run is busy with (a long task, a cache refresh)."""
        while True:
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.beat)
                return
            except TimeoutError:
                pass
            try:
                await self._heartbeat()
            except Exception:
                log.warning("could not report in")

    async def _serve_owner(self) -> int:
        """Link accounts and carry out the owner's changes; returns how many there were."""
        acted = await self.process_claims() + await self.process_commands() + await self._unfetched()
        if acted:
            self._last_activity = time.monotonic()
            self._dirty = True
        return acted

    async def _refresh(self) -> None:
        self._dirty = False  # a change made while refreshing marks it again
        await self.refresh_cache()
        self._last_refresh = time.monotonic()

    async def _work_and_serve(self, deadline: float) -> bool:
        """Run due tasks, and keep serving the owner while they run.

        One task can take minutes (a slow model, a long answer). Meanwhile the run keeps reporting in, carries out
        the owner's changes and refreshes what the dashboard shows, so the dashboard doesn't look stuck.
        """
        done = asyncio.Event()

        async def serve_meanwhile() -> None:
            while True:
                try:
                    await asyncio.wait_for(done.wait(), timeout=self.poll)
                    return
                except TimeoutError:
                    pass
                try:
                    await self._heartbeat()
                    acted = await self._serve_owner()
                    since = time.monotonic() - self._last_refresh
                    if (self._dirty and (acted or since > 10)) or since > 30:
                        await self._refresh()
                except Exception:
                    log.exception("could not serve the owner while agents work")

        helper = asyncio.create_task(serve_meanwhile())
        try:
            return await self._work(deadline)
        finally:
            done.set()
            await helper

    async def _work(self, deadline: float, slice_seconds: float = 30) -> bool:
        """Run due tasks for up to slice_seconds (then come back to the owner's changes)."""
        end = min(deadline, time.monotonic() + slice_seconds)
        worked = False
        while time.monotonic() < end:
            try:
                if not await self.worker.run_once():
                    break
            except Exception:
                log.exception("task loop error")
                break
            worked = True
            self.stats["tasks"] += 1
        return worked

    # --- owner accounts -----------------------------------------------------------------------------------------

    async def process_claims(self) -> int:
        """Link Supabase Auth accounts that typed the registration code to ACOS users (creating them if needed)."""
        settings = get_settings()
        async with new_session(Scope(system=True)) as session:
            claims = (await session.execute(
                select(OwnerClaim).where(OwnerClaim.status == "pending").order_by(OwnerClaim.created_at)
                .limit(20).with_for_update(skip_locked=True)
            )).scalars().all()
            for claim in claims:
                claim.processed_at = datetime.now(UTC)
                if not settings.registration_code.strip():
                    claim.status, claim.error = "rejected", (
                        "This ACOS has no registration code yet. Add the REGISTRATION_CODE secret to the "
                        "repository (docs/SERVERLESS.md), then try again.")
                    continue
                if not hmac.compare_digest(claim.code_hash, code_hash(settings.registration_code)):
                    claim.status, claim.error = "rejected", "That registration code is not right."
                    continue
                user = (await session.execute(select(User).where(User.auth_id == claim.auth_id))).scalar_one_or_none()
                if user is None:
                    user = (await session.execute(
                        select(User).where(func.lower(User.email) == claim.email.lower())
                    )).scalar_one_or_none()
                    if user is not None and user.auth_id is not None:
                        # Another sign-in has this account. It moves to the new one only once the old one was
                        # deleted from Supabase Auth (an owner who deleted their account and signed up again):
                        # nobody can take over a sign-in that still works, even with the registration code.
                        if await _sign_in_exists(session, user.auth_id) is not False:
                            claim.status, claim.error = "rejected", (
                                "An ACOS account with this email is already linked to another sign-in. Sign in "
                                "with that one, or delete it in Supabase (Authentication → Users) and try again.")
                            continue
                        log.info("moved a dashboard account to a new sign-in: the old one was deleted")
                    if user is None:
                        # Signing in happens through Supabase Auth; the password here is random and never used.
                        user = User(email=claim.email.lower(), password_hash=hash_password(secrets.token_urlsafe(32)))
                        session.add(user)
                    user.auth_id = claim.auth_id
                claim.status, claim.error = "linked", ""
                log.info("linked a dashboard account")
            await session.commit()
        self.stats["claims"] += len(claims)
        return len(claims)

    # --- the owner's changes ------------------------------------------------------------------------------------

    async def process_commands(self) -> int:
        done = 0
        while True:
            async with new_session(Scope(system=True)) as session:
                command = (await session.execute(
                    select(DashboardCommand).where(DashboardCommand.status == "pending")
                    .order_by(DashboardCommand.created_at).limit(1).with_for_update(skip_locked=True)
                )).scalar_one_or_none()
                if command is None:
                    break
                if command.method not in ("POST", "PUT", "PATCH", "DELETE") or not path_allowed(command.path):
                    status, body = 400, json.dumps({"detail": "Invalid request"})
                else:
                    status, _, body = await self._call(command.user_id, command.method, command.path, command.body)
                command.status, command.response_status = "done", status
                command.response_body = body[:MAX_BODY_CHARS]
                command.body = None  # it may hold a token (connecting GitHub): keep it no longer than needed
                command.finished_at = datetime.now(UTC)
                await session.commit()
            done += 1
        self.stats["commands"] += done
        return done

    async def pending(self) -> int:
        """Account links and dashboard changes waiting for a run."""
        async with new_session(Scope(system=True)) as session:
            commands = await session.scalar(
                select(func.count()).select_from(DashboardCommand).where(DashboardCommand.status == "pending"))
            claims = await session.scalar(
                select(func.count()).select_from(OwnerClaim).where(OwnerClaim.status == "pending"))
        return (commands or 0) + (claims or 0)

    async def _call(self, user_id: uuid.UUID, method: str, path: str,
                    body: Any = None) -> tuple[int, str, str]:
        """Call the ACOS API in this process as the given user: (status, content type, body)."""
        headers = {"Authorization": f"Bearer {create_access_token(user_id)}"}
        kwargs: dict[str, Any] = {"headers": headers}
        if body is not None:
            kwargs["json"] = body
        async with httpx.AsyncClient(transport=self._transport, base_url="http://acos.internal",
                                     timeout=120) as client:
            try:
                response = await client.request(method, API_PREFIX + path, **kwargs)
            except Exception:
                log.exception("API call failed")
                return 500, "application/json", json.dumps({"detail": "The runner could not complete this"})
        content_type = response.headers.get("content-type", "").split(";")[0][:100]
        return response.status_code, content_type, response.text

    # --- what the dashboard reads -------------------------------------------------------------------------------

    async def _unfetched(self) -> int:
        """Whether the dashboard asked for something not cached yet (counts as the owner being active)."""
        async with new_session(Scope(system=True)) as session:
            return int(bool((await session.execute(
                select(DashboardCache.path).where(DashboardCache.status.is_(None)).limit(1))).first()))

    async def refresh_cache(self) -> None:
        started = datetime.now(UTC)
        async with new_session(Scope(system=True)) as session:
            await session.execute(delete(DashboardCache).where(
                DashboardCache.wanted_at < datetime.now(UTC) - KEEP_WANTED))
            users = (await session.execute(
                select(User.id).where(User.auth_id.is_not(None), User.is_active))).scalars().all()
            wanted = (await session.execute(select(DashboardCache.user_id, DashboardCache.path))).all()
            await session.commit()
        for user_id in users:
            paths = {path for uid, path in wanted if uid == user_id}
            await self._refresh_user(user_id, paths)
        await self._state(refreshed_at=started)  # changes finished before this refresh began are now visible
        self.stats["refreshes"] += 1

    async def _refresh_user(self, user_id: uuid.UUID, wanted: Iterable[str]) -> None:
        # Several at a time: each page is a few database round trips, and the database is far from the runner
        # (one after another, a company's pages took a minute).
        limit = asyncio.Semaphore(REFRESH_CONCURRENCY)
        fetches: dict[str, asyncio.Task] = {}

        async def fetch(path: str) -> tuple[int, str, str]:
            async with limit:
                return await self._call(user_id, "GET", path)

        def get(path: str) -> asyncio.Task:
            if path not in fetches:
                fetches[path] = asyncio.create_task(fetch(path))
            return fetches[path]

        async def all_of(paths: Iterable[str]) -> list[tuple[int, str, str]]:
            return list(await asyncio.gather(*(get(path) for path in paths)))

        await all_of([*USER_PATHS, *(path for path in wanted if path_allowed(path))])
        companies = _ids(get("/companies").result())
        await all_of(f"/companies/{company_id}{suffix}" for company_id in companies for suffix in COMPANY_PATHS)
        await all_of(f"/companies/{company_id}/launches/{launch_id}{suffix}" for company_id in companies
                     for launch_id in _ids(get(f"/companies/{company_id}/launches").result())
                     for suffix in LAUNCH_PATHS)
        results = {path: task.result() for path, task in fetches.items()}
        now = datetime.now(UTC)
        rows = [{"user_id": user_id, "path": path, "status": status, "content_type": content_type,
                 "body": body[:MAX_BODY_CHARS], "refreshed_at": now}
                for path, (status, content_type, body) in results.items()]
        async with new_session(Scope(user_id=user_id)) as session:
            for chunk in range(0, len(rows), 200):
                stmt = insert(DashboardCache).values(rows[chunk:chunk + 200])
                await session.execute(stmt.on_conflict_do_update(
                    index_elements=["user_id", "path"],
                    set_={"status": stmt.excluded.status, "content_type": stmt.excluded.content_type,
                          "body": stmt.excluded.body, "refreshed_at": stmt.excluded.refreshed_at}))
            await session.commit()

    # --- bookkeeping --------------------------------------------------------------------------------------------

    async def _mark_started(self) -> None:
        await self._state(started_at=func.now(), heartbeat_at=func.now(), run_url=self.run_url)

    async def _heartbeat(self) -> None:
        await self._state(heartbeat_at=func.now())

    async def _mark_finished(self) -> None:
        # When the workflow is about to start the next run, say so: the dashboard shows "starting" for the minute
        # GitHub takes, rather than calling the agents asleep and trying to wake them.
        await self._state(heartbeat_at=None, finished_at=func.now(),
                          **({"woken_at": func.now()} if self.more_work else {}))

    async def _state(self, **values: Any) -> None:
        async with new_session(Scope(system=True)) as session:
            await session.execute(update(RunnerState).values(**values))
            await session.commit()

    async def _housekeeping(self) -> None:
        now = datetime.now(UTC)
        async with new_session(Scope(system=True)) as session:
            await session.execute(delete(DashboardCommand).where(DashboardCommand.created_at < now - KEEP_WANTED))
            await session.execute(delete(OwnerClaim).where(OwnerClaim.created_at < now - timedelta(days=30)))
            await session.execute(delete(RateLimit).where(
                RateLimit.window_start < now - timedelta(days=1)))
            await session.commit()


def _ids(result: tuple[int, str, str]) -> list[str]:
    status, _, body = result
    if status != 200:
        return []
    try:
        return [str(item["id"]) for item in json.loads(body) if isinstance(item, dict) and "id" in item]
    except (ValueError, TypeError):
        return []


def _configure_logging(quiet: bool) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # Logs of a public repository's workflow runs are public: in quiet mode only warnings and the run summary.
    for name in ("httpx", "httpcore", "sqlalchemy", "alembic"):
        logging.getLogger(name).setLevel(logging.WARNING)
    if quiet:
        logging.getLogger("acos").setLevel(logging.WARNING)
        logging.getLogger("acos.serverless.summary").setLevel(logging.INFO)


async def _main() -> Runner:
    # Tokens only travel inside this process, so a fresh signing key per run is enough when none is configured.
    if not os.environ.get("JWT_SECRET"):
        os.environ["JWT_SECRET"] = secrets.token_urlsafe(48)
    settings = get_settings()
    settings.validate_for_runtime()
    _configure_logging(settings.quiet_logs)
    run_url = ""
    if os.environ.get("GITHUB_RUN_ID"):
        run_url = (f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/"
                   f"{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/{os.environ['GITHUB_RUN_ID']}")
    runner = Runner(budget=float(os.environ.get("RUNNER_BUDGET_SECONDS", "1200")),
                    linger=float(os.environ.get("RUNNER_LINGER_SECONDS", "240")),
                    owner_window=float(os.environ.get("RUNNER_OWNER_SECONDS", "90")), run_url=run_url)
    try:
        await runner.run()
    finally:
        await dispose_engine()
    return runner


def main() -> None:
    runner = asyncio.run(_main())
    logging.getLogger("acos.serverless.summary").info(
        "done: %(claims)s account links, %(commands)s dashboard changes, %(tasks)s agent tasks", runner.stats)
    output = os.environ.get("GITHUB_OUTPUT")
    if output:  # tells the workflow to start another run when tasks are due soon
        with open(output, "a", encoding="utf-8") as fh:
            fh.write(f"more_work={'true' if runner.more_work else 'false'}\n")


if __name__ == "__main__":
    main()
