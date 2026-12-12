"""Открыть размеченный текст для просмотра/редактирования."""
from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.orm.models import MarkupDocument
from app.infrastructure.repositories import get_markup
from app.presentation.schemas.markup import MarkupRead
from app.use_case.markups.common import to_read


async def get_or_404(db: AsyncSession, markup_id: int) -> MarkupDocument:
    row = await get_markup(db, markup_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Размеченный текст не найден")
    return row


async def execute(db: AsyncSession, markup_id: int) -> MarkupRead:
    return to_read(await get_or_404(db, markup_id))
