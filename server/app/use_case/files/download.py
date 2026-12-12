"""Скачать файл проекта."""
from __future__ import annotations

from fastapi import HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.storage.project_files import file_path
from app.use_case.files.common import get_or_404


async def execute(db: AsyncSession, project: str, file_id: int) -> FileResponse:
    row = await get_or_404(db, project, file_id)
    path = file_path(project, row.stored_name)
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Файл отсутствует на диске")
    # Всегда attachment: браузер не исполняет и не показывает содержимое (HTML/SVG и т.п.) в нашем origin
    return FileResponse(
        path,
        filename=row.original_name,
        media_type=row.content_type or "application/octet-stream",
        content_disposition_type="attachment",
        headers={"X-Content-Type-Options": "nosniff"},
    )
