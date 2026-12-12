"""Общие хелперы use case'ов файлового хранилища."""
from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.orm.models import StoredFile
from app.infrastructure.repositories import get_stored_file
from app.presentation.schemas.files import StoredFileRead


def to_read(row: StoredFile) -> StoredFileRead:
    return StoredFileRead(
        id=row.id,
        project=row.project,
        original_name=row.original_name,
        content_type=row.content_type,
        size_bytes=row.size_bytes,
        description=row.description,
        uploaded_by_user_id=row.uploaded_by_user_id,
        created_at=row.created_at,
        download_url=f"/api/v1/files/{row.id}/download?project={row.project}",
    )


async def get_or_404(db: AsyncSession, project: str, file_id: int) -> StoredFile:
    """Файл другого проекта для вызывающего «не существует» — изоляция wall/vozd."""
    row = await get_stored_file(db, project, file_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Файл не найден")
    return row
