"""Сохранить правки размеченного текста (частично), с защитой от перезаписи по revision."""
from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.repositories import update_markup
from app.presentation.schemas.markup import MarkupRead, MarkupUpdateRequest
from app.use_case.markups.common import derive_spans, to_read
from app.use_case.markups.get import get_or_404


async def execute(db: AsyncSession, markup_id: int, body: MarkupUpdateRequest, *, user_id: int | None) -> MarkupRead:
    row = await get_or_404(db, markup_id)

    if body.expected_revision is not None and body.expected_revision != row.revision:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Документ уже изменён (revision={row.revision}, ожидалась {body.expected_revision}). Перечитайте его.",
        )

    fields: dict = {}
    if body.title is not None:
        fields["title"] = body.title.strip()
    if body.text is not None:
        fields["text"] = body.text
        fields["annotations"] = derive_spans(body.text)

    if not fields:
        return to_read(row)

    row = await update_markup(db, row, user_id=user_id, **fields)
    await db.commit()
    return to_read(row)
