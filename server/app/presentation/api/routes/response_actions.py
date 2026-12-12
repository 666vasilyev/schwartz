"""
Response actions API — /api/v1/response-actions (подсистема реагирования)

  GET  /catalog        — дерево вариантов ответных действий (сценарий → тип) + справочники параметров
  POST /prepare        — подготовить материал по выбранным новостям (LLM) и записать в журнал мер
  POST /{id}/send      — отправить подготовленное обращение (только appeal_admin / appeal_regulator)
  GET  /               — журнал мер реагирования (фильтры, пагинация)
  GET  /{id}           — одна запись журнала с полным текстом
Промпты типов действий — server/prompts/response_*.txt (правятся через /api/v1/llm/prompts).
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.orm.models import User
from app.presentation.api.dependencies import get_current_user, get_session
from app.presentation.schemas.complaint import DispatchResponse
from app.presentation.schemas.response_action import (
    CatalogResponse,
    PrepareRequest,
    ResponseActionListResponse,
    ResponseActionRead,
    SendRequest,
)
from app.use_case.response_actions import catalog as catalog_uc
from app.use_case.response_actions import get as get_uc
from app.use_case.response_actions import list_all as list_uc
from app.use_case.response_actions import prepare as prepare_uc
from app.use_case.response_actions import send as send_uc

router = APIRouter(
    prefix="/api/v1/response-actions", tags=["Response actions"], dependencies=[Depends(get_current_user)]
)


@router.get("/catalog", response_model=CatalogResponse, summary="Дерево ответных действий и справочники")
async def catalog() -> CatalogResponse:
    return catalog_uc.execute()


@router.post("/prepare", response_model=ResponseActionRead, summary="Подготовить ответное действие по подборке новостей")
async def prepare(
    body: PrepareRequest,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> ResponseActionRead:
    """Один материал на всю подборку (post_ids). Результат сохраняется в журнале (status=generated)."""
    return await prepare_uc.execute(db, body, user_id=user.id)


@router.post("/{log_id}/send", response_model=DispatchResponse, summary="Отправить подготовленное обращение")
async def send(
    body: SendRequest,
    log_id: int = Path(..., ge=1),
    db: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> DispatchResponse:
    """Только для обращений. Без SMTP или при dry_run=true письмо не уходит, но фиксируется в журналах."""
    return await send_uc.execute(db, log_id, body, user_id=user.id)


@router.get("", response_model=ResponseActionListResponse, summary="Журнал мер реагирования")
async def list_log(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    action: str | None = Query(None),
    scenario: str | None = Query(None, description="prevention | containment"),
    status: str | None = Query(None, description="generated | dry_run | sent | failed"),
    source_id: int | None = Query(None),
    date_from: datetime | None = Query(None),
    date_to: datetime | None = Query(None),
    db: AsyncSession = Depends(get_session),
) -> ResponseActionListResponse:
    return await list_uc.execute(
        db,
        skip=skip,
        limit=limit,
        action=action,
        scenario=scenario,
        status_filter=status,
        source_id=source_id,
        date_from=date_from,
        date_to=date_to,
    )


@router.get("/{log_id}", response_model=ResponseActionRead, summary="Запись журнала мер реагирования")
async def get_one(
    log_id: int = Path(..., ge=1), db: AsyncSession = Depends(get_session)
) -> ResponseActionRead:
    return await get_uc.execute(db, log_id)
