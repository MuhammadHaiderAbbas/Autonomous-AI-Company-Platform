"""Live activity stream (server-sent events) built on the audit log."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.db import Scope, new_session
from app.deps import get_current_user_id
from app.models import AuditLog, Company
from app.schemas import AuditOut

router = APIRouter(tags=["events"])

POLL_SECONDS = 1.5
# Identity values can commit out of order, so re-read a small window behind the cursor and de-duplicate.
LOOKBACK = 50
INITIAL_HISTORY = 50


@router.get("/companies/{company_id}/events")
async def company_events(company_id: uuid.UUID, request: Request, after_id: int = 0,
                         user_id: uuid.UUID = Depends(get_current_user_id)) -> StreamingResponse:
    async with new_session(Scope(user_id=user_id)) as session:
        if (await session.execute(select(Company.id).where(Company.id == company_id))).scalar_one_or_none() is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Company not found")

        if after_id == 0:
            # A new connection starts with recent history only, not the whole log.
            recent = (await session.execute(
                select(AuditLog.id).where(AuditLog.company_id == company_id)
                .order_by(AuditLog.id.desc()).offset(INITIAL_HISTORY - 1).limit(1)
            )).scalar_one_or_none()
            after_id = recent - 1 if recent else 0

    async def stream() -> AsyncIterator[str]:
        cursor, sent = after_id, set()
        yield "retry: 3000\n\n"
        while not await request.is_disconnected():
            # A fresh short transaction per poll: never hold a connection open between polls.
            async with new_session(Scope(user_id=user_id, company_id=company_id)) as session:
                rows = (await session.execute(
                    select(AuditLog).where(AuditLog.company_id == company_id,
                                           AuditLog.id > max(after_id, cursor - LOOKBACK))
                    .order_by(AuditLog.id).limit(200)
                )).scalars().all()
            for row in rows:
                if row.id in sent:
                    continue
                sent.add(row.id)
                cursor = max(cursor, row.id)
                data = AuditOut.model_validate(row).model_dump(mode="json")
                yield f"id: {row.id}\nevent: activity\ndata: {json.dumps(data)}\n\n"
            if len(sent) > 5000:
                sent = {i for i in sent if i > cursor - LOOKBACK}
            yield ": keep-alive\n\n"
            await asyncio.sleep(POLL_SECONDS)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
