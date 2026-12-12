"""Схемы подсистемы реагирования: каталог ответных действий, подготовка материала, журнал мер."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.application.services.response_actions.catalog import ResponseAction

MAX_POSTS = 20


class OptionRead(BaseModel):
    code: str
    title: str


class ActionRead(BaseModel):
    code: str
    title: str
    description: str
    deliverable: bool = Field(description="true — обращение, его можно отправить письмом (POST /{id}/send)")
    prompt_name: str = Field(description="Промпт-шаблон в server/prompts (редактируется через /api/v1/llm/prompts)")
    default_channel: str | None = None


class ScenarioRead(BaseModel):
    code: str = Field(description="prevention | containment")
    title: str
    actions: list[ActionRead]


class CatalogResponse(BaseModel):
    """Дерево вариантов ответных действий: сценарий → типы действий + справочники параметров."""
    scenarios: list[ScenarioRead]
    audiences: list[OptionRead]
    channels: list[OptionRead]
    tones: list[OptionRead]
    directions: list[OptionRead]


class PrepareRequest(BaseModel):
    post_ids: list[int] = Field(..., min_length=1, max_length=MAX_POSTS, description="ID выбранных новостей (постов)")
    action: ResponseAction = Field(..., description="Код ответного действия (GET /response-actions/catalog)")
    audience: str | None = Field(None, max_length=32, description="Сегмент аудитории (справочник catalog.audiences)")
    channel: str | None = Field(None, max_length=32, description="Канал распространения (catalog.channels)")
    tone: str | None = Field(None, max_length=32, description="Направленность/тональность (catalog.tones)")
    direction: str | None = Field(None, max_length=64, description="Деструктивное направление (GET /complaints/directions)")
    comment: str | None = Field(None, max_length=2000, description="Уточнение оператора — передаётся в промпт")
    provider: str | None = Field(None, description="LLM-провайдер (по умолчанию активный)")
    model: str | None = None

    @model_validator(mode="after")
    def _unique_ids(self) -> "PrepareRequest":
        if len(set(self.post_ids)) != len(self.post_ids):
            raise ValueError("post_ids содержит повторы")
        if any(i < 1 for i in self.post_ids):
            raise ValueError("post_ids: идентификаторы должны быть положительными")
        return self


class SendRequest(BaseModel):
    subject: str | None = Field(None, max_length=512, description="Тема письма (по умолчанию — заголовок материала)")
    body: str | None = Field(None, description="Отредактированный текст обращения (по умолчанию — сгенерированный)")
    dry_run: bool | None = Field(
        None, description="true — только сформировать и записать в журнал; null — по настройке REPORT_DISPATCH_DRY_RUN"
    )


class ResponseActionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    created_by_user_id: int | None
    action: str
    action_title: str | None = None
    scenario: str
    deliverable: bool = False
    post_ids: list[int]
    primary_post_id: int | None
    source_id: int | None
    audience: str | None
    channel: str | None
    tone: str | None
    direction: str | None
    comment: str | None
    prompt_name: str
    provider: str | None
    model: str | None
    title: str
    body: str
    status: str = Field(description="generated | dry_run | sent | failed")
    dispatch_log_ids: list[int]
    sent_at: datetime | None


class ResponseActionListResponse(BaseModel):
    items: list[ResponseActionRead]
    total: int
    skip: int
    limit: int
