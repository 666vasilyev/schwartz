"""Распределение пользователя по группам темперамента/психотипа/потребностей + верификация
участников социальной группы + подгруппы (проект «воздействие»).

Схема работы фронта:
  1. GET /users/{uid}/groups              — последний сохранённый результат;
  2. GET /users/{uid}/groups/recalculate  — рассчитать через LLM и сохранить;
  3. GET /users/{uid}/groups/status        — ход фонового пересчёта;
  4. GET/POST/DELETE /groups/{group_id}/verified              — верифицированные участники группы;
  5. GET /groups/{group_id}/subgroups                          — сводка по подгруппам;
  6. GET /groups/{group_id}/subgroups/{kind}/{code}            — выборка подгруппы (для анализа воздействия).
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.presentation.api.dependencies import get_current_user
from app.presentation.api.routes.vozd import get_vozd_session
from app.presentation.schemas.vozd import VozdGroupVerifyAdd
from app.use_case.vozd import blacklist as bl
from app.use_case.vozd import groups_classification as gc
from app.use_case.vozd import profiling

router = APIRouter(prefix="/api/v1/vozd", tags=["Vozd groups classification"], dependencies=[Depends(get_current_user)])

_UID_PATTERN = r"^(vk|tg|telegram):\d+$"
_GROUP_DOC = "Социальная группа: брать комментарии только из неё (с учётом её чёрных списков). Без параметра — все данные пользователя"


@router.get("/users/{uid}/groups", summary="Последнее сохранённое распределение по группам")
async def groups_cached(
    uid: str = Path(..., pattern=_UID_PATTERN, description="Универсальный ID пользователя: vk:123 или tg:456"),
    group_id: int | None = Query(None, ge=1, description=_GROUP_DOC),
    db: AsyncSession = Depends(get_vozd_session),
) -> dict[str, Any]:
    """Темперамент (601–604, primary + «mixed» если максимум < 0.4), психотип (701–708, может быть
    несколько кодов, один приоритетный или пусто) и потребности (801–810, может быть пусто).
    `computed_at` — дата расчёта, `stale` — после расчёта изменились данные пользователя или промт."""
    platform, external_id = bl.parse_uid(uid)
    user = await profiling.get_user(db, platform, external_id)
    await profiling.check_scope(db, user, group_id)
    return await gc.read_cached(db, user, group_id)


@router.get("/users/{uid}/groups/recalculate", summary="Рассчитать распределение через LLM и сохранить")
async def groups_recalculate(
    uid: str = Path(..., pattern=_UID_PATTERN, description="Универсальный ID пользователя: vk:123 или tg:456"),
    group_id: int | None = Query(None, ge=1, description=_GROUP_DOC),
    wait: bool = Query(True, description="true — дождаться и вернуть результат; false — запустить в фоне (202), ход — GET …/groups/status"),
    max_chars: int = Query(gc.DEFAULT_MAX_CHARS, ge=5000, le=200000, description="Бюджет символов текстов в запросе к LLM (меньше, чем у полного профилирования — здесь нужны грубые числовые оценки, не глубокий анализ)"),
    provider: str | None = Query(None, description="LLM-провайдер (по умолчанию активный)"),
    model: str | None = Query(None),
    db: AsyncSession = Depends(get_vozd_session),
):
    """Тот же собранный датасет пользователя, что и в профилировании, но свой промт
    (`user_groups_classification_system`): LLM отдаёт сырые веса 0..1 по всем 22 кодам,
    пороги применяются в коде (см. use_case/vozd/groups_classification.py). Уже идёт — 409."""
    platform, external_id = bl.parse_uid(uid)
    user = await profiling.get_user(db, platform, external_id)
    await profiling.check_scope(db, user, group_id)
    job = await gc.recalculate(user.id, wait=wait, group_id=group_id, max_chars=max_chars, provider=provider, model=model)
    if not wait:
        return JSONResponse(status_code=202, content=job)
    return await gc.read_cached(db, user, group_id)


@router.get("/users/{uid}/groups/status", summary="Ход пересчёта распределения по группам")
async def groups_status(
    uid: str = Path(..., pattern=_UID_PATTERN, description="Универсальный ID пользователя: vk:123 или tg:456"),
    group_id: int | None = Query(None, ge=1, description=_GROUP_DOC),
    db: AsyncSession = Depends(get_vozd_session),
) -> dict[str, Any]:
    platform, external_id = bl.parse_uid(uid)
    user = await profiling.get_user(db, platform, external_id)
    return gc.job_state(user.id, group_id)


@router.get("/groups/{group_id}/verified", summary="Верифицированные участники группы")
async def verified_list(group_id: int = Path(..., ge=1), db: AsyncSession = Depends(get_vozd_session)) -> dict[str, Any]:
    """Верификация — ручной флаг оператора (участник подтверждён как реально относящийся к этой
    социальной группе); только верифицированные участники учитываются в подгруппах."""
    return await gc.list_verified(db, group_id)


@router.post("/groups/{group_id}/verified", status_code=201, summary="Отметить пользователя верифицированным участником")
async def verified_add(
    body: VozdGroupVerifyAdd, group_id: int = Path(..., ge=1), db: AsyncSession = Depends(get_vozd_session)
) -> dict[str, Any]:
    return await gc.verify_add(db, group_id, body.uid, body.note)


@router.delete("/groups/{group_id}/verified/{uid}", summary="Снять отметку верификации")
async def verified_remove(
    uid: str = Path(..., pattern=r"^(vk|tg|telegram):\d+$"), group_id: int = Path(..., ge=1), db: AsyncSession = Depends(get_vozd_session)
) -> dict[str, Any]:
    return await gc.verify_remove(db, group_id, uid)


@router.get("/groups/{group_id}/subgroups", summary="Сводка по подгруппам темперамента/психотипа/потребностей")
async def subgroups_overview(group_id: int = Path(..., ge=1), db: AsyncSession = Depends(get_vozd_session)) -> dict[str, Any]:
    """Только верифицированные участники; `verified_total`/`classified_total` — сколько из них уже
    распределены (GET …/groups/recalculate для ещё не распределённых)."""
    return await gc.subgroups_overview(db, group_id)


@router.get("/groups/{group_id}/subgroups/{kind}/{code}", summary="Пользователи конкретной подгруппы")
async def subgroups_users(
    group_id: int = Path(..., ge=1),
    kind: str = Path(..., pattern="^(temperament|psychotype|need)$"),
    code: str = Path(...),
    db: AsyncSession = Depends(get_vozd_session),
) -> dict[str, Any]:
    """Например «Пенза — Сангвиник»: kind=temperament, code=602. Это и есть выборка, передаваемая
    дальше на анализ воздействия."""
    return await gc.subgroups_users(db, group_id, kind, code)
