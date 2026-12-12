"""
Files API — /api/v1/files: хранилище файлов проектов wall и vozd.

Одни и те же ручки для обоих проектов; проект задаётся обязательным query-параметром `project`
(wall | vozd). Файлы проектов лежат в разных директориях, а чужой файл (другой project) недоступен:
по id в «чужом» проекте возвращается 404.

  POST   /api/v1/files?project=…                  — загрузить файл (multipart: file, description?)
  GET    /api/v1/files?project=…                  — список файлов проекта (q — поиск по имени)
  GET    /api/v1/files/{id}?project=…             — метаданные
  GET    /api/v1/files/{id}/download?project=…    — скачать (attachment)
  DELETE /api/v1/files/{id}?project=…             — удалить
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Path, Query, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.orm.models import User
from app.presentation.api.dependencies import get_current_user, get_session
from app.presentation.schemas.files import ProjectName, StoredFileListResponse, StoredFileRead
from app.use_case.files import delete as delete_uc
from app.use_case.files import download as download_uc
from app.use_case.files import get as get_uc
from app.use_case.files import list_all as list_uc
from app.use_case.files import upload as upload_uc

router = APIRouter(prefix="/api/v1/files", tags=["Files"], dependencies=[Depends(get_current_user)])

_PROJECT = Query(..., description="Проект: wall или vozd — определяет, с какими файлами работаем")


@router.post("", response_model=StoredFileRead, status_code=status.HTTP_201_CREATED, summary="Загрузить файл в хранилище проекта")
async def upload_file(
    project: ProjectName = _PROJECT,
    file: UploadFile = File(...),
    description: str | None = Form(None),
    db: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> StoredFileRead:
    return await upload_uc.execute(db, project, file, description=description, user_id=user.id)


@router.get("", response_model=StoredFileListResponse, summary="Список файлов проекта")
async def list_files(
    project: ProjectName = _PROJECT,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    q: str | None = Query(None, description="Поиск по имени файла"),
    db: AsyncSession = Depends(get_session),
) -> StoredFileListResponse:
    return await list_uc.execute(db, project, skip=skip, limit=limit, q=q)


@router.get("/{file_id}", response_model=StoredFileRead, summary="Метаданные файла")
async def get_file(
    file_id: int = Path(ge=1), project: ProjectName = _PROJECT, db: AsyncSession = Depends(get_session)
) -> StoredFileRead:
    return await get_uc.execute(db, project, file_id)


@router.get("/{file_id}/download", response_class=FileResponse, summary="Скачать файл")
async def download_file(
    file_id: int = Path(ge=1), project: ProjectName = _PROJECT, db: AsyncSession = Depends(get_session)
) -> FileResponse:
    return await download_uc.execute(db, project, file_id)


@router.delete("/{file_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Удалить файл")
async def delete_file(
    file_id: int = Path(ge=1), project: ProjectName = _PROJECT, db: AsyncSession = Depends(get_session)
) -> Response:
    await delete_uc.execute(db, project, file_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
