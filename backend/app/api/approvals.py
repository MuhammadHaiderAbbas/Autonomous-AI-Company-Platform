from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Scope, set_scope
from app.deps import get_current_user_id, user_session
from app.models import Approval, Company
from app.orchestration import lifecycle
from app.schemas import ApprovalDecision, ApprovalOut

router = APIRouter(prefix="/approvals", tags=["approvals"])


@router.get("", response_model=list[ApprovalOut])
async def list_approvals(status_filter: str | None = "pending", session: AsyncSession = Depends(user_session)):
    """Approvals across all of the owner's companies (row-level security limits them to the owner's)."""
    q = select(Approval).order_by(Approval.created_at.desc()).limit(200)
    if status_filter:
        q = q.where(Approval.status == status_filter)
    return (await session.execute(q)).scalars().all()


async def _decide(approval_id: uuid.UUID, approve: bool, body: ApprovalDecision, session: AsyncSession,
                  user_id: uuid.UUID) -> Approval:
    approval = (await session.execute(select(Approval).where(Approval.id == approval_id).with_for_update())
                ).scalar_one_or_none()
    if approval is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Approval not found")
    await set_scope(session, Scope(user_id=user_id, company_id=approval.company_id))
    company = (await session.execute(select(Company).where(Company.id == approval.company_id).with_for_update())
               ).scalar_one()
    await lifecycle.resolve_approval(session, approval, company, user_id, approve, body.note, body.amount)
    await session.commit()
    return approval


@router.post("/{approval_id}/approve", response_model=ApprovalOut)
async def approve(approval_id: uuid.UUID, body: ApprovalDecision | None = None,
                  session: AsyncSession = Depends(user_session), user_id: uuid.UUID = Depends(get_current_user_id)):
    return await _decide(approval_id, True, body or ApprovalDecision(), session, user_id)


@router.post("/{approval_id}/reject", response_model=ApprovalOut)
async def reject(approval_id: uuid.UUID, body: ApprovalDecision | None = None,
                 session: AsyncSession = Depends(user_session), user_id: uuid.UUID = Depends(get_current_user_id)):
    return await _decide(approval_id, False, body or ApprovalDecision(), session, user_id)
