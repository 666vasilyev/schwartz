"""Сохранить правки размеченного текста (частично), с защитой от перезаписи по revision."""
from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.repositories import update_markup
from app.presentation.schemas.markup import MarkupAnnotation, MarkupRead, MarkupUpdateRequest, _validate_spans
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
    if body.annotations is not None:
        fields["annotations"] = [a.model_dump(exclude_none=True) for a in body.annotations]

    if "text" in fields or "annotations" in fields:
        final_text = fields.get("text", row.text)
        final_spans = [MarkupAnnotation.model_validate(a) for a in fields.get("annotations", row.annotations or [])]
        try:
            _validate_spans(final_text, final_spans)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"{exc}. При смене text передавайте annotations вместе с ним.",
            ) from exc

    if not fields:
        return MarkupRead.model_validate(row)

    row = await update_markup(db, row, user_id=user_id, **fields)
    await db.commit()
    return MarkupRead.model_validate(row)
