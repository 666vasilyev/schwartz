"""Сохранить новый размеченный текст (текст с тегами хранится как есть)."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.repositories import create_markup
from app.presentation.schemas.markup import MarkupCreateRequest, MarkupRead
from app.use_case.markups.common import derive_spans, to_read


async def execute(db: AsyncSession, body: MarkupCreateRequest, *, user_id: int | None) -> MarkupRead:
    row = await create_markup(
        db,
        title=body.title.strip(),
        text=body.text,
        annotations=derive_spans(body.text),
        user_id=user_id,
    )
    await db.commit()
    return to_read(row)
