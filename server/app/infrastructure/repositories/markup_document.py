"""Репозиторий размеченных текстов (markup_documents)."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.orm.models import MarkupDocument


async def create_markup(
    db: AsyncSession, *, title: str, text: str, annotations: list, user_id: int | None
) -> MarkupDocument:
    row = MarkupDocument(
        title=title,
        text=text,
        annotations=annotations,
        created_by_user_id=user_id,
        updated_by_user_id=user_id,
    )
    db.add(row)
    await db.flush()
    await db.refresh(row)
    return row


async def get_markup(db: AsyncSession, markup_id: int) -> MarkupDocument | None:
    res = await db.execute(select(MarkupDocument).where(MarkupDocument.id == markup_id))
    return res.scalar_one_or_none()


async def list_markups(
    db: AsyncSession, *, skip: int, limit: int, q: str | None, user_id: int | None
) -> tuple[list[MarkupDocument], int]:
    stmt = select(MarkupDocument)
    count_stmt = select(func.count()).select_from(MarkupDocument)
    if q:
        cond = MarkupDocument.title.ilike(f"%{q.strip()}%")
        stmt, count_stmt = stmt.where(cond), count_stmt.where(cond)
    if user_id is not None:
        cond = MarkupDocument.created_by_user_id == user_id
        stmt, count_stmt = stmt.where(cond), count_stmt.where(cond)
    total = (await db.execute(count_stmt)).scalar_one()
    rows = (
        await db.execute(
            stmt.order_by(MarkupDocument.updated_at.desc(), MarkupDocument.id.desc()).offset(skip).limit(limit)
        )
    ).scalars().all()
    return list(rows), int(total)


async def update_markup(db: AsyncSession, row: MarkupDocument, *, user_id: int | None, **fields) -> MarkupDocument:
    for key, value in fields.items():
        setattr(row, key, value)
    row.revision = (row.revision or 1) + 1
    row.updated_by_user_id = user_id
    await db.flush()
    await db.refresh(row)
    return row


async def delete_markup(db: AsyncSession, row: MarkupDocument) -> None:
    await db.delete(row)
    await db.flush()
