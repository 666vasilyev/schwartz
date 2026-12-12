"""Удалить размеченный текст."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.repositories import delete_markup
from app.use_case.markups.get import get_or_404


async def execute(db: AsyncSession, markup_id: int) -> None:
    row = await get_or_404(db, markup_id)
    await delete_markup(db, row)
    await db.commit()
