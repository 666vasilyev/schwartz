"""Сохранить новый размеченный текст."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.repositories import create_markup
from app.presentation.schemas.markup import MarkupCreateRequest, MarkupRead


async def execute(db: AsyncSession, body: MarkupCreateRequest, *, user_id: int | None) -> MarkupRead:
    row = await create_markup(
        db,
        title=body.title.strip(),
        text=body.text,
        annotations=[a.model_dump(exclude_none=True) for a in body.annotations],
        user_id=user_id,
    )
    await db.commit()
    return MarkupRead.model_validate(row)
