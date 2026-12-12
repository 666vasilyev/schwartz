from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator

from app.infrastructure.db.orm.models import SourceStatus, SourceType
from app.presentation.schemas.types import CleanText
from app.utils.emails import normalize_email
from app.utils.source_image import build_source_image_url


class SourceContacts(BaseModel):
    """Контактные данные площадки (подставляются в жалобы, см. use_case/complaints). Все поля необязательные;
    в PATCH пустая строка/null очищает поле."""

    contact_phone: CleanText = Field(None, max_length=64, description="Телефон администрации/модерации площадки")
    contact_person: CleanText = Field(None, max_length=255, description="Контактное лицо (ФИО, должность)")
    contact_address: CleanText = Field(None, max_length=512, description="Почтовый/юридический адрес площадки")
    legal_entity: CleanText = Field(None, max_length=255, description="Юридическое лицо — владелец площадки")
    complaint_url: CleanText = Field(None, max_length=512, description="Страница/форма подачи жалоб на площадке")
    contact_notes: CleanText = Field(None, description="Примечание к контактам")


CONTACT_FIELDS = tuple(SourceContacts.model_fields)  # единственный список полей — берётся из модели


# ── Request schemas ────────────────────────────────────────────────────────


class SourceCreateRequest(SourceContacts):
    url: str = Field(..., min_length=4, description="Ссылка на паблик VK или на RSS/Atom")
    name: str | None = Field(None, max_length=512)
    source_type: SourceType | None = Field(None, description="Тип источника: vk или rss")
    description: str | None = None
    priority: int = Field(default=0, ge=0)
    fetch_interval_minutes: int = Field(default=60, ge=1)
    auth_required: bool = False
    collection_policy: dict | None = None
    content_policy: dict | None = None
    media_policy: dict | None = None
    language_hint: str | None = Field(None, max_length=16)
    region_hint: str | None = Field(None, max_length=64)
    topic_hint: str | None = Field(None, max_length=255)
    owner_id: int | None = None
    category_names: list[str] = Field(default_factory=list, description="Имена категорий из /api/v1/source-categories")
    moderation_email: str | None = Field(
        None, max_length=255, description="Почта модерации/администрации площадки (жалоба-предотвращение)"
    )
    local_authority_email: str | None = Field(
        None, max_length=255, description="Почта органа местной власти (жалоба-купирование, отчёты регулятору)"
    )

    @field_validator("moderation_email", "local_authority_email")
    @classmethod
    def _check_emails(cls, v: str | None) -> str | None:
        return normalize_email(v)


class SourceUpdateRequest(SourceContacts):
    model_config = ConfigDict(extra="ignore")

    name: str | None = Field(None, max_length=512)
    url: str | None = Field(None, min_length=4)
    description: str | None = None
    status: SourceStatus | None = None
    source_type: SourceType | None = None
    username: str | None = None
    external_id: str | None = None
    priority: int | None = Field(None, ge=0)
    fetch_interval_minutes: int | None = Field(None, ge=1)
    auth_required: bool | None = None
    collection_policy: dict | None = None
    content_policy: dict | None = None
    media_policy: dict | None = None
    language_hint: str | None = Field(None, max_length=16)
    region_hint: str | None = Field(None, max_length=64)
    topic_hint: str | None = Field(None, max_length=255)
    owner_id: int | None = None
    category_names: list[str] | None = None
    moderation_email: str | None = Field(None, max_length=255, description="Пустая строка/null — очистить")
    local_authority_email: str | None = Field(None, max_length=255, description="Пустая строка/null — очистить")
    # Legacy fields


    @field_validator("moderation_email", "local_authority_email")
    @classmethod
    def _check_emails(cls, v: str | None) -> str | None:
        return normalize_email(v)

    vk_owner_id: int | None = None
    error_message: str | None = None
    last_run_at: datetime | None = None


# ── Bulk schemas ───────────────────────────────────────────────────────────


class BulkCreateRequest(BaseModel):
    sources: list[SourceCreateRequest] = Field(..., min_length=1, max_length=100)


class BulkUpdateItem(BaseModel):
    id: int = Field(..., ge=1)
    data: SourceUpdateRequest


class BulkUpdateRequest(BaseModel):
    sources: list[BulkUpdateItem] = Field(..., min_length=1, max_length=100)


# ── Response schemas ───────────────────────────────────────────────────────


