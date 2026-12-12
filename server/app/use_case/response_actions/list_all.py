"""Журнал мер реагирования (список с фильтрами)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.repositories import list_response_logs
from app.presentation.schemas.response_action import ResponseActionListResponse
from app.use_case.response_actions.common import to_read


async def execute(
    db: AsyncSession,
    *,
    skip: int,
    limit: int,
    action: str | None,
    scenario: str | None,
    status_filter: str | None,
    source_id: int | None,
    date_from: datetime | None,
    date_to: datetime | None,
) -> ResponseActionListResponse:
    rows, total = await list_response_logs(
        db,
        skip=skip,
        limit=limit,
        action=action,
        scenario=scenario,
        status=status_filter,
        source_id=source_id,
        date_from=date_from,
        date_to=date_to,
    )
    return ResponseActionListResponse(items=[to_read(r) for r in rows], total=total, skip=skip, limit=limit)
