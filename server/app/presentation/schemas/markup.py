from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

MAX_TEXT_CHARS = 2_000_000

_TEXT_DESC = (
    "Текст вместе с тегами выделений ровно в том виде, как его держит фронт: "
    "<n><ana id=1, tag='exp'>фрагмент</n>. Сервер хранит его без изменений."
)


class MarkupCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=255, description="Название документа")
    text: str = Field(default="", max_length=MAX_TEXT_CHARS, description=_TEXT_DESC)


class MarkupUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    text: str | None = Field(default=None, max_length=MAX_TEXT_CHARS, description=_TEXT_DESC)
    expected_revision: int | None = Field(
        default=None, description="Если задан и не совпадает с текущей revision — 409 (кто-то уже сохранил правки)"
    )


class MarkupSpan(BaseModel):
    id: int | str
    tag: str
    start: int = Field(description="Смещение в plain_text")
    end: int = Field(description="Смещение в plain_text, не включая")


class MarkupRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    text: str = Field(description=_TEXT_DESC)
    plain_text: str = Field(description="Текст без тегов (производное, не хранится)")
    annotations: list[MarkupSpan] = Field(description="Выделения, разобранные из тегов (производное)")
    warnings: list[str] = Field(description="Незакрытые/лишние теги; текст всё равно сохранён как есть")
    revision: int
    created_by_user_id: int | None
    updated_by_user_id: int | None
    created_at: datetime
    updated_at: datetime


class MarkupListItem(BaseModel):
    """Строка списка — без текста."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    text_length: int
    annotations_count: int
    revision: int
    created_by_user_id: int | None
    created_at: datetime
    updated_at: datetime


class MarkupListResponse(BaseModel):
    items: list[MarkupListItem]
    total: int
