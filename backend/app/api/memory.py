"""Memory endpoints: what a company remembers, searching it, the owner's own notes, and forgetting."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select

from app.audit import audit
from app.deps import CompanyContext, company_context
from app.memory import store
from app.models import Memory
from app.schemas import MemoryCreate, MemoryOut, MemoryUpdate

router = APIRouter(prefix="/companies/{company_id}", tags=["memory"])

Kind = Literal["note", "feedback", "decision", "outcome", "lesson"]
SEARCH_FLOOR = 0.02  # the Memory page shows weaker matches than an agent's prompt does


@router.get("/memory", response_model=list[MemoryOut])
async def memories(q: str | None = Query(None, max_length=500), kind: Kind | None = None,
                   limit: int = Query(100, ge=1, le=500), ctx: CompanyContext = Depends(company_context)):
    """Newest first (pinned on top), or, with ``q``, the closest matches first, as an agent would find them."""
    if q and q.strip():
        return await store.search(ctx.company.id, q.strip(), limit=limit, kind=kind, min_similarity=SEARCH_FLOOR)
    query = select(Memory).order_by(Memory.pinned.desc(), Memory.created_at.desc()).limit(limit)
    if kind:
        query = query.where(Memory.kind == kind)
    return (await ctx.session.execute(query)).scalars().all()


@router.post("/memory", response_model=MemoryOut, status_code=status.HTTP_201_CREATED)
async def add_note(body: MemoryCreate, ctx: CompanyContext = Depends(company_context)):
    """A note from the owner. Agents with the memory.read tool see it when it is relevant (always, when pinned)."""
    memory = store.new_memory(company_id=ctx.company.id, kind="note", source="owner", title=body.title,
                              content=body.content, importance=body.importance, pinned=body.pinned,
                              created_by=ctx.user_id)
    ctx.session.add(memory)
    audit(ctx.session, action="memory.added", company_id=ctx.company.id, actor_type="user", actor_id=ctx.user_id,
          actor_name="Owner", resource_type="memory", resource_id=memory.id, summary=f"Added a note: {memory.title}")
    await ctx.session.commit()
    await ctx.session.refresh(memory)
    return memory


async def _memory(ctx: CompanyContext, memory_id: uuid.UUID) -> Memory:
    memory = await ctx.session.get(Memory, memory_id)
    if memory is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Memory not found")
    return memory


@router.patch("/memory/{memory_id}", response_model=MemoryOut)
async def update_memory(memory_id: uuid.UUID, body: MemoryUpdate, ctx: CompanyContext = Depends(company_context)):
    memory = await _memory(ctx, memory_id)
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    for key, value in changes.items():
        setattr(memory, key, value)
    if changes:
        audit(ctx.session, action="memory.updated", company_id=ctx.company.id, actor_type="user",
              actor_id=ctx.user_id, actor_name="Owner", resource_type="memory", resource_id=memory.id,
              summary=f"Updated memory '{memory.title}': " + ", ".join(f"{k} {v}" for k, v in changes.items()),
              metadata={k: str(v) for k, v in changes.items()})
    await ctx.session.commit()
    await ctx.session.refresh(memory)
    return memory


@router.delete("/memory/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def forget(memory_id: uuid.UUID, ctx: CompanyContext = Depends(company_context)):
    """Forget a memory. The decision, approval or task it came from is kept; only the memory goes."""
    memory = await _memory(ctx, memory_id)
    audit(ctx.session, action="memory.forgotten", company_id=ctx.company.id, actor_type="user",
          actor_id=ctx.user_id, actor_name="Owner", resource_type="memory", resource_id=memory.id,
          summary=f"Forgot: {memory.title}", metadata={"kind": memory.kind, "source": memory.source})
    await ctx.session.delete(memory)
    await ctx.session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
