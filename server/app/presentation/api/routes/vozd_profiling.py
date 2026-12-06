"""Профилирование пользователя через LLM (проект «воздействие»).

Схема работы фронта:
  1. GET /users/{uid}/profiling              — последний сохранённый профиль (с датой расчёта);
  2. GET /users/{uid}/profiling/recalculate  — рассчитать заново через LLM и сохранить;
  3. GET /users/{uid}/profiling/status       — ход фонового пересчёта.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.presentation.api.dependencies import get_current_user
from app.presentation.api.routes.vozd import get_vozd_session
from app.use_case.vozd import blacklist as bl
from app.use_case.vozd import profiling

router = APIRouter(prefix="/api/v1/vozd", tags=["Vozd profiling"], dependencies=[Depends(get_current_user)])

_UID_PATTERN = r"^(vk|tg|telegram):\d+$"
_GROUP_DOC = "Социальная группа: брать комментарии только из неё (с учётом её чёрных списков). Без параметра — все данные пользователя"


@router.get("/users/{uid}/profiling", summary="Последний рассчитанный профиль пользователя")
async def profile_cached(
    uid: str = Path(..., pattern=_UID_PATTERN, description="Универсальный ID пользователя: vk:123 или tg:456"),
    group_id: int | None = Query(None, ge=1, description=_GROUP_DOC),
    db: AsyncSession = Depends(get_vozd_session),
) -> dict[str, Any]:
    """Сохранённый профиль без вызова LLM: коды классификаторов 601–604, 701–708, 801–810, 901–908, 1001–1010,
    интересы, темы, сферы общения, социальный контекст и оценка достаточности данных; `computed_at` — дата расчёта,
    `stale` — после расчёта изменились данные пользователя или промт. Нет профиля — `status: not_computed`."""
    platform, external_id = bl.parse_uid(uid)
    user = await profiling.get_user(db, platform, external_id)
    await profiling.check_scope(db, user, group_id)
    return await profiling.read_cached(db, user, group_id)


@router.get("/users/{uid}/profiling/recalculate", summary="Рассчитать профиль через LLM и сохранить")
async def profile_recalculate(
    uid: str = Path(..., pattern=_UID_PATTERN, description="Универсальный ID пользователя: vk:123 или tg:456"),
    group_id: int | None = Query(None, ge=1, description=_GROUP_DOC),
    wait: bool = Query(True, description="true — дождаться и вернуть новый профиль; false — запустить в фоне (202), ход — GET …/profiling/status"),
    max_chars: int = Query(profiling.DEFAULT_MAX_CHARS, ge=5000, le=200000, description="Бюджет символов текстов в запросе к LLM: свежие и самые вовлечённые тексты"),
    provider: str | None = Query(None, description="LLM-провайдер (по умолчанию активный)"),
    model: str | None = Query(None),
    db: AsyncSession = Depends(get_vozd_session),
):
    """Собирает данные пользователя (посты, комментарии с контекстом, профиль, подписки, сводка по друзьям из базы),
    отправляет их в LLM с промтом `user_profiling_system`, проверяет ответ и сохраняет в кэш. Ответ — в том же формате,
    что у GET …/profiling. Если расчёт уже идёт — 409. При сбое LLM прежний профиль сохраняется (ответ 502)."""
    platform, external_id = bl.parse_uid(uid)
    user = await profiling.get_user(db, platform, external_id)
    await profiling.check_scope(db, user, group_id)
    job = await profiling.recalculate(
        user.id, wait=wait, group_id=group_id, max_chars=max_chars, provider=provider, model=model
    )
    if not wait:
        return JSONResponse(status_code=202, content=job)
    return await profiling.read_cached(db, user, group_id)


@router.get("/users/{uid}/profiling/status", summary="Ход пересчёта профиля")
async def profile_status(
    uid: str = Path(..., pattern=_UID_PATTERN, description="Универсальный ID пользователя: vk:123 или tg:456"),
    group_id: int | None = Query(None, ge=1, description=_GROUP_DOC),
    db: AsyncSession = Depends(get_vozd_session),
) -> dict[str, Any]:
    """`state`: idle | running | done | failed (в памяти процесса, после рестарта сервера сбрасывается)."""
    platform, external_id = bl.parse_uid(uid)
    user = await profiling.get_user(db, platform, external_id)
    return profiling.job_state(user.id, group_id)
