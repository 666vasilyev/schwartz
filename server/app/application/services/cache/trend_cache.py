"""
Кеш тяжёлых «трендовых» ответов (GET /clusters/trending,
POST /analyze/lemma/categories/overview, GET /analyze/lemma/trend-candidates).

Зачем: эти запросы тянут кластеры, считают леммы и (для кластеров без названия)
ходят в LLM — десятки секунд на запрос. Данные при этом меняются медленно, поэтому
ответ считается один раз и отдаётся из памяти до `trend_cache_ttl_seconds`
(по умолчанию 3 часа). Для фронта ничего не меняется: те же URL, параметры и формат.

Дизайн:
  • Ключ = имя запроса + ВСЕ параметры (точное совпадение, без нормализации,
    чтобы эхо параметров в ответе осталось таким же, как без кеша).
  • Свежая запись отдаётся сразу. Протухшая считается заново; конкурентные запросы
    на один ключ ждут один расчёт (single-flight), а не запускают N расчётов и N LLM-вызовов.
  • Фоновая задача раз в минуту обновляет записи ЗА ПЕРЕД истечением срока
    (если на них недавно кто-то заходил), поэтому пользователи, как правило,
    не ждут расчёта. Записи, к которым не обращались `trend_cache_idle_drop_seconds`, удаляются.
  • Если пересчёт упал, а есть старое значение — отдаётся оно (лучше устаревшее, чем 5xx).
  • Хранится в памяти процесса (в compose один server) и сбрасывается при рестарте.
"""
from __future__ import annotations

import asyncio
import json
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from app.core.config import get_settings
from app.infrastructure.db.orm.session import AsyncSessionLocal
from app.utils.logger import get_logger

logger = get_logger(__name__)
settings = get_settings()

# compute(db, **params) -> значение (Pydantic-модель ответа)
ComputeFn = Callable[..., Awaitable[Any]]

_TICK_SECONDS = 60.0


@dataclass
class _Entry:
    name: str
    params: dict[str, Any]
    value: Any
    computed_at: float
    last_access: float
    hits: int = 0
    refreshes: int = 0


@dataclass
class _Stats:
    hits: int = 0
    misses: int = 0
    stale_served: int = 0
    refreshes: int = 0
    refresh_errors: int = 0
    last_refresh_at: float | None = None
    evicted: int = 0


