"""Репозиторий реестра клиентов-сборщиков (collectors)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.orm.models import Collector


async def get_collector(db: AsyncSession, collector_id: int) -> Collector | None:
    res = await db.execute(select(Collector).where(Collector.id == collector_id))
    return res.scalar_one_or_none()


async def get_collector_by_name(db: AsyncSession, name: str) -> Collector | None:
    res = await db.execute(select(Collector).where(Collector.name == name))
    return res.scalar_one_or_none()


async def list_collectors(db: AsyncSession) -> list[Collector]:
    res = await db.execute(select(Collector).order_by(Collector.id))
    return list(res.scalars().all())


async def create_collector(
    db: AsyncSession,
    *,
    name: str,
    base_url: str,
    platforms: list[str],
    registered_via: str,
    version: str | None = None,
    vpn_address: str | None = None,
    description: str | None = None,
    last_seen_at: datetime | None = None,
) -> Collector:
    row = Collector(
        name=name,
        base_url=base_url,
        platforms=platforms,
        registered_via=registered_via,
        version=version,
        vpn_address=vpn_address,
        description=description,
        last_seen_at=last_seen_at,
    )
    db.add(row)
    await db.flush()
    await db.refresh(row)
    return row


async def update_collector(db: AsyncSession, collector_id: int, **fields) -> Collector | None:
    row = await get_collector(db, collector_id)
    if row is None:
        return None
    for key, value in fields.items():
        setattr(row, key, value)
    await db.flush()
    await db.refresh(row)
    return row


async def delete_collector(db: AsyncSession, collector_id: int) -> bool:
    row = await get_collector(db, collector_id)
    if row is None:
        return False
    await db.delete(row)
    await db.flush()
    return True
