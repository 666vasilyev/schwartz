"""Загрузить файл в хранилище проекта."""
from __future__ import annotations

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.repositories import create_stored_file
from app.infrastructure.storage.project_files import delete_file, save_upload
from app.presentation.schemas.files import StoredFileRead
from app.use_case.files.common import to_read


async def execute(
    db: AsyncSession, project: str, file: UploadFile, *, description: str | None, user_id: int | None
) -> StoredFileRead:
    original, stored, size = await save_upload(project, file)
    try:
        row = await create_stored_file(
            db,
            project=project,
            original_name=original,
            stored_name=stored,
            content_type=(file.content_type or None),
            size_bytes=size,
            description=(description or "").strip() or None,
            uploaded_by_user_id=user_id,
        )
        await db.commit()
    except BaseException:
        delete_file(project, stored)  # запись не создалась — не оставляем файл-сироту на диске
        raise
    return to_read(row)
