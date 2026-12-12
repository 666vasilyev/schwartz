"""Репозиторий журнала мер реагирования (response_action_logs)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.orm.models import ResponseActionLog


async def add_response_log(db: AsyncSession, **fields) -> ResponseActionLog:
    row = ResponseActionLog(**fields)
    db.add(row)
    await db.flush()
    await db.refresh(row)
    return row


async def get_response_log(db: AsyncSession, log_id: int) -> ResponseActionLog | None:
    res = await db.execute(select(ResponseActionLog).where(ResponseActionLog.id == log_id))
    return res.scalar_one_or_none()


async def update_response_log(db: AsyncSession, row: ResponseActionLog, **fields) -> ResponseActionLog:
    for key, value in fields.items():
        setattr(row, key, value)
    await db.flush()
    await db.refresh(row)
    return row


async def list_response_logs(
    db: AsyncSession,
    *,
    skip: int,
    limit: int,
    action: str | None,
    scenario: str | None,
    status: str | None,
    source_id: int | None,
    date_from: datetime | None,
    date_to: datetime | None,
) -> tuple[list[ResponseActionLog], int]:
    cond = []
    if action:
        cond.append(ResponseActionLog.action == action)
    if scenario:
        cond.append(ResponseActionLog.scenario == scenario)
    if status:
        cond.append(ResponseActionLog.status == status)
    if source_id is not None:
        cond.append(ResponseActionLog.source_id == source_id)
    if date_from:
        cond.append(ResponseActionLog.created_at >= date_from)
    if date_to:
        cond.append(ResponseActionLog.created_at <= date_to)
    total = (await db.execute(select(func.count()).select_from(ResponseActionLog).where(*cond))).scalar_one()
    rows = (
        await db.execute(
            select(ResponseActionLog)
            .where(*cond)
            .order_by(ResponseActionLog.created_at.desc(), ResponseActionLog.id.desc())
            .offset(skip)
            .limit(limit)
        )
    ).scalars().all()
    return list(rows), int(total)
