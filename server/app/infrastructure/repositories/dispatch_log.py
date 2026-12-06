"""Репозиторий журнала отправки жалоб и отчётов (report_dispatch_logs). Записи только добавляются."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.orm.models import ReportDispatchLog


async def add_dispatch_log(
    db: AsyncSession,
    *,
    kind: str,
    threat_type: str,
    threat_id: int,
    direction: str | None,
    measure: str,
    recipient_role: str,
    recipient_email: str,
    source_id: int | None,
    subject: str,
    body: str,
    status: str,
    error: str | None = None,
    sent_by_user_id: int | None = None,
) -> ReportDispatchLog:
    row = ReportDispatchLog(
        kind=kind,
        threat_type=threat_type,
        threat_id=threat_id,
        direction=direction,
        measure=measure,
        recipient_role=recipient_role,
        recipient_email=recipient_email,
        source_id=source_id,
        subject=subject,
        body=body,
        status=status,
        error=error,
        sent_by_user_id=sent_by_user_id,
    )
    db.add(row)
    await db.flush()
    await db.refresh(row)
    return row


async def get_dispatch_log(db: AsyncSession, log_id: int) -> ReportDispatchLog | None:
    res = await db.execute(select(ReportDispatchLog).where(ReportDispatchLog.id == log_id))
    return res.scalar_one_or_none()


def _filters(
    stmt,
    *,
    kind: str | None,
    threat_type: str | None,
    threat_id: int | None,
    direction: str | None,
    measure: str | None,
    status: str | None,
    recipient_email: str | None,
    date_from: datetime | None,
    date_to: datetime | None,
):
    cols = ReportDispatchLog
    if kind:
        stmt = stmt.where(cols.kind == kind)
    if threat_type:
        stmt = stmt.where(cols.threat_type == threat_type)
    if threat_id is not None:
        stmt = stmt.where(cols.threat_id == threat_id)
    if direction:
        stmt = stmt.where(cols.direction == direction)
    if measure:
        stmt = stmt.where(cols.measure == measure)
    if status:
        stmt = stmt.where(cols.status == status)
    if recipient_email:
        stmt = stmt.where(cols.recipient_email == recipient_email.strip().lower())
    if date_from is not None:
        stmt = stmt.where(cols.created_at >= date_from)
    if date_to is not None:
        stmt = stmt.where(cols.created_at <= date_to)
    return stmt


async def list_dispatch_logs(
    db: AsyncSession,
    *,
    skip: int = 0,
    limit: int = 50,
    kind: str | None = None,
    threat_type: str | None = None,
    threat_id: int | None = None,
    direction: str | None = None,
    measure: str | None = None,
    status: str | None = None,
    recipient_email: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> tuple[list[ReportDispatchLog], int]:
    flt = dict(
        kind=kind, threat_type=threat_type, threat_id=threat_id, direction=direction, measure=measure,
        status=status, recipient_email=recipient_email, date_from=date_from, date_to=date_to,
    )
    total = int(
        (await db.execute(_filters(select(func.count()).select_from(ReportDispatchLog), **flt))).scalar_one()
    )
    res = await db.execute(
        _filters(select(ReportDispatchLog), **flt)
        .order_by(ReportDispatchLog.created_at.desc(), ReportDispatchLog.id.desc())
        .offset(skip)
        .limit(limit)
    )
    return list(res.scalars().all()), total
