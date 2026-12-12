"""Реестр клиентов-сборщиков: регистрация (она же heartbeat) и список для /collection/workers."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.infrastructure import repositories as repo
from app.infrastructure.db.orm.models import Collector
from app.presentation.schemas.collectors import KNOWN_PLATFORMS, CollectorRead, CollectorRegisterRequest
from app.utils.logger import get_logger

logger = get_logger(__name__)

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


async def list_all(db: AsyncSession) -> list[Collector]:
    return await repo.list_collectors(db)