@dataclass
class TrendCache:
    _computes: dict[str, ComputeFn] = field(default_factory=dict)
    _entries: "OrderedDict[str, _Entry]" = field(default_factory=OrderedDict)
    _locks: dict[str, asyncio.Lock] = field(default_factory=dict)
    _stats: _Stats = field(default_factory=_Stats)
    _task: asyncio.Task | None = None
    _is_running: bool = False

    # ── Регистрация ───────────────────────────────────────────────────────

    def register(self, name: str, compute: ComputeFn) -> None:
        self._computes[name] = compute

    @staticmethod
    def _key(name: str, params: dict[str, Any]) -> str:
        return name + "|" + json.dumps(params, sort_keys=True, ensure_ascii=False, default=str)

    @property
    def _ttl(self) -> float:
        return float(settings.trend_cache_ttl_seconds)

    def _fresh(self, entry: _Entry, now: float) -> bool:
        return (now - entry.computed_at) < self._ttl

    # ── Чтение ────────────────────────────────────────────────────────────

    async def get_or_compute(self, name: str, params: dict[str, Any], db: Any) -> Any:
        compute = self._computes[name]
        if not settings.trend_cache_enabled:
            return await compute(db, **params)

        key = self._key(name, params)
        now = time.time()
        entry = self._entries.get(key)
        if entry is not None and self._fresh(entry, now):
            self._touch(key, entry, now)
            self._stats.hits += 1
            return entry.value

        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            # пока ждали замок, значение могли пересчитать (запрос-«сосед» или фон)
            now = time.time()
            entry = self._entries.get(key)
            if entry is not None and self._fresh(entry, now):
                self._touch(key, entry, now)
                self._stats.hits += 1
                return entry.value

            self._stats.misses += 1
            try:
                value = await compute(db, **params)
            except Exception as exc:  # noqa: BLE001
                if entry is not None:
                    self._stats.stale_served += 1
                    logger.warning("trend_cache_stale_served", name=name, error=str(exc))
                    self._touch(key, entry, now)
                    return entry.value
                raise
            self._store(key, name, params, value, now)
            return value

    def _touch(self, key: str, entry: _Entry, now: float) -> None:
        entry.last_access = now
        entry.hits += 1
        self._entries.move_to_end(key)

    def _store(self, key: str, name: str, params: dict[str, Any], value: Any, now: float) -> None:
        old = self._entries.get(key)
        self._entries[key] = _Entry(
            name=name, params=params, value=value, computed_at=now, last_access=now,
            hits=old.hits if old else 0, refreshes=old.refreshes if old else 0,
        )
        self._entries.move_to_end(key)
        while len(self._entries) > settings.trend_cache_max_entries:
            evicted_key, _ = self._entries.popitem(last=False)
            self._locks.pop(evicted_key, None)
            self._stats.evicted += 1

    # ── Сброс ─────────────────────────────────────────────────────────────

    def invalidate(self, name: str | None = None) -> int:
        """Сбросить всё (или только записи `name`). Следующий запрос пересчитает."""
        keys = [k for k, e in self._entries.items() if name is None or e.name == name]
        for k in keys:
            self._entries.pop(k, None)
        if keys:
            logger.info("trend_cache_invalidated", name=name, removed=len(keys))
        return len(keys)

    # ── Фоновое обновление ────────────────────────────────────────────────

    def start(self) -> None:
        if self._task is not None:
            return
        if not settings.trend_cache_enabled:
            logger.info("trend_cache_disabled")
            return
        self._is_running = True
        self._task = asyncio.create_task(self._loop(), name="trend_cache_refresher")
        logger.info("trend_cache_started", ttl_seconds=settings.trend_cache_ttl_seconds,
                    max_entries=settings.trend_cache_max_entries)

    async def stop(self) -> None:
        self._is_running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("trend_cache_stopped")

    async def _loop(self) -> None:
        await asyncio.sleep(30.0)  # дать БД и кластеризации подняться
        while self._is_running:
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("trend_cache_tick_failed", error=str(exc))
            await asyncio.sleep(_TICK_SECONDS)

    async def _tick(self) -> None:
        now = time.time()
        # запас, чтобы обновить запись ДО истечения срока
        lead = min(300.0, self._ttl * 0.1)
        for key, entry in list(self._entries.items()):
            if now - entry.last_access > settings.trend_cache_idle_drop_seconds:
                self._entries.pop(key, None)
                self._locks.pop(key, None)
                continue
            if now - entry.computed_at >= self._ttl - lead:
                await self._refresh(key, entry)

    async def _refresh(self, key: str, entry: _Entry) -> None:
        compute = self._computes.get(entry.name)
        if compute is None:
            return
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            current = self._entries.get(key)
            if current is None or time.time() - current.computed_at < self._ttl - min(300.0, self._ttl * 0.1):
                return  # уже обновили запросом
            t0 = time.monotonic()
            async with AsyncSessionLocal() as session:
                try:
                    value = await compute(session, **current.params)
                    await session.commit()
                except Exception as exc:  # noqa: BLE001
                    await session.rollback()
                    self._stats.refresh_errors += 1
                    logger.warning("trend_cache_refresh_failed", name=entry.name, error=str(exc))
                    return
            now = time.time()
            self._store(key, current.name, current.params, value, now)
            self._entries[key].refreshes += 1
            self._stats.refreshes += 1
            self._stats.last_refresh_at = now
            logger.info("trend_cache_refreshed", name=entry.name,
                        elapsed_ms=round((time.monotonic() - t0) * 1000))

    async def refresh_all(self) -> int:
        """Принудительно пересчитать все записи сейчас (для ручного вызова)."""
        done = 0
        for key, entry in list(self._entries.items()):
            before = self._stats.refreshes
            # сделать запись «почти протухшей», чтобы _refresh не пропустил её
            entry.computed_at = 0.0
            await self._refresh(key, entry)
            done += self._stats.refreshes - before
        return done

    # ── Состояние ─────────────────────────────────────────────────────────

    def state(self) -> dict:
        now = time.time()
        return {
            "enabled": settings.trend_cache_enabled,
            "running": self._is_running,
            "ttl_seconds": settings.trend_cache_ttl_seconds,
            "entries": len(self._entries),
            "hits": self._stats.hits,
            "misses": self._stats.misses,
            "stale_served": self._stats.stale_served,
            "refreshes": self._stats.refreshes,
            "refresh_errors": self._stats.refresh_errors,
            "last_refresh_at": self._stats.last_refresh_at,
            "items": [
                {"name": e.name, "age_seconds": round(now - e.computed_at),
                 "hits": e.hits, "refreshes": e.refreshes}
                for e in self._entries.values()
            ],
        }


trend_cache = TrendCache()
