"""Общие хелперы use case'ов размеченных текстов."""
from __future__ import annotations

from app.application.services.markup.parser import parse_markup
from app.infrastructure.db.orm.models import MarkupDocument
from app.presentation.schemas.markup import MarkupRead, MarkupSpan


def derive_spans(text: str) -> list[dict]:
    """Производный список выделений для колонки annotations (считается при каждом сохранении)."""
    return parse_markup(text).spans


def to_read(row: MarkupDocument) -> MarkupRead:
    parsed = parse_markup(row.text or "")
    return MarkupRead(
        id=row.id,
        title=row.title,
        text=row.text,
        plain_text=parsed.plain_text,
        annotations=[MarkupSpan(**s) for s in parsed.spans],
        warnings=parsed.warnings,
        revision=row.revision,
        created_by_user_id=row.created_by_user_id,
        updated_by_user_id=row.updated_by_user_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