class SourceRead(SourceContacts):
    id: int
    name: str | None = None
    url: str
    source_type: str | None = None
    username: str | None = None
    external_id: str | None = None
    description: str | None = None
    status: SourceStatus
    priority: int = 0
    fetch_interval_minutes: int = 60
    last_fetch_at: datetime | None = None
    next_fetch_at: datetime | None = None
    last_success_at: datetime | None = None
    last_error_at: datetime | None = None
    error_count: int = 0
    auth_required: bool = False
    collection_policy: dict | None = None
    content_policy: dict | None = None
    media_policy: dict | None = None
    language_hint: str | None = None
    region_hint: str | None = None
    topic_hint: str | None = None
    owner_id: int | None = None
    category_names: list[str] = Field(default_factory=list)
    moderation_email: str | None = None
    local_authority_email: str | None = None
    source_metadata: dict | None = None
    # Сырые поля картинки не отдаём наружу — наружу торчит только image_url.
    image_filename: str | None = Field(None, exclude=True)
    image_updated_at: datetime | None = Field(None, exclude=True)
    # Legacy
    last_run_at: datetime | None = None
    error_message: str | None = None
    vk_owner_id: int | None = None
    extra: dict | None = None
    deleted_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def image_url(self) -> str | None:
        return build_source_image_url(self.id, self.image_filename, self.image_updated_at)

    @model_validator(mode="before")
    @classmethod
    def _extract_category_ids(cls, data: Any) -> Any:
        # When building from ORM object, derive category_names from categories relationship
        if hasattr(data, "__tablename__"):  # SQLAlchemy ORM instance
            cats = getattr(data, "categories", None) or []
            # vars(data) содержит только уже загруженные атрибуты —
            # не триггерит ленивую загрузку экспайред-атрибутов вне async-контекста
            col_data = {k: v for k, v in vars(data).items() if not k.startswith("_")}
            col_data["category_names"] = [c.name for c in cats]
            return col_data
        return data


class SourceListResponse(BaseModel):
    items: list[SourceRead]
    total: int
    skip: int = Field(ge=0)
    limit: int = Field(ge=1, le=500)


class BulkCreateResponse(BaseModel):
    created: list[SourceRead]
    # errors: list[dict[str, Any]]

class BulkCreateResponseErrors(BaseModel):
    errors: list[dict[str, Any]]


class BulkUpdateResponse(BaseModel):
    updated: list[SourceRead]
    errors: list[dict[str, Any]]


# ── Stats / Health ─────────────────────────────────────────────────────────


class SourceStats(BaseModel):
    source_id: int
    total_posts: int
    total_comments: int
    posts_last_24h: int
    posts_last_7d: int
    last_fetch_at: datetime | None = None
    last_success_at: datetime | None = None
    error_count: int


class SourceHealth(BaseModel):
    source_id: int
    status: SourceStatus
    is_healthy: bool
    error_count: int
    last_fetch_at: datetime | None = None
    last_success_at: datetime | None = None
    last_error_at: datetime | None = None
    next_fetch_at: datetime | None = None
    error_message: str | None = None


# ── Validate / Refresh-metadata ────────────────────────────────────────────


class SourceValidateResponse(BaseModel):
    source_id: int
    reachable: bool
    detail: str | None = None
    resolved_metadata: dict | None = None


class SourceRefreshMetadataResponse(BaseModel):
    source_id: int
    updated: bool
    source_metadata: dict | None = None


# ── Audit log ──────────────────────────────────────────────────────────────


class AuditLogRead(BaseModel):
    id: int
    source_id: int
    action: str
    actor_id: int | None = None
    previous: dict | None = None
    changes: dict | None = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class AuditLogListResponse(BaseModel):
    items: list[AuditLogRead]
    total: int
    skip: int
    limit: int


# ── Jobs (stub) ─────────────────────────────────────────────────────────────


class JobRead(BaseModel):
    id: str
    source_id: int
    status: str
    started_at: datetime | None = None
    finished_at: datetime | None = None
    detail: str | None = None


class JobListResponse(BaseModel):
    items: list[JobRead]
    total: int


# ── Action ──────────────────────────────────────────────────────────────────

SourceAction = Literal[
    "enable",
    "disable",
    "pause",
    "reset_error",
    "fetch",
    "fetch_history",
    "fetch_incremental",
]


class SourceActionRequest(BaseModel):
    """Единый запрос на действие над источником."""

    action: SourceAction = Field(
        ...,
        description=(
            "enable | disable | pause | reset_error | fetch | fetch_history | fetch_incremental. "
            "'pause' — DEPRECATED, оставлен для обратной совместимости: по смыслу почти то же самое, "
            "что 'disable' (оба останавливают автосбор), но 'disable' работает из большего числа "
            "статусов (в т.ч. из blocked, 'pause' из blocked — 409) и однозначно про 'выключено', "
            "а не 'временно'. Новым интеграциям — использовать 'disable'."
        ),
    )

    # ── параметры для fetch-действий (игнорируются при status-переходах) ──
    limit: int | None = Field(None, ge=1, le=50_000, description="Лимит постов (fetch/*)")
    priority: int = Field(default=5, ge=1, le=10)
    max_retries: int = Field(default=3, ge=0, le=10)
    timeout_seconds: int = Field(default=300, ge=10, le=3600)
    correlation_id: str | None = Field(None, max_length=128)
    params: dict[str, Any] | None = None

    # ── только для fetch_history ──────────────────────────────────────────
    date_from: datetime | None = None
    date_to: datetime | None = None


class SourceActionResponse(BaseModel):
    """Ответ на action-запрос.
    При status-переходах заполняется source, при fetch — job.
    """

    action: str
    source: SourceRead | None = None
    # JobRead из collection_job импортируется в use_case; здесь храним как dict
    # чтобы не создавать циклический импорт между schema-модулями.
    job: dict[str, Any] | None = None
