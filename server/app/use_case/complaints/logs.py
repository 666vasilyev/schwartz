"""Чтение журнала отправки жалоб и отчётов."""
from __future__ import annotations

from datetime import datetime

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.repositories import get_dispatch_log, list_dispatch_logs
from app.presentation.schemas.complaint import DispatchLogListResponse, DispatchLogRead


async def list_all(
    db: AsyncSession,
    *,
    skip: int,
    limit: int,
    kind: str | None,
    threat_type: str | None,
    threat_id: int | None,
    direction: str | None,
    measure: str | None,
    status_filter: str | None,
    recipient_email: str | None,
    date_from: datetime | None,
    date_to: datetime | None,
) -> DispatchLogListResponse:
    rows, total = await list_dispatch_logs(
        db,
        skip=skip,
        limit=limit,
        kind=kind,
        threat_type=threat_type,
        threat_id=threat_id,
        direction=direction,
        measure=measure,
        status=status_filter,
        recipient_email=recipient_email,
        date_from=date_from,
        date_to=date_to,
    )
    return DispatchLogListResponse(
        items=[DispatchLogRead.model_validate(r) for r in rows], total=total, skip=skip, limit=limit
    )


async def get_by_id(db: AsyncSession, log_id: int) -> DispatchLogRead:
    row = await get_dispatch_log(db, log_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Запись журнала не найдена")
    return DispatchLogRead.model_validate(row)
