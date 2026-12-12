"""Список сохранённых размеченных текстов (без самих текстов)."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.repositories import list_markups
from app.presentation.schemas.markup import MarkupListItem, MarkupListResponse


async def execute(
    db: AsyncSession, *, skip: int, limit: int, q: str | None, user_id: int | None
) -> MarkupListResponse:
    rows, total = await list_markups(db, skip=skip, limit=limit, q=q, user_id=user_id)
    return MarkupListResponse(
        items=[
            MarkupListItem(
                id=r.id,
                title=r.title,
                text_length=len(r.text or ""),
                annotations_count=len(r.annotations or []),
                revision=r.revision,
                created_by_user_id=r.created_by_user_id,
                created_at=r.created_at,
                updated_at=r.updated_at,
            )
            for r in rows
        ],
        total=total,
    )
