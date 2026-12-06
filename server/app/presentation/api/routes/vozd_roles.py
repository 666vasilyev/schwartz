"""Роль пользователя в сообществе (проект «воздействие»): лидер мнений / генератор
контента / распространитель / активный участник / пассивный участник.

Схема работы фронта:
  1. GET  /groups/{group_id}/users/{uid}/role              — последняя сохранённая роль;
  2. GET  /groups/{group_id}/users/{uid}/role/recalculate  — рассчитать через LLM и сохранить;
  3. GET  /groups/{group_id}/users/{uid}/role/status       — ход фонового пересчёта;
  4. GET  /groups/{group_id}/roles/recalculate                                — пересчитать роли всех участников группы;
  5. GET  /groups/{group_id}/roles/recalculate/status                        — ход массового пересчёта;
  6. GET  /groups/{group_id}/roles                                            — все сохранённые роли, по 5 подгруппам.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.presentation.api.dependencies import get_current_user
from app.presentation.api.routes.vozd import get_vozd_session
from app.use_case.vozd import blacklist as bl
from app.use_case.vozd import profiling, roles

router = APIRouter(prefix="/api/v1/vozd", tags=["Vozd roles"], dependencies=[Depends(get_current_user)])

_UID_PATTERN = r"^(vk|tg|telegram):\d+$"


@router.get("/groups/{group_id}/users/{uid}/role", summary="Последняя рассчитанная роль пользователя в группе")
async def role_cached(
    group_id: int = Path(..., ge=1),
    uid: str = Path(..., pattern=_UID_PATTERN, description="Универсальный ID пользователя: vk:123 или tg:456"),
    db: AsyncSession = Depends(get_vozd_session),
) -> dict[str, Any]:
    """Роль осмысленна только в разрезе конкретной группы, поэтому `group_id` обязателен (в отличие от
    профилирования, где он — опциональный фильтр). Нет роли — `status: not_computed`."""
    platform, external_id = bl.parse_uid(uid)
    user = await profiling.get_user(db, platform, external_id)
    return await roles.read_cached(db, user, group_id)


@router.get("/groups/{group_id}/users/{uid}/role/recalculate", summary="Рассчитать роль через LLM и сохранить")
async def role_recalculate(
    group_id: int = Path(..., ge=1),
    uid: str = Path(..., pattern=_UID_PATTERN, description="Универсальный ID пользователя: vk:123 или tg:456"),
    wait: bool = Query(True, description="true — дождаться и вернуть роль; false — запустить в фоне (202), ход — GET …/role/status"),
    provider: str | None = Query(None, description="LLM-провайдер (по умолчанию активный)"),
    model: str | None = Query(None),
    db: AsyncSession = Depends(get_vozd_session),
):
    """Считает сводку активности пользователя в источниках этой группы (свои посты/репосты и их вовлечённость,
    комментарии, полученные на них ответы), отправляет её с примерами текстов в LLM (промт `user_role_system`),
    сохраняет одну из 5 ролей с уверенностью и обоснованием. Уже идёт — 409, сбой LLM — 502."""
    platform, external_id = bl.parse_uid(uid)
    user = await profiling.get_user(db, platform, external_id)
    job = await roles.recalculate(user.id, group_id, wait=wait, provider=provider, model=model)
    if not wait:
        return JSONResponse(status_code=202, content=job)
    return await roles.read_cached(db, user, group_id)


@router.get("/groups/{group_id}/users/{uid}/role/status", summary="Ход пересчёта роли")
async def role_status(
    group_id: int = Path(..., ge=1),
    uid: str = Path(..., pattern=_UID_PATTERN, description="Универсальный ID пользователя: vk:123 или tg:456"),
    db: AsyncSession = Depends(get_vozd_session),
) -> dict[str, Any]:
    platform, external_id = bl.parse_uid(uid)
    user = await profiling.get_user(db, platform, external_id)
    return roles.job_state(user.id, group_id)


@router.get("/groups/{group_id}/roles/recalculate", summary="Пересчитать роли всех обнаруженных участников группы")
async def roles_recalculate_group(
    group_id: int = Path(..., ge=1),
    provider: str | None = Query(None),
    model: str | None = Query(None),
    db: AsyncSession = Depends(get_vozd_session),
):
    """Запускает в фоне последовательный пересчёт роли для каждого участника, обнаруженного в данных группы
    (авторы постов + комментаторы, с учётом чёрных списков) — тех же, что видны в /groups/{id}/data.
    Всегда асинхронно (202); ход — GET …/roles/recalculate/status."""
    job = await roles.recalculate_group_start(group_id, provider=provider, model=model)
    return JSONResponse(status_code=202, content=job)


@router.get("/groups/{group_id}/roles/recalculate/status", summary="Ход массового пересчёта ролей по группе")
async def roles_recalculate_group_status(group_id: int = Path(..., ge=1)) -> dict[str, Any]:
    return roles.bulk_job_state(group_id)


@router.get("/groups/{group_id}/roles", summary="Сохранённые роли участников группы, разбитые по 5 подгруппам")
async def roles_list(group_id: int = Path(..., ge=1), db: AsyncSession = Depends(get_vozd_session)) -> dict[str, Any]:
    """Подгруппы: лидеры общественного мнения, генераторы контента, распространители информации,
    активные участники дискуссий, пассивные участники — пользователь, которому роль ещё не рассчитана
    (GET …/roles/recalculate), в выдачу не попадает."""
    return await roles.list_roles(db, group_id)
