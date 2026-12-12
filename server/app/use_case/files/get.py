"""Метаданные одного файла проекта."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.presentation.schemas.files import StoredFileRead
from app.use_case.files.common import get_or_404, to_read


async def execute(db: AsyncSession, project: str, file_id: int) -> StoredFileRead:
    return to_read(await get_or_404(db, project, file_id))
