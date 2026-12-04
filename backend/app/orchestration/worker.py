"""Background worker. Run with ``python -m app.orchestration.worker`` (or RUN_WORKER_IN_API=true to run it
inside the API process on single-service free hosting)."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
import time
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.ai.gateway import get_gateway
from app.config import get_settings
from app.db import Scope, dispose_engine, new_session
from app.models import Company, Task, WorkerHeartbeat
from app.orchestration.engine import Engine
from app.research.sources import ResearchClient
from app.revenue.sync import sync_due

log = logging.getLogger("acos.worker")

IDLE_AFTER_EMPTY_POLLS = 30
_wake_events: set[asyncio.Event] = set()


def notify_work() -> None:
    """Wake in-process workers now (the API calls this after the owner changes something)."""
    for event in _wake_events:
        event.set()


class Worker:
    def __init__(self, engine: Engine | None = None, worker_id: str | None = None):
        settings = get_settings()
        self.engine = engine or Engine(get_gateway(), ResearchClient(settings))
        self.worker_id = worker_id or f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.poll_seconds = settings.worker_poll_seconds
        self.idle_poll_seconds = max(settings.worker_idle_poll_seconds, self.poll_seconds)
        self.processed = 0
        self._next_revenue_check = 0.0

    async def heartbeat(self, task_id: uuid.UUID | None = None) -> None:
        async with new_session(Scope(system=True)) as session:
            stmt = insert(WorkerHeartbeat).values(
                worker_id=self.worker_id, current_task_id=task_id, processed_count=self.processed
            ).on_conflict_do_update(
                index_elements=["worker_id"],
                set_={"last_seen": func.now(), "current_task_id": task_id, "processed_count": self.processed},
            )
            await session.execute(stmt)
            await session.commit()

    async def run_once(self) -> bool:
        claimed = await self.engine.claim(self.worker_id)
        if claimed is None:
            return False
        task_id, company_id = claimed
        await self.heartbeat(task_id)
        outcome = await self.engine.execute(task_id, company_id)
        self.processed += 1
        log.info("task %s finished: %s", task_id, outcome)
        await self.heartbeat(None)
        return True

    async def sync_revenue(self) -> None:
        """Read new payments, refunds and disputes from Stripe for the companies that sell something. Each company
        is read at most every REVENUE_SYNC_SECONDS (``app/revenue/sync.py``); this only checks who is due."""
        if time.monotonic() < self._next_revenue_check:
            return
        self._next_revenue_check = time.monotonic() + max(30.0, min(300.0, get_settings().revenue_sync_seconds / 2))
        try:
            synced = await sync_due()
            if synced:
                log.info("read revenue from Stripe for %d compan%s", synced, "y" if synced == 1 else "ies")
        except Exception:  # Stripe or the database being unavailable must not stop the worker
            log.exception("revenue sync failed")

    async def drain(self, max_tasks: int = 200) -> int:
        """Run tasks until none are runnable right now (used by tests and scripts)."""
        count = 0
        while count < max_tasks and await self.run_once():
            count += 1
        return count

    async def next_due_in(self) -> float | None:
        """Seconds until the earliest scheduled task of a running company (None when nothing is queued)."""
        async with new_session(Scope(system=True)) as session:
            due = (await session.execute(
                select(func.min(Task.run_after)).join(Company, Company.id == Task.company_id)
                .where(Task.status == "queued", Company.status == "running")
            )).scalar_one_or_none()
        return None if due is None else max(0.0, (due - datetime.now(UTC)).total_seconds())

    async def run_forever(self, stop: asyncio.Event) -> None:
        log.info("worker %s started", self.worker_id)
        wake = asyncio.Event()
        _wake_events.add(wake)
        await self.engine.recover_stale()
        empty = 0
        try:
            while not stop.is_set():
                try:
                    wake.clear()  # a wake-up that arrives while a task runs is kept for the wait below
                    if await self.run_once():
                        empty = 0
                        continue
                    empty += 1
                    await self.sync_revenue()
                    delay = self.poll_seconds
                    idle = empty >= IDLE_AFTER_EMPTY_POLLS and self.idle_poll_seconds > self.poll_seconds
                    if idle or empty % 15 == 0:
                        await self.heartbeat(None)
                        await self.engine.recover_stale()
                    if idle:
                        due = await self.next_due_in()
                        delay = self.idle_poll_seconds if due is None else min(self.idle_poll_seconds,
                                                                               max(self.poll_seconds, due))
                    waiters = [asyncio.ensure_future(stop.wait()), asyncio.ensure_future(wake.wait())]
                    _, pending = await asyncio.wait(waiters, timeout=delay, return_when=asyncio.FIRST_COMPLETED)
                    for waiter in pending:
                        waiter.cancel()
                    if wake.is_set():
                        empty = 0
                except Exception:  # keep the worker alive; the engine records task-level failures itself
                    log.exception("worker loop error")
                    await asyncio.sleep(self.poll_seconds)
        finally:
            _wake_events.discard(wake)
        log.info("worker %s stopped", self.worker_id)


async def _main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    try:
        await Worker().run_forever(stop)
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(_main())
