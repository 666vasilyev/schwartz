"""POST /api/v1/response-actions/{id}/send — отправка подготовленного обращения.

Только для типов-обращений (deliverable). appeal_admin → moderation_email первоисточника;
appeal_regulator → local_authority_email первоисточника + копии decision_center_email его категорий.
Каждое письмо пишется в report_dispatch_logs (kind=response_action); запись журнала мер получает
итоговый статус и ссылки на строки отправки.
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.services.complaints.documents import Document, RecipientRole
from app.application.services.response_actions.catalog import ResponseAction, get_action
from app.infrastructure.repositories import get_source_by_id, update_response_log
from app.presentation.schemas.complaint import DispatchResponse
from app.presentation.schemas.response_action import SendRequest
from app.use_case.complaints import dispatch
from app.use_case.response_actions.common import get_or_404
from app.utils.log_events import Events
from app.utils.logger import get_logger

logger = get_logger(__name__)


async def execute(db: AsyncSession, log_id: int, body: SendRequest, *, user_id: int | None) -> DispatchResponse:
    row = await get_or_404(db, log_id)
    try:
        spec = get_action(ResponseAction(row.action))
    except ValueError:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Тип действия больше не поддерживается")
    if not spec.deliverable:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Действие '{spec.title}' — материал для публикации, отправка писем для него не предусмотрена",
        )
    if row.source_id is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="У подборки не определён первоисточник")
    source = await get_source_by_id(db, row.source_id)
    if source is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Первоисточник удалён")

    dry_run = dispatch.resolve_dry_run(body.dry_run)
    dispatch.ensure_mail_ready(dry_run)

    recipients: list[tuple[RecipientRole, str]] = []
    if spec.recipient_role == RecipientRole.MODERATION:
        if not source.moderation_email:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"У источника id={source.id} не указан адрес администрации (moderation_email)",
            )
        recipients.append((RecipientRole.MODERATION, source.moderation_email))
    else:
        if not source.local_authority_email:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"У источника id={source.id} не указан адрес органа местной власти (local_authority_email)",
            )
        recipients.append((RecipientRole.LOCAL_AUTHORITY, source.local_authority_email))
    seen = {email for _, email in recipients}
    centers = sorted({c.decision_center_email for c in source.categories if c.decision_center_email} - seen)

    text = (body.body or row.body).strip()
    document = Document(subject=(body.subject or row.title).strip()[:512], body=text)
    common = dict(
        kind="response_action",
        threat_type="post",
        threat_id=row.primary_post_id or row.post_ids[0],
        direction=row.direction,
        source_id=source.id,
        dry_run=dry_run,
        user_id=user_id,
    )
    results = []
    for role, email in recipients:
        results.append(await dispatch.deliver(db, role=role, email=email, document=document, **common))
    if centers:
        copy = Document(subject=f"Копия: {document.subject}", body=f"Копия для центра принятия решений.\n\n{document.body}")
        for email in centers:
            results.append(await dispatch.deliver(db, role=RecipientRole.DECISION_CENTER, email=email, document=copy, **common))

    failed = [r for r in results if r.status == dispatch.STATUS_FAILED]
    if len(failed) == len(results):
        outcome = dispatch.STATUS_FAILED
    elif dry_run:
        outcome = dispatch.STATUS_DRY_RUN
    else:
        outcome = dispatch.STATUS_SENT
    await update_response_log(
        db,
        row,
        status=outcome,
        dispatch_log_ids=list(row.dispatch_log_ids or []) + [r.log_id for r in results],
        sent_at=None if outcome == dispatch.STATUS_FAILED else datetime.now(tz=timezone.utc),
    )
    await db.commit()
    logger.info(Events.RESPONSE_ACTION_SENT, message="Обращение обработано", log_id=row.id, status=outcome, user_id=user_id)
    if outcome == dispatch.STATUS_FAILED:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Не удалось отправить обращение ни одному адресату (журнал: {[r.log_id for r in results]}): {failed[0].error}",
        )
    return DispatchResponse(
        kind="response_action",
        threat_type="post",
        threat_id=common["threat_id"],
        direction=row.direction,
        dry_run=dry_run,
        subject=document.subject,
        body=document.body,
        results=results,
    )
