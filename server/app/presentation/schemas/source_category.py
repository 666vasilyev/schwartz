from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.presentation.schemas.types import CleanText
from app.utils.emails import normalize_email


_EMAIL_DOC = "Адрес центра принятия решений для отчётов (получает копию отчёта регулятору)"


class RegulatorInfo(BaseModel):
    """Данные регулятора группы источников (подставляются в жалобы и отчёты). Все поля необязательные;
    в PATCH пустая строка/null очищает поле."""

    regulator_name: CleanText = Field(None, max_length=255, description="Название регулятора (орган, ведомство)")
    regulator_contact_person: CleanText = Field(None, max_length=255, description="Контактное лицо регулятора")
    regulator_phone: CleanText = Field(None, max_length=64, description="Телефон регулятора")
    regulator_address: CleanText = Field(None, max_length=512, description="Адрес регулятора")
    regulator_website: CleanText = Field(None, max_length=512, description="Сайт / страница обращений регулятора")
    regulator_notes: CleanText = Field(None, description="Примечание о регуляторе")


REGULATOR_FIELDS = tuple(RegulatorInfo.model_fields)  # единственный список полей — берётся из модели


class SourceCategoryCreateRequest(RegulatorInfo):
    name: str = Field(..., min_length=1, max_length=255)
    description: str | None = None
    decision_center_email: str | None = Field(None, max_length=255, description=_EMAIL_DOC)

    @field_validator("decision_center_email")
    @classmethod
    def _check_email(cls, v: str | None) -> str | None:
        return normalize_email(v)



class SourceCategoryUpdateRequest(RegulatorInfo):
    name: str | None = Field(None, min_length=1, max_length=255)
    description: str | None = None
    decision_center_email: str | None = Field(
        None, max_length=255, description=_EMAIL_DOC + "; пустая строка/null — очистить"
    )

    @field_validator("decision_center_email")
    @classmethod
    def _check_email(cls, v: str | None) -> str | None:
        return normalize_email(v)



class SourceCategoryRead(RegulatorInfo):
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
