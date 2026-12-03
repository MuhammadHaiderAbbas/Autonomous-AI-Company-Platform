"""Append-only audit trail. Every meaningful action by a user, agent or the system is recorded."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog


def audit(
    session: AsyncSession,
    *,
    action: str,
    company_id: uuid.UUID | None,
    actor_type: str,
    actor_id: uuid.UUID | None = None,
    actor_name: str = "",
    resource_type: str | None = None,
    resource_id: uuid.UUID | str | None = None,
    summary: str = "",
    metadata: dict[str, Any] | None = None,
) -> None:
    session.add(
        AuditLog(
            company_id=company_id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_name=actor_name[:120],
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id) if resource_id else None,
            summary=summary[:2000],
            metadata_=metadata or {},
        )
    )
