"""Удалить файл проекта (запись и файл на диске)."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.repositories import delete_stored_file
from app.infrastructure.storage.project_files import delete_file
from app.use_case.files.common import get_or_404


async def execute(db: AsyncSession, project: str, file_id: int) -> None:
    row = await get_or_404(db, project, file_id)
    stored_name = row.stored_name
    await delete_stored_file(db, row)
    await db.commit()
    delete_file(project, stored_name)
