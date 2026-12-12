"""Профиль пользователя по категориям ценностей/интересов + редактор реестра лемм (проект «воздействие»).

Схема работы фронта:
  — редактор реестра (общий на весь vozd):
      GET    /values/categories                              — список категорий с числом лемм;
      POST   /values/categories                               — добавить категорию;
      DELETE /values/categories/{category_id}                 — удалить категорию целиком (вместе с её леммами);
      GET    /values/categories/{category_id}/lemmas          — леммы категории (поиск + пагинация);
      POST   /values/categories/{category_id}/lemmas          — добавить леммы (оператором);
      DELETE /values/categories/{category_id}/lemmas/{lemma_id} — убрать лемму из категории;
  — профиль пользователя:
      GET /users/{uid}/values              — последний рассчитанный профиль;
      GET /users/{uid}/values/recalculate  — рассчитать заново (словарный метод + LLM для новых лемм);
      GET /users/{uid}/values/status        — ход фонового пересчёта.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.presentation.api.dependencies import get_current_user
from app.presentation.api.routes.vozd import get_vozd_session
from app.presentation.schemas.vozd import VozdValueCategoryCreate, VozdValueLemmasAdd
from app.use_case.vozd import blacklist as bl
from app.use_case.vozd import profiling, values

router = APIRouter(prefix="/api/v1/vozd", tags=["Vozd values"], dependencies=[Depends(get_current_user)])

_UID_PATTERN = r"^(vk|tg|telegram):\d+$"
_GROUP_DOC = "Социальная группа: тексты только из неё (с учётом чёрных списков). Без параметра — все данные пользователя"


@router.get("/values/categories", summary="Список категорий ценностей/интересов")
async def categories_list(db: AsyncSession = Depends(get_vozd_session)) -> dict[str, Any]:
    return await values.list_categories(db)


@router.post("/values/categories", status_code=201, summary="Добавить категорию")
async def categories_create(body: VozdValueCategoryCreate, db: AsyncSession = Depends(get_vozd_session)) -> dict[str, Any]:
    return await values.create_category(db, body.name)


@router.delete("/values/categories/{category_id}", summary="Удалить категорию (вместе со всеми её леммами)")
async def categories_delete(category_id: int = Path(..., ge=1), db: AsyncSession = Depends(get_vozd_session)) -> dict[str, Any]:
    return await values.delete_category(db, category_id)


@router.get("/values/categories/{category_id}/lemmas", summary="Леммы категории")
async def lemmas_list(
    category_id: int = Path(..., ge=1),
    q: str | None = Query(None, max_length=255, description="Поиск по тексту леммы; без q — все леммы категории"),
    skip: int = Query(0, ge=0, description="Сколько лемм пропустить (для постраничной выдачи)"),
    limit: int = Query(100, ge=1, le=500, description="Сколько лемм вернуть за раз"),
    db: AsyncSession = Depends(get_vozd_session),
) -> dict[str, Any]:
    return await values.list_lemmas(db, category_id, q=q, skip=skip, limit=limit)


@router.post("/values/categories/{category_id}/lemmas", summary="Добавить леммы в категорию")
async def lemmas_add(
    body: VozdValueLemmasAdd, category_id: int = Path(..., ge=1), db: AsyncSession = Depends(get_vozd_session)
) -> dict[str, Any]:
    return await values.add_lemmas(db, category_id, body.lemmas, source="operator")


@router.delete("/values/categories/{category_id}/lemmas/{lemma_id}", summary="Убрать лемму из категории")
async def lemmas_remove(
    category_id: int = Path(..., ge=1), lemma_id: int = Path(..., ge=1), db: AsyncSession = Depends(get_vozd_session)
) -> dict[str, Any]:
    return await values.remove_lemma(db, category_id, lemma_id)


@router.get("/users/{uid}/values", summary="Последний рассчитанный профиль по категориям")
async def values_cached(
    uid: str = Path(..., pattern=_UID_PATTERN, description="Универсальный ID пользователя: vk:123 или tg:456"),
    group_id: int | None = Query(None, ge=1, description=_GROUP_DOC),
    db: AsyncSession = Depends(get_vozd_session),
) -> dict[str, Any]:
    """`scores` — доля упоминаний каждой категории среди всех слов пользователя; `tags` — те же
    категории, отсортированные по убыванию score (как короткий тег-лист, например для отображения
    «Иван Жопин — [tags]»). Нет профиля — `status: not_computed`."""
    platform, external_id = bl.parse_uid(uid)
    user = await profiling.get_user(db, platform, external_id)
    await profiling.check_scope(db, user, group_id)
    return await values.read_cached(db, user, group_id)


@router.get("/users/{uid}/values/recalculate", summary="Рассчитать профиль по категориям")
async def values_recalculate(
    uid: str = Path(..., pattern=_UID_PATTERN, description="Универсальный ID пользователя: vk:123 или tg:456"),
    group_id: int | None = Query(None, ge=1, description=_GROUP_DOC),
    wait: bool = Query(True, description="true — дождаться и вернуть профиль; false — запустить в фоне (202), ход — GET …/values/status"),
    provider: str | None = Query(None, description="LLM-провайдер для классификации новых лемм (по умолчанию активный)"),
    model: str | None = Query(None),
    db: AsyncSession = Depends(get_vozd_session),
):
    """Токенизирует и лемматизирует тексты пользователя (поля профиля, посты, комментарии), считает
    совпадения с реестром лемм по категориям; незнакомые часто встречающиеся леммы (до 25 за прогон)
    отдаёт на классификацию LLM и пополняет реестр. Уже идёт — 409, профиль всё равно не теряется при сбое."""
    platform, external_id = bl.parse_uid(uid)
    user = await profiling.get_user(db, platform, external_id)
    await profiling.check_scope(db, user, group_id)
    job = await values.recalculate(user.id, group_id, wait=wait, provider=provider, model=model)
    if not wait:
        return JSONResponse(status_code=202, content=job)
    return await values.read_cached(db, user, group_id)


@router.get("/users/{uid}/values/status", summary="Ход пересчёта профиля по категориям")
async def values_status(
    uid: str = Path(..., pattern=_UID_PATTERN, description="Универсальный ID пользователя: vk:123 или tg:456"),
    group_id: int | None = Query(None, ge=1, description=_GROUP_DOC),
    db: AsyncSession = Depends(get_vozd_session),
) -> dict[str, Any]:
    platform, external_id = bl.parse_uid(uid)
    user = await profiling.get_user(db, platform, external_id)
    return values.job_state(user.id, group_id)
