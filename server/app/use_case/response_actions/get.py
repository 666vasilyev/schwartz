"""Одна запись журнала мер реагирования."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.presentation.schemas.response_action import ResponseActionRead
from app.use_case.response_actions.common import get_or_404, to_read


async def execute(db: AsyncSession, log_id: int) -> ResponseActionRead:
    return to_read(await get_or_404(db, log_id))
