from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.utils.emails import normalize_email


_EMAIL_DOC = "Адрес центра принятия решений для отчётов (получает копию отчёта регулятору)"


class SourceCategoryCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: str | None = None
    decision_center_email: str | None = Field(None, max_length=255, description=_EMAIL_DOC)

    @field_validator("decision_center_email")
    @classmethod
    def _check_email(cls, v: str | None) -> str | None:
        return normalize_email(v)


class SourceCategoryUpdateRequest(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=255)
    description: str | None = None
    decision_center_email: str | None = Field(
        None, max_length=255, description=_EMAIL_DOC + "; пустая строка/null — очистить"
    )

    @field_validator("decision_center_email")
    @classmethod
    def _check_email(cls, v: str | None) -> str | None:
        return normalize_email(v)


class SourceCategoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    description: str | None = None
    decision_center_email: str | None = None
    created_at: datetime
    updated_at: datetime


class SourceCategoryListResponse(BaseModel):
    items: list[SourceCategoryRead]
    total: int
    skip: int
    limit: int


class SourcesBulkRequest(BaseModel):
    source_ids: list[int] = Field(..., min_length=1, description="Список ID источников")
