"""Общая отправка документа одному адресату: письмо (или dry-run) + запись в журнал."""
from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.services.complaints import mailer
from app.application.services.complaints.directions import Direction, get_direction
from app.application.services.complaints.documents import ROLE_MEASURE, Document, RecipientRole
from app.core.config import get_settings
from app.infrastructure.repositories import add_dispatch_log
from app.presentation.schemas.complaint import DispatchResult
from app.utils.log_events import Events
from app.utils.logger import get_logger

logger = get_logger(__name__)

STATUS_SENT = "sent"
STATUS_DRY_RUN = "dry_run"
STATUS_FAILED = "failed"


def resolve_dry_run(requested: bool | None) -> bool:
    return requested if requested is not None else get_settings().report_dispatch_dry_run


def ensure_mail_ready(dry_run: bool) -> None:
    """До формирования документа: боевая отправка без настроенного SMTP — сразу 503."""
    if not dry_run and not mailer.is_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SMTP не настроен: задайте SMTP_HOST и SMTP_FROM или используйте dry_run=true",
        )


def require_direction(code: str) -> Direction:
    direction = get_direction(code)
    if direction is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Неизвестное направление '{code}'; список — GET /api/v1/complaints/directions",
        )
    return direction


async def deliver(
    db: AsyncSession,
    *,
    kind: str,
    threat_type: str,
    threat_id: int,
    direction: str | None,
    role: RecipientRole,
    email: str,
    source_id: int | None,
    document: Document,
    dry_run: bool,
    user_id: int | None,
) -> DispatchResult:
    """Отправляет (или имитирует) письмо и пишет строку журнала. Ошибка SMTP не бросается —
    попадает в журнал со status=failed и в результат; решает вызывающий код."""
    measure = ROLE_MEASURE[role]
    error: str | None = None
    if dry_run:
        outcome = STATUS_DRY_RUN
    else:
        try:
            await mailer.send_mail(to=email, subject=document.subject, body=document.body)
            outcome = STATUS_SENT
        except (mailer.MailSendError, mailer.MailNotConfiguredError) as exc:
            outcome = STATUS_FAILED
            error = str(exc)[:1000]

    row = await add_dispatch_log(
        db,
        kind=kind,
        threat_type=threat_type,
        threat_id=threat_id,
        direction=direction,
        measure=measure.value,
        recipient_role=role.value,
        recipient_email=email,
        source_id=source_id,
        subject=document.subject[:512],
        body=document.body,
        status=outcome,
        error=error,
        sent_by_user_id=user_id,
    )
    event = {
        STATUS_SENT: Events.COMPLAINT_DISPATCH_SENT,
        STATUS_DRY_RUN: Events.COMPLAINT_DISPATCH_DRY_RUN,
        STATUS_FAILED: Events.COMPLAINT_DISPATCH_FAILED,
    }[outcome]
    logger.info(
        event,
        message="Документ обработан",
        log_id=row.id,
        kind=kind,
        threat=f"{threat_type}:{threat_id}",
        direction=direction,
        measure=measure.value,
        recipient_role=role.value,
        recipient=email,
        error=error,
    )
    return DispatchResult(
        log_id=row.id,
        recipient_role=role.value,
        recipient_email=email,
        measure=measure.value,
        status=outcome,
        error=error,
    )
