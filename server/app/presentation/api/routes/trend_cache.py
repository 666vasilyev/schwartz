"""
Служебные ручки кеша трендов (см. application/services/cache/trend_cache.py).

Эндпоинты:
  GET   /api/v1/trend-cache         — состояние кеша (записи, возраст, попадания/промахи)
  POST  /api/v1/trend-cache/clear   — сбросить кеш; следующий запрос пересчитает тренды
"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from app.application.services.cache.trend_cache import trend_cache
from app.presentation.api.dependencies import get_current_user

router = APIRouter(prefix="/api/v1/trend-cache", tags=["TrendCache"], dependencies=[Depends(get_current_user)])


@router.get("", summary="Состояние кеша трендов")
async def trend_cache_state() -> dict:
    return trend_cache.state()


@router.post("/clear", summary="Сбросить кеш трендов (следующий запрос пересчитает)")
async def trend_cache_clear() -> dict:
    return {"removed": trend_cache.invalidate()}
