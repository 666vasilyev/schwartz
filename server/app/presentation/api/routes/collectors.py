"""
Реестр клиентов-сборщиков и шаблон для развёртывания новых (/api/v1/collectors).

Для клиента (Bearer = COLLECTOR_SHARED_SECRET):
  POST /register               — клиент сам сообщает серверу о себе при старте (идемпотентно по name)
  POST /{id}/heartbeat         — «я жив» (раз в минуту)
Для оператора (JWT пользователя):
  GET    /                     — список клиентов (online / last_seen_at)
  POST   /                     — добавить клиента вручную
  GET    /{id}  PATCH /{id}  DELETE /{id}
  GET    /template             — что скачать и как развернуть (инструкции, .env, статус файла образа)
  GET    /template/image       — скачать docker-образ клиента (.tar для docker load)
  GET    /template/vpn-config  — шаблон VPN-конфига (WireGuard, плейсхолдеры)
"""
from __future__ import annotations

import hmac
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.services.collectors import template as tpl
from app.core.config import get_settings
from app.presentation.api.dependencies import get_current_user, get_session
from app.presentation.schemas.collectors import (
    CollectorCreateRequest,
    CollectorListResponse,
    CollectorRead,
    CollectorRegisterRequest,
    CollectorRegisterResponse,
    CollectorTemplateInfo,
    CollectorUpdateRequest,
)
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


# ── для клиента ──────────────────────────────────────────────────────────────
@router.post(
    "/register",
    response_model=CollectorRegisterResponse,
    dependencies=[Depends(require_collector_token)],
    summary="Регистрация клиента-сборщика (вызывает сам клиент при старте)",
)
async def register_collector(body: CollectorRegisterRequest, db: AsyncSession = Depends(get_session)):
    row = await collectors_uc.register(db, body)
    return CollectorRegisterResponse(**collectors_uc.to_read(row).model_dump(), heartbeat_interval_seconds=_HEARTBEAT_SECONDS)


@router.post(
    "/{collector_id}/heartbeat",
    response_model=CollectorRead,
    dependencies=[Depends(require_collector_token)],
    summary="Heartbeat клиента",
)
async def collector_heartbeat(collector_id: int, version: str | None = None, db: AsyncSession = Depends(get_session)):
    return collectors_uc.to_read(await collectors_uc.heartbeat(db, collector_id, version))


# ── шаблон (до /{id}, чтобы «template» не принимался за id) ─────────────────
@router.get(
    "/template",
    response_model=CollectorTemplateInfo,
    dependencies=[Depends(get_current_user)],
    summary="Шаблон сборщика: наличие образа, инструкции, пример .env",
)
async def template_info() -> CollectorTemplateInfo:
    path = Path(get_settings().collector_image_path)
    exists = path.is_file()
    stat = path.stat() if exists else None
    return CollectorTemplateInfo(
        image_available=exists,
        image_filename=path.name,
        image_size_bytes=stat.st_size if stat else None,
        image_modified_at=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc) if stat else None,
        image_download_url="/api/v1/collectors/template/image",
        vpn_template_download_url="/api/v1/collectors/template/vpn-config",
        build_instructions=tpl.BUILD_INSTRUCTIONS,
        deploy_instructions=tpl.DEPLOY_INSTRUCTIONS,
        env_example=tpl.ENV_EXAMPLE,
    )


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


# ── для оператора ────────────────────────────────────────────────────────────
@router.get(
    "",
    response_model=CollectorListResponse,
    dependencies=[Depends(get_current_user)],
    summary="Список клиентов-сборщиков",
)
async def list_collectors(db: AsyncSession = Depends(get_session)) -> CollectorListResponse:
    rows = await collectors_uc.list_all(db)
    return CollectorListResponse(items=[collectors_uc.to_read(r) for r in rows], total=len(rows))


@router.post(
    "",
    response_model=CollectorRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(get_current_user)],
    summary="Добавить клиента-сборщика вручную",
)
async def create_collector(body: CollectorCreateRequest, db: AsyncSession = Depends(get_session)) -> CollectorRead:
    return collectors_uc.to_read(await collectors_uc.create(db, body))


@router.get("/{collector_id}", response_model=CollectorRead, dependencies=[Depends(get_current_user)], summary="Клиент-сборщик")
async def get_collector(collector_id: int, db: AsyncSession = Depends(get_session)) -> CollectorRead:
    return collectors_uc.to_read(await collectors_uc.get(db, collector_id))


@router.patch("/{collector_id}", response_model=CollectorRead, dependencies=[Depends(get_current_user)], summary="Изменить клиента-сборщика")
async def patch_collector(collector_id: int, body: CollectorUpdateRequest, db: AsyncSession = Depends(get_session)) -> CollectorRead:
    return collectors_uc.to_read(await collectors_uc.patch(db, collector_id, body))


@router.delete("/{collector_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(get_current_user)], summary="Удалить клиента-сборщика")
async def delete_collector(collector_id: int, db: AsyncSession = Depends(get_session)) -> Response:
    await collectors_uc.remove(db, collector_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
