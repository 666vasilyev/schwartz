"""Общие хелперы use case'ов подсистемы реагирования."""
from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.services.response_actions.catalog import ResponseAction, get_action
from app.infrastructure.db.orm.models import ResponseActionLog
from app.infrastructure.repositories import get_response_log
from app.presentation.schemas.response_action import ResponseActionRead


def to_read(row: ResponseActionLog) -> ResponseActionRead:
    try:
        spec = get_action(ResponseAction(row.action))
        title, deliverable = spec.title, spec.deliverable
    except ValueError:  # тип убрали из каталога, а в журнале запись осталась
        title, deliverable = None, False
    return ResponseActionRead(
        id=row.id,
        created_at=row.created_at,
        created_by_user_id=row.created_by_user_id,
        action=row.action,
        action_title=title,
        scenario=row.scenario,
        deliverable=deliverable,
        post_ids=list(row.post_ids or []),
        primary_post_id=row.primary_post_id,
        source_id=row.source_id,
        audience=row.audience,
        channel=row.channel,
        tone=row.tone,
        direction=row.direction,
        comment=row.comment,
        prompt_name=row.prompt_name,
        provider=row.provider,
        model=row.model,
        title=row.title,
        body=row.body,
        status=row.status,
        dispatch_log_ids=list(row.dispatch_log_ids or []),
        sent_at=row.sent_at,
    )


async def get_or_404(db: AsyncSession, log_id: int) -> ResponseActionLog:
    row = await get_response_log(db, log_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Запись журнала мер реагирования не найдена")
    return row
