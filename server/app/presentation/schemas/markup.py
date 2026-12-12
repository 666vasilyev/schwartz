from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_TEXT_CHARS = 2_000_000
MAX_ANNOTATIONS = 20_000


class MarkupAnnotation(BaseModel):
    """
    Одно выделение в тексте. start/end — смещения в text (символы, end не включительно).
    Выделения могут перекрываться и вкладываться. Дополнительные поля фронта сохраняются как есть.
    """
    model_config = ConfigDict(extra="allow")

    id: int | str = Field(description="Идентификатор выделения (в рамках документа), как в теге <ana id=…>")
    start: int = Field(ge=0)
    end: int = Field(ge=1)
    tag: str = Field(min_length=1, max_length=64, description="Код нарратива/ценности: exp, prob, s, sc, …")
    kind: str | None = Field(default=None, max_length=32, description="narrative | value (необязательно)")

    @model_validator(mode="after")
    def _check_range(self) -> "MarkupAnnotation":
        if self.end <= self.start:
            raise ValueError("end должен быть больше start")
        return self


def _validate_spans(text: str, annotations: list[MarkupAnnotation]) -> None:
    if len(annotations) > MAX_ANNOTATIONS:
        raise ValueError(f"Слишком много выделений (максимум {MAX_ANNOTATIONS})")
    for a in annotations:
        if a.end > len(text):
            raise ValueError(f"Выделение id={a.id}: end={a.end} выходит за длину текста ({len(text)})")


class MarkupCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=255, description="Название документа")
    text: str = Field(default="", max_length=MAX_TEXT_CHARS)
    annotations: list[MarkupAnnotation] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "MarkupCreateRequest":
        _validate_spans(self.text, self.annotations)
        return self


class MarkupUpdateRequest(BaseModel):
    """Частичное сохранение. text и annotations при изменении текста передавайте вместе."""
    title: str | None = Field(default=None, min_length=1, max_length=255)
    text: str | None = Field(default=None, max_length=MAX_TEXT_CHARS)
    annotations: list[MarkupAnnotation] | None = None
    expected_revision: int | None = Field(
        default=None, description="Если задан и не совпадает с текущей revision — 409 (кто-то уже сохранил правки)"
    )


class MarkupRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    text: str
    annotations: list[dict]
    revision: int
    created_by_user_id: int | None
    updated_by_user_id: int | None
    created_at: datetime
    updated_at: datetime


class MarkupListItem(BaseModel):
    """Строка списка — без текста и выделений."""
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
