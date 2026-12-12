"""
Саморегистрация клиента-сборщика на сервере и heartbeat.

Включается, только если заданы SERVER_URL, COLLECTOR_NAME и COLLECTOR_PUBLIC_URL; иначе клиент
работает как раньше (сервер сам знает его адрес через COLLECTOR_BASE_URL). Сервер недоступен —
повторяем с паузой, клиент от этого не падает.
"""
from __future__ import annotations

import asyncio
import contextlib

import httpx

from app.core.config import Settings
from app.utils.logger import get_logger

logger = get_logger(__name__)

_RETRY_SECONDS = 30
_HTTP_TIMEOUT = 15.0


def is_enabled(settings: Settings) -> bool:
    return bool(settings.server_url.strip() and settings.collector_name.strip() and settings.collector_public_url.strip())


def _headers(settings: Settings) -> dict[str, str]:
    secret = (settings.collector_shared_secret or "").strip()
    return {"Authorization": f"Bearer {secret}"} if secret else {}


async def _register(client: httpx.AsyncClient, settings: Settings) -> dict:
    resp = await client.post(
        f"{settings.server_url.rstrip('/')}/api/v1/collectors/register",
        headers=_headers(settings),
        json={
            "name": settings.collector_name.strip(),
            "base_url": settings.collector_public_url.strip(),
            "platforms": [p.strip() for p in settings.collector_platforms.split(",") if p.strip()],
            "version": settings.collector_version,
            "vpn_address": settings.collector_vpn_address.strip() or None,
        },
    )
    resp.raise_for_status()
    return resp.json()


async def run(settings: Settings) -> None:
    """Регистрируется и шлёт heartbeat до отмены; при потере записи на сервере (404) регистрируется заново."""
    collector_id: int | None = None
    interval = 60
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
        while True:
            try:
                if collector_id is None:
                    data = await _register(client, settings)
                    collector_id = int(data["id"])
                    interval = int(data.get("heartbeat_interval_seconds") or 60)
                    logger.info("collector_registered", collector_id=collector_id, server=settings.server_url)
                else:
                    resp = await client.post(
                        f"{settings.server_url.rstrip('/')}/api/v1/collectors/{collector_id}/heartbeat",
                        headers=_headers(settings),
                        params={"version": settings.collector_version},
                    )
                    if resp.status_code == 404:  # запись удалили на сервере
                        collector_id = None
                        continue
                    resp.raise_for_status()
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — сервер недоступен/отверг: пробуем позже
                collector_id = None
                logger.warning("collector_registration_failed", error=str(exc), retry_in=_RETRY_SECONDS)
                await asyncio.sleep(_RETRY_SECONDS)


def start(settings: Settings) -> asyncio.Task | None:
    if not is_enabled(settings):
        logger.info("collector_registration_disabled", reason="SERVER_URL/COLLECTOR_NAME/COLLECTOR_PUBLIC_URL не заданы")
        return None
    return asyncio.create_task(run(settings), name="collector-registrar")


async def stop(task: asyncio.Task | None) -> None:
    if task is None:
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await task
