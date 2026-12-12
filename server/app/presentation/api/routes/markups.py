"""
Markups API — /api/v1/markups: хранилище размеченных текстов (вкладка «Разметка»).

Эндпоинты:
  POST   /api/v1/markups        — сохранить размеченный текст (title, text с тегами <n><ana id=…, tag='…'>…</n> как есть)
  GET    /api/v1/markups        — список сохранённых (без текстов): q — поиск по названию, mine — только мои
  GET    /api/v1/markups/{id}   — открыть для просмотра/редактирования (text как есть + plain_text, annotations, warnings, revision)
  PATCH  /api/v1/markups/{id}   — сохранить правки (частично; expected_revision — защита от перезаписи)
  DELETE /api/v1/markups/{id}   — удалить
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.orm.models import User
from app.presentation.api.dependencies import get_current_user, get_session
from app.presentation.schemas.markup import (
    MarkupCreateRequest,
    MarkupListResponse,
    MarkupRead,
    MarkupUpdateRequest,
)
from app.use_case.markups import create as create_uc
from app.use_case.markups import delete as delete_uc
from app.use_case.markups import get as get_uc
from app.use_case.markups import list_all as list_uc
from app.use_case.markups import update as update_uc

router = APIRouter(prefix="/api/v1/markups", tags=["Markups"], dependencies=[Depends(get_current_user)])


@router.post("", response_model=MarkupRead, status_code=status.HTTP_201_CREATED, summary="Сохранить размеченный текст")
async def create_markup(
    body: MarkupCreateRequest,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> MarkupRead:
    return await create_uc.execute(db, body, user_id=user.id)


@router.get("", response_model=MarkupListResponse, summary="Список сохранённых размеченных текстов")
async def list_markups(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    q: str | None = Query(None, description="Поиск по названию"),
    mine: bool = Query(False, description="Только созданные мной"),
    db: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> MarkupListResponse:
    return await list_uc.execute(db, skip=skip, limit=limit, q=q, user_id=user.id if mine else None)


@router.get("/{markup_id}", response_model=MarkupRead, summary="Размеченный текст (для просмотра/редактирования)")
async def get_markup(markup_id: int = Path(ge=1), db: AsyncSession = Depends(get_session)) -> MarkupRead:
    return await get_uc.execute(db, markup_id)


@router.patch("/{markup_id}", response_model=MarkupRead, summary="Сохранить правки размеченного текста")
async def patch_markup(
    body: MarkupUpdateRequest,
    markup_id: int = Path(ge=1),
    db: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> MarkupRead:
    return await update_uc.execute(db, markup_id, body, user_id=user.id)


@router.delete("/{markup_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Удалить размеченный текст")
async def delete_markup(markup_id: int = Path(ge=1), db: AsyncSession = Depends(get_session)) -> Response:
    await delete_uc.execute(db, markup_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
