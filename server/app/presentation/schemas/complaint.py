"""Схемы жалоб, отчётов регулятору и журнала отправки."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.application.services.complaints.documents import Measure


class DirectionRead(BaseModel):
    code: str
    title: str
    description: str


class DirectionListResponse(BaseModel):
    items: list[DirectionRead]


class ComplaintSendRequest(BaseModel):
    post_id: int = Field(..., ge=1, description="Идентификатор угрозы: ID поста")
    measure: Measure = Field(
        ...,
        description="prevention — предотвращение (жалоба администратору/модерации источника); "
        "containment — купирование (жалоба в руководящие органы местной власти)",
    )
    direction: str = Field(..., min_length=1, max_length=64, description="Код деструктивного направления (GET /complaints/directions)")
    comment: str | None = Field(None, max_length=2000, description="Комментарий оператора, попадает в текст жалобы")
    dry_run: bool | None = Field(
        None, description="true — только сформировать и записать в журнал; null — по настройке REPORT_DISPATCH_DRY_RUN"
    )


class RegulatorReportRequest(BaseModel):
    cluster_id: int = Field(..., ge=1, description="Идентификатор угрозы: ID сюжета (связки новостей)")
    direction: str | None = Field(None, max_length=64, description="Код деструктивного направления (необязательно)")
    dry_run: bool | None = Field(
        None, description="true — только сформировать и записать в журнал; null — по настройке REPORT_DISPATCH_DRY_RUN"
    )
    provider: str | None = Field(None, description="LLM-провайдер (по умолчанию активный)")
    model: str | None = None


class DispatchResult(BaseModel):
    log_id: int
    recipient_role: str
    recipient_email: str
    measure: str
    status: str = Field(description="sent | dry_run | failed")
    error: str | None = None


class DispatchResponse(BaseModel):
    kind: str
    threat_type: str
    threat_id: int
    direction: str | None = None
    dry_run: bool
    subject: str
    body: str
    results: list[DispatchResult]


class DispatchLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    kind: str
    threat_type: str
    threat_id: int
    direction: str | None = None
    measure: str
    recipient_role: str
    recipient_email: str
    source_id: int | None = None
    subject: str
    body: str
    status: str
    error: str | None = None
    sent_by_user_id: int | None = None


class DispatchLogListResponse(BaseModel):
    items: list[DispatchLogRead]
    total: int
    skip: int
    limit: int
