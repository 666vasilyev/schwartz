"""Репозиторий файлов проектов (stored_files). Все выборки привязаны к проекту."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.orm.models import StoredFile


async def create_stored_file(db: AsyncSession, **fields) -> StoredFile:
    row = StoredFile(**fields)
    db.add(row)
    await db.flush()
    await db.refresh(row)
    return row


async def get_stored_file(db: AsyncSession, project: str, file_id: int) -> StoredFile | None:
    res = await db.execute(select(StoredFile).where(StoredFile.id == file_id, StoredFile.project == project))
    return res.scalar_one_or_none()


async def list_stored_files(
    db: AsyncSession, project: str, *, skip: int, limit: int, q: str | None
) -> tuple[list[StoredFile], int]:
    cond = [StoredFile.project == project]
    if q:
        cond.append(StoredFile.original_name.ilike(f"%{q.strip()}%"))
    total = (await db.execute(select(func.count()).select_from(StoredFile).where(*cond))).scalar_one()
    rows = (
        await db.execute(
            select(StoredFile).where(*cond).order_by(StoredFile.created_at.desc(), StoredFile.id.desc()).offset(skip).limit(limit)
        )
    ).scalars().all()
    return list(rows), int(total)


async def delete_stored_file(db: AsyncSession, row: StoredFile) -> None:
    await db.delete(row)
    await db.flush()
