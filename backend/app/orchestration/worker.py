"""Background worker. Run with ``python -m app.orchestration.worker`` (or RUN_WORKER_IN_API=true to run it
inside the API process on single-service free hosting)."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
import uuid

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert

from app.ai.gateway import get_gateway
from app.config import get_settings
from app.db import Scope, dispose_engine, new_session
from app.models import WorkerHeartbeat
from app.orchestration.engine import Engine
from app.research.sources import ResearchClient

log = logging.getLogger("acos.worker")


class Worker:
    def __init__(self, engine: Engine | None = None, worker_id: str | None = None):
        settings = get_settings()
        self.engine = engine or Engine(get_gateway(), ResearchClient(settings))
        self.worker_id = worker_id or f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.poll_seconds = settings.worker_poll_seconds
        self.processed = 0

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

    async def drain(self, max_tasks: int = 200) -> int:
        """Run tasks until none are runnable right now (used by tests and scripts)."""
        count = 0
        while count < max_tasks and await self.run_once():
            count += 1
        return count

    async def run_forever(self, stop: asyncio.Event) -> None:
        log.info("worker %s started", self.worker_id)
        await self.engine.recover_stale()
        ticks = 0
        while not stop.is_set():
            try:
                worked = await self.run_once()
                if not worked:
                    ticks += 1
                    if ticks % 15 == 0:
                        await self.heartbeat(None)
                        await self.engine.recover_stale()
                    try:
                        await asyncio.wait_for(stop.wait(), timeout=self.poll_seconds)
                    except TimeoutError:
                        pass
            except Exception:  # keep the worker alive; the engine records task-level failures itself
                log.exception("worker loop error")
                await asyncio.sleep(self.poll_seconds)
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
