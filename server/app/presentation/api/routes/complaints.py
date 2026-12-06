"""
Complaints API — /api/v1/complaints

Эндпоинты:
  GET  /api/v1/complaints/directions         — справочник деструктивных направлений
  POST /api/v1/complaints/send               — жалоба по посту: prevention → администратору источника,
                                               containment → в орган местной власти
  POST /api/v1/complaints/regulator-report   — отчёт (LLM) по связке новостей: на адреса первоисточника
                                               + копия центрам принятия решений его категорий
  GET  /api/v1/complaints/logs               — журнал отправки (фильтры, пагинация)
  GET  /api/v1/complaints/logs/{id}          — одна запись журнала с полным текстом документа
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.services.complaints.directions import list_directions
from app.infrastructure.db.orm.models import User
from app.presentation.api.dependencies import get_current_user, get_session
from app.presentation.schemas.complaint import (
    ComplaintSendRequest,
    DirectionListResponse,
    DirectionRead,
    DispatchLogListResponse,
    DispatchLogRead,
    DispatchResponse,
    RegulatorReportRequest,
)
from app.use_case.complaints import logs as logs_uc
from app.use_case.complaints import regulator_report as regulator_report_uc
from app.use_case.complaints import send_complaint as send_complaint_uc

router = APIRouter(prefix="/api/v1/complaints", tags=["Complaints"], dependencies=[Depends(get_current_user)])


@router.get(
    "/directions",
    response_model=DirectionListResponse,
    summary="Справочник деструктивных направлений",
)
async def directions() -> DirectionListResponse:
    return DirectionListResponse(
        items=[DirectionRead(code=d.code, title=d.title, description=d.description) for d in list_directions()]
    )


@router.post(
    "/send",
    response_model=DispatchResponse,
    summary="Отправить жалобу по посту (предотвращение / купирование)",
)
async def send_complaint(
    body: ComplaintSendRequest,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> DispatchResponse:
    """`measure=prevention` — жалоба администратору источника (`moderation_email`);
    `measure=containment` — жалоба в орган местной власти (`local_authority_email`).
    Нет нужного адреса — 422. Без SMTP или при `dry_run=true` письмо не уходит, но документ
    формируется и записывается в журнал (status=dry_run)."""
    return await send_complaint_uc.execute(db, body, user_id=user.id)


@router.post(
    "/regulator-report",
    response_model=DispatchResponse,
    summary="Отчёт регулятору по связке новостей (LLM) — первоисточнику и центру решений",
)
async def regulator_report(
    body: RegulatorReportRequest,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> DispatchResponse:
    """Первоисточник — источник самого раннего поста сюжета. LLM пишет отчёт по постам сюжета;
    он уходит на `moderation_email` и `local_authority_email` первоисточника, а копия — на
    `decision_center_email` категорий первоисточника. Каждый адресат — отдельная запись журнала."""
    return await regulator_report_uc.execute(db, body, user_id=user.id)


@router.get(
    "/logs",
    response_model=DispatchLogListResponse,
    summary="Журнал отправки жалоб и отчётов",
)
async def list_logs(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
    kind: Literal["complaint", "regulator_report"] | None = Query(None),
    threat_type: Literal["post", "cluster"] | None = Query(None),
    threat_id: int | None = Query(None, ge=1, description="ID поста или сюжета (вместе с threat_type)"),
    direction: str | None = Query(None, description="Код направления"),
    measure: Literal["prevention", "containment"] | None = Query(None),
    status: Literal["sent", "dry_run", "failed"] | None = Query(None),
    recipient_email: str | None = Query(None),
    date_from: datetime | None = Query(None, description="created_at >="),
    date_to: datetime | None = Query(None, description="created_at <="),
    db: AsyncSession = Depends(get_session),
) -> DispatchLogListResponse:
    return await logs_uc.list_all(
        db,
        skip=skip,
        limit=limit,
        kind=kind,
        threat_type=threat_type,
        threat_id=threat_id,
        direction=direction,
        measure=measure,
        status_filter=status,
        recipient_email=recipient_email,
        date_from=date_from,
        date_to=date_to,
    )


@router.get(
    "/logs/{log_id}",
    response_model=DispatchLogRead,
    summary="Запись журнала отправки",
)
async def get_log(
    log_id: int = Path(..., ge=1),
    db: AsyncSession = Depends(get_session),
) -> DispatchLogRead:
    return await logs_uc.get_by_id(db, log_id)
