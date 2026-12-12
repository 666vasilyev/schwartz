"""Реестр клиентов-сборщиков: регистрация, добавление вручную, список, изменение, heartbeat."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.infrastructure import repositories as repo
from app.infrastructure.db.orm.models import Collector
from app.presentation.schemas.collectors import (
    KNOWN_PLATFORMS,
    CollectorCreateRequest,
    CollectorRead,
    CollectorRegisterRequest,
    CollectorUpdateRequest,
)
from app.utils.logger import get_logger

logger = get_logger(__name__)

_STATUSES = ("active", "disabled")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def to_read(row: Collector) -> CollectorRead:
    """ORM → схема с вычисленным признаком online."""
    online = bool(
        row.last_seen_at
        and row.last_seen_at >= _utcnow() - timedelta(seconds=get_settings().collector_online_seconds)
    )
    return CollectorRead(
        id=row.id,
        name=row.name,
        base_url=row.base_url,
        platforms=list(row.platforms or []),
        status=row.status,
        online=online,
        version=row.version,
        vpn_address=row.vpn_address,
        description=row.description,
        registered_via=row.registered_via,
        created_at=row.created_at,
        last_seen_at=row.last_seen_at,
    )


def _normalize_platforms(platforms: list[str]) -> list[str]:
    cleaned = []
    for p in platforms:
        p = (p or "").strip().lower()
        if p not in KNOWN_PLATFORMS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Неизвестная платформа '{p}'. Допустимо: {', '.join(KNOWN_PLATFORMS)}",
            )
        if p not in cleaned:
            cleaned.append(p)
    if not cleaned:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Нужна хотя бы одна платформа")
    return cleaned


def _normalize_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if not url.lower().startswith(("http://", "https://")):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="base_url должен начинаться с http:// или https://")
    return url


async def register(db: AsyncSession, body: CollectorRegisterRequest) -> Collector:
    """Самостоятельная регистрация: повторный вызов с тем же именем обновляет запись (идемпотентно)."""
    platforms = _normalize_platforms(body.platforms)
    url = _normalize_url(body.base_url)
    row = await repo.get_collector_by_name(db, body.name.strip())
    if row is None:
        row = await repo.create_collector(
            db,
            name=body.name.strip(),
            base_url=url,
            platforms=platforms,
            registered_via="self",
            version=body.version,
            vpn_address=body.vpn_address,
            last_seen_at=_utcnow(),
        )
        logger.info("collector_registered", collector_id=row.id, name=row.name, base_url=url)
    else:
        row = await repo.update_collector(
            db,
            row.id,
            base_url=url,
            platforms=platforms,
            version=body.version,
            vpn_address=body.vpn_address,
            last_seen_at=_utcnow(),
        )
        assert row is not None
        logger.info("collector_reregistered", collector_id=row.id, name=row.name, base_url=url)
    await db.commit()
    return row


async def create(db: AsyncSession, body: CollectorCreateRequest) -> Collector:
    """Ручное добавление оператором (клиент ещё может быть не запущен: last_seen_at пуст)."""
    if await repo.get_collector_by_name(db, body.name.strip()) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Сборщик '{body.name}' уже существует")
    row = await repo.create_collector(
        db,
        name=body.name.strip(),
        base_url=_normalize_url(body.base_url),
        platforms=_normalize_platforms(body.platforms),
        registered_via="manual",
        version=body.version,
        vpn_address=body.vpn_address,
        description=body.description,
    )
    await db.commit()
    return row


async def list_all(db: AsyncSession) -> list[Collector]:
    return await repo.list_collectors(db)


async def get(db: AsyncSession, collector_id: int) -> Collector:
    row = await repo.get_collector(db, collector_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Сборщик не найден")
    return row


async def patch(db: AsyncSession, collector_id: int, body: CollectorUpdateRequest) -> Collector:
    await get(db, collector_id)
    fields = body.model_dump(exclude_unset=True)
    if "base_url" in fields and fields["base_url"] is not None:
        fields["base_url"] = _normalize_url(fields["base_url"])
    if "platforms" in fields and fields["platforms"] is not None:
        fields["platforms"] = _normalize_platforms(fields["platforms"])
    if "status" in fields and fields["status"] not in _STATUSES:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="status: active | disabled")
    row = await repo.update_collector(db, collector_id, **fields)
    assert row is not None
    await db.commit()
    return row


async def remove(db: AsyncSession, collector_id: int) -> None:
    await get(db, collector_id)
    await repo.delete_collector(db, collector_id)
    await db.commit()


async def heartbeat(db: AsyncSession, collector_id: int, version: str | None = None) -> Collector:
    row = await get(db, collector_id)
    fields: dict = {"last_seen_at": _utcnow()}
    if version:
        fields["version"] = version
    row = await repo.update_collector(db, row.id, **fields)
    assert row is not None
    await db.commit()
    return row
