"""Список файлов проекта."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.repositories import list_stored_files
from app.presentation.schemas.files import StoredFileListResponse
from app.use_case.files.common import to_read


async def execute(db: AsyncSession, project: str, *, skip: int, limit: int, q: str | None) -> StoredFileListResponse:
    rows, total = await list_stored_files(db, project, skip=skip, limit=limit, q=q)
    return StoredFileListResponse(items=[to_read(r) for r in rows], total=total, skip=skip, limit=limit)
