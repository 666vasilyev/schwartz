"""POST /api/v1/complaints/send — жалоба по посту.

prevention (предотвращение) → moderation_email источника поста (администратор площадки);
containment (купирование) → local_authority_email источника (руководящие органы местной власти).
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.services.complaints.documents import (
    MEASURE_ROLE,
    RecipientRole,
    build_complaint,
    source_contact_lines,
)
from app.infrastructure.repositories import get_source_by_id, list_posts_with_source_by_ids
from app.presentation.schemas.complaint import ComplaintSendRequest, DispatchResponse
from app.use_case.complaints import dispatch
from app.use_case.posts.get_all import _build_post_url

_ROLE_TITLE = {
    RecipientRole.MODERATION: "администратора (модерации)",
    RecipientRole.LOCAL_AUTHORITY: "органа местной власти",
}


async def execute(db: AsyncSession, body: ComplaintSendRequest, *, user_id: int | None) -> DispatchResponse:
    direction = dispatch.require_direction(body.direction)
    dry_run = dispatch.resolve_dry_run(body.dry_run)
    dispatch.ensure_mail_ready(dry_run)

    rows = await list_posts_with_source_by_ids(db, [body.post_id])
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Пост не найден")
    post, source_type, source_name, source_url = rows[0]
    if post.source_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="У поста не определён источник"
        )
    source = await get_source_by_id(db, post.source_id)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Источник поста не найден")

    role = MEASURE_ROLE[body.measure]
    email = source.moderation_email if role == RecipientRole.MODERATION else source.local_authority_email
    if not email:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"У источника id={source.id} не указан адрес {_ROLE_TITLE[role]}",
        )

    document = build_complaint(
        measure=body.measure,
        direction_title=direction.title,
        direction_code=direction.code,
        threat_id=f"post:{post.id}",
        source_name=source_name or source.name,
        source_url=source_url or source.url,
        post_url=_build_post_url(post, source_type, source_url),
        post_text=post.text,
        published_at=post.published_at,
        comment=body.comment,
        created_at=datetime.now(tz=timezone.utc),
        source_contacts=source_contact_lines(source),
    )
    result = await dispatch.deliver(
        db,
        kind="complaint",
        threat_type="post",
        threat_id=post.id,
        direction=direction.code,
        role=role,
        email=email,
        source_id=source.id,
        document=document,
        dry_run=dry_run,
        user_id=user_id,
    )
    # Журнал должен пережить ошибку отправки: get_db откатывает транзакцию при исключении
    await db.commit()
    if result.status == dispatch.STATUS_FAILED:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Не удалось отправить жалобу (запись в журнале id={result.log_id}): {result.error}",
        )
    return DispatchResponse(
        kind="complaint",
        threat_type="post",
        threat_id=post.id,
        direction=direction.code,
        dry_run=dry_run,
        subject=document.subject,
        body=document.body,
        results=[result],
    )
