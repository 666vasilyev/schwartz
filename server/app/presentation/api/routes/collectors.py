"""
Реестр клиентов-сборщиков и шаблон для развёртывания новых (/api/v1/collectors).

Добавить сборщик (Bearer = COLLECTOR_SHARED_SECRET):
  POST /register               — клиент сообщает серверу о себе (идемпотентно по name; повторный
                                  вызов раз в минуту служит heartbeat'ом)
Шаблон сборщика (JWT пользователя):
  GET  /template/image         — скачать docker-образ клиента (.tar для docker load)
  GET  /template/vpn-config    — шаблон VPN-конфига (WireGuard, плейсхолдеры)
Список сборщиков — в существующем GET /api/v1/collection/workers (kind=remote).
"""
from __future__ import annotations

import hmac
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.services.collectors import template as tpl
from app.core.config import get_settings
from app.presentation.api.dependencies import get_current_user, get_session
from app.presentation.schemas.collectors import CollectorRegisterRequest, CollectorRegisterResponse
from app.use_case.collectors import manage as collectors_uc

router = APIRouter(prefix="/api/v1/collectors", tags=["Collectors"])

_HEARTBEAT_SECONDS = 60


async def require_collector_token(request: Request) -> None:
    """Авторизация самого клиента по общему секрету; пустой секрет на сервере — регистрация выключена."""
    expected = (get_settings().collector_shared_secret or "").strip()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Регистрация клиентов выключена: задайте COLLECTOR_SHARED_SECRET на сервере",
        )
    auth = request.headers.get("Authorization") or ""
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if not token or not hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
            headers={"WWW-Authenticate": "Bearer"},
        )


# ── добавить сборщик ─────────────────────────────────────────────────────────
@router.post(
    "/register",
    response_model=CollectorRegisterResponse,
    dependencies=[Depends(require_collector_token)],
    summary="Добавить сборщик (регистрация клиента; повторный вызов обновляет запись и служит heartbeat'ом)",
)
async def register_collector(body: CollectorRegisterRequest, db: AsyncSession = Depends(get_session)):
    row = await collectors_uc.register(db, body)
    return CollectorRegisterResponse(**collectors_uc.to_read(row).model_dump(), heartbeat_interval_seconds=_HEARTBEAT_SECONDS)


# ── шаблон сборщика ──────────────────────────────────────────────────────────
@router.get(
    "/template/image",
    dependencies=[Depends(get_current_user)],
    summary="Скачать docker-образ клиента-сборщика (.tar, docker load -i)",
    response_class=FileResponse,
)
async def download_image() -> FileResponse:
    path = Path(get_settings().collector_image_path)
    if not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Образ ещё не собран. " + tpl.BUILD_INSTRUCTIONS,
        )
    return FileResponse(path, media_type="application/x-tar", filename=path.name)


@router.get(
    "/template/vpn-config",
    dependencies=[Depends(get_current_user)],
    summary="Шаблон VPN-конфига для нового клиента (WireGuard, заготовка)",
)
async def download_vpn_template() -> Response:
    return Response(
        content=tpl.VPN_TEMPLATE,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="collector-vpn.conf.template"'},
    )
