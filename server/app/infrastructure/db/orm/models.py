from datetime import datetime
from enum import StrEnum
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy import Column
from sqlalchemy.orm import Mapped, mapped_column, relationship
from pgvector.sqlalchemy import Vector
from app.core.config import get_settings
from app.infrastructure.db.orm.session import Base

_settings = get_settings()
EMBEDDING_DIM = _settings.embedding_dim


class SourceType(StrEnum):
    VK = "vk"
    RSS = "rss"
    TELEGRAM = "telegram"


class SourceStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    DISABLED = "disabled"
    ERROR = "error"
    BLOCKED = "blocked"
    DELETED = "deleted"



# Junction table: many-to-many between sources and source_categories (keyed by name)
source_category_link = Table(
    "source_category_links",
    Base.metadata,
    Column("source_id", Integer, ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True),
    Column("category_name", String(255), ForeignKey("source_categories.name", ondelete="CASCADE", onupdate="CASCADE"), primary_key=True),
)


class SourceCategoryModel(Base):
    """Категория источника — управляемая сущность (CRUD через API). PK = name."""

    __tablename__ = "source_categories"

    name: Mapped[str] = mapped_column(String(255), primary_key=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Адрес центра принятия решений для отчётов (копия отчёта регулятору, см. use_case/complaints)
    decision_center_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Данные регулятора группы источников — подставляются в жалобы и отчёты (см. use_case/complaints)
    regulator_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    regulator_contact_person: Mapped[str | None] = mapped_column(String(255), nullable=True)
    regulator_phone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    regulator_address: Mapped[str | None] = mapped_column(String(512), nullable=True)
    regulator_website: Mapped[str | None] = mapped_column(String(512), nullable=True)
    regulator_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    sources: Mapped[list["Source"]] = relationship(
        secondary=source_category_link, back_populates="categories"
    )


class Source(Base):
    """Источник для сборщика: VK группа/паблик, RSS/Atom и др."""

    __tablename__ = "sources"
    __table_args__ = (
        Index(
            "uq_sources_project_source_type_external_id",
            "project",
            "source_type",
            "external_id",
            unique=True,
            postgresql_where=text("external_id IS NOT NULL AND deleted_at IS NULL"),
        ),
        Index(
            "uq_sources_project_source_type_username",
            "project",
            "source_type",
            "username",
            unique=True,
            postgresql_where=text("username IS NOT NULL AND deleted_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # Проект-владелец данных: "wall" (по умолчанию, прежнее поведение) или "vozd".
    # Все ORM-SELECT'ы по умолчанию видят только project='wall' (см. project_scope.py).
    project: Mapped[str] = mapped_column(
        String(32), nullable=False, default="wall", server_default="wall", index=True
    )
    name: Mapped[str | None] = mapped_column(String(512), nullable=True)
    url: Mapped[str] = mapped_column(Text, nullable=False)

    # Type: "vk" or "rss"
    source_type: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    # Screen name / slug (e.g. "durov", "public123")
    username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Platform-specific external ID (VK owner_id as string, RSS feed ID)
    external_id: Mapped[str | None] = mapped_column(String(512), nullable=True)

    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=SourceStatus.ACTIVE.value, index=True
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fetch_interval_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=60)

    last_fetch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_fetch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Auth / token required flag
    auth_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Policy configs (JSON dicts)
    collection_policy: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    content_policy: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    media_policy: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # Hints for downstream processors
    language_hint: Mapped[str | None] = mapped_column(String(16), nullable=True)
    region_hint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    topic_hint: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Контакты для жалоб и отчётов (см. use_case/complaints):
    # модерация/администрация площадки — меры предотвращения;
    # орган местной власти — меры купирования.
    moderation_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    local_authority_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Контактные данные площадки (подставляются в жалобы)
    contact_phone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    contact_person: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_address: Mapped[str | None] = mapped_column(String(512), nullable=True)
    legal_entity: Mapped[str | None] = mapped_column(String(255), nullable=True)
    complaint_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    contact_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # User/org binding
    owner_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)

    # Many-to-many with source_categories
    categories: Mapped[list["SourceCategoryModel"]] = relationship(
        secondary=source_category_link, back_populates="sources"
    )

    # Изображение источника (заглушка/лого для постов без своей картинки).
    # Файл лежит на диске (MEDIA_ROOT/sources/<filename>), здесь только имя файла.
    image_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    image_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Rich metadata fetched from the source (VK group info, RSS feed title, etc.)
    source_metadata: Mapped[dict | None] = mapped_column("metadata", JSON, nullable=True)

    # Legacy fields
    vk_owner_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    extra: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # Schedule group tag (for group-level schedule rules)
    schedule_group: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)

    # Soft delete
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    schwartz_analysis: Mapped["SourceSchwartzAnalysis | None"] = relationship(
        back_populates="source",
        uselist=False,
        cascade="all, delete-orphan",
    )
    audit_logs: Mapped[list["SourceAuditLog"]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class SourceAuditLog(Base):
    """Журнал изменений источника: включение, отключение, расписание, токены."""

    __tablename__ = "source_audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # enable | disable | pause | schedule_changed | credentials_changed | settings_changed
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    actor_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    previous: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    changes: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    source: Mapped["Source"] = relationship(back_populates="audit_logs")


class SourceSchwartzAnalysis(Base):
    """
    Агрегированные по источнику средние значения Шварца.
    Одна строка на источник; при новом анализе заменяется.
    """

    __tablename__ = "source_schwartz_analysis"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("sources.id", ondelete="CASCADE"),
        unique=True,
        index=True,
    )
    self_direction: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    stimulation: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    hedonism: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    achievement: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    power: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    security: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    conformity: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    tradition: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    benevolence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    universalism: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    analyzed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    source: Mapped["Source"] = relationship(back_populates="schwartz_analysis")


class Post(Base):
    __tablename__ = "posts"
    __table_args__ = (
        Index("ix_posts_project_owner_vk_post", "project", "owner_id", "vk_post_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # Проект-владелец данных (см. Source.project / project_scope.py)
    project: Mapped[str] = mapped_column(
        String(32), nullable=False, default="wall", server_default="wall", index=True
    )
    source_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("sources.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    external_id: Mapped[str | None] = mapped_column(String(512), nullable=True, index=True)
    vk_post_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    owner_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    is_ad: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reactions: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    attachments: Mapped[list | None] = mapped_column(JSON, nullable=True)
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Чекпойнт сбора комментариев (используется только проектом vozd)
    comments_collected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    comments: Mapped[list["PostComment"]] = relationship(
        back_populates="post",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class PostComment(Base):
    """Комментарий к посту (VK); ответы — через parent_id."""

    __tablename__ = "post_comments"
    __table_args__ = (
        UniqueConstraint(
            "post_id",
            "source_comment_id",
            name="uq_post_comments_post_source_comment",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    post_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("posts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_comment_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    parent_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("post_comments.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    from_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    attachments: Mapped[list | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    post: Mapped["Post"] = relationship(back_populates="comments")


class JobType(StrEnum):
    MANUAL_FETCH = "manual_fetch"
    SCHEDULED_FETCH = "scheduled_fetch"
    HISTORICAL_FETCH = "historical_fetch"
    METADATA_REFRESH = "metadata_refresh"
    MEDIA_DOWNLOAD = "media_download"
    RETRY_FAILED = "retry_failed"


class JobStatus(StrEnum):
    CREATED = "created"
    QUEUED = "queued"
    RUNNING = "running"
    SUCCESS = "success"
    PARTIAL_SUCCESS = "partial_success"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"


class TriggerType(StrEnum):
    MANUAL = "manual"
    SCHEDULER = "scheduler"
    API = "api"
    SYSTEM = "system"
    RETRY = "retry"


class CollectionJob(Base):
    """Задача сбора: полная история, статус, статистика, повторные попытки."""

    __tablename__ = "collection_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    job_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=JobStatus.CREATED.value, index=True
    )
    trigger_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default=TriggerType.MANUAL.value
    )
    # 1 = highest priority, 10 = lowest
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=5)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    requested_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fetched_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    saved_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicate_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Public-safe error (no sensitive data, no traceback)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)

    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    correlation_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)

    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=300)

    params: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    logs: Mapped[list["CollectionJobLog"]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class CollectionJobLog(Base):
    """Структурированные события выполнения задачи (без traceback)."""

    __tablename__ = "collection_job_logs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("collection_jobs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    level: Mapped[str] = mapped_column(String(16), nullable=False, default="info")
    message: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    job: Mapped["CollectionJob"] = relationship(back_populates="logs")


class DeadLetterJob(Base):
    """Задачи, исчерпавшие все попытки выполнения."""

    __tablename__ = "dead_letter_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    original_job_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("collection_jobs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    source_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    job_type: Mapped[str] = mapped_column(String(32), nullable=False)
    params: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    dead_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class VkAccessToken(Base):
    """User access token VK: ротация по полю usage (меньше — приоритетнее)."""

    __tablename__ = "vk_access_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    access_token: Mapped[str] = mapped_column(Text, nullable=False)
    usage: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, index=True)
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class TelegramSession(Base):
    """Telethon MTProto сессия для сбора с Telegram-каналов."""

    __tablename__ = "telegram_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    api_id: Mapped[int] = mapped_column(Integer, nullable=False)
    api_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    session_string: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ScheduleRuleType(StrEnum):
    SOURCE = "source"      # per source
    PLATFORM = "platform"  # all sources on a platform
    GROUP = "group"        # named group of sources


class ScheduleRule(Base):
    """
    Scheduling rule for collection jobs.
    Specificity order: source > group > platform (most specific wins).
    """

    __tablename__ = "schedule_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # Target: exactly one of these is set depending on rule_type
    rule_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    source_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("sources.id", ondelete="CASCADE"), nullable=True, index=True
    )
    platform: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    group_name: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)

    # Interval config (minutes)
    base_interval_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    min_interval_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    max_interval_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=10080)  # 1 week

    # Error backoff
    error_backoff_multiplier: Mapped[float] = mapped_column(Float, nullable=False, default=1.5)
    max_error_backoff_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=480)

    # Priority boost: reduces interval for high-priority sources
    priority_boost_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Night mode: extend interval during off-hours
    night_mode_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    night_start_hour: Mapped[int] = mapped_column(Integer, nullable=False, default=23)
    night_end_hour: Mapped[int] = mapped_column(Integer, nullable=False, default=7)
    night_interval_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=360)

    # Rate limiting
    max_jobs_per_hour: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    max_concurrent_jobs: Mapped[int] = mapped_column(Integer, nullable=False, default=5)

    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    logs: Mapped[list["ScheduleLog"]] = relationship(
        back_populates="rule",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class ScheduleLog(Base):
    """Record of each scheduler firing: which rule, which source, outcome."""

    __tablename__ = "schedule_logs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    rule_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("schedule_rules.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    job_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("collection_jobs.id", ondelete="SET NULL"), nullable=True
    )
    # scheduled | manual | error_recovery | skipped_rate_limit | skipped_night_mode
    trigger_reason: Mapped[str] = mapped_column(String(64), nullable=False, default="scheduled")
    calculated_interval_minutes: Mapped[float | None] = mapped_column(Float, nullable=True)
    next_fetch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fired_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    rule: Mapped["ScheduleRule | None"] = relationship(back_populates="logs")


# ─── Clustering / embeddings ───────────────────────────────────────────────


class StoryClusterStatus(StrEnum):
    ACTIVE = "active"      # ещё могут приходить новые посты
    ARCHIVED = "archived"  # вне окна, не пополняется


class PostEmbedding(Base):
    """
    Эмбеддинг текста поста. Отдельная таблица, чтобы:
      - не утяжелять `posts` тяжёлым VECTOR-столбцом;
      - легко перегенерировать при смене модели (truncate + перерасчёт);
      - индексировать HNSW только по эмбеддингам.
    """

    __tablename__ = "post_embeddings"

    post_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("posts.id", ondelete="CASCADE"),
        primary_key=True,
    )
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM), nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    # Хэш входного текста — чтобы понимать, что пост менялся и эмбеддинг устарел
    text_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class StoryCluster(Base):
    """
    Сюжетный кластер: несколько постов из разных источников об одном событии.
    Центроид пересчитывается онлайн при добавлении поста.
    """

    __tablename__ = "story_clusters"
    __table_args__ = (
        Index("ix_story_clusters_status_last_seen", "status", "last_seen_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    centroid: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM), nullable=False)
    # Имя модели, которой считался центроид; при смене — кластер инвалидируется
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)

    # Человекочитаемое имя/заголовок сюжета (генерится LLM один раз и обновляется)
    title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    # Сводка-сюжет (1–3 предложения, опционально от LLM)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Динамические темы/ярлыки от LLM, например ["конфликт", "энергетика"]
    topics: Mapped[list | None] = mapped_column(JSON, nullable=True)

    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=StoryClusterStatus.ACTIVE.value, index=True
    )

    posts_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sources_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )

    # Когда последний раз обновляли title/summary/topics через LLM
    labels_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    assignments: Mapped[list["PostClusterAssignment"]] = relationship(
        back_populates="cluster",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class PostClusterAssignment(Base):
    """
    Назначение поста сюжетному кластеру (N:1). Пост может принадлежать только одному
    активному сюжету. При перекластеризации история ассайнментов не хранится —
    просто перезаписывается.
    """

    __tablename__ = "post_cluster_assignments"
    __table_args__ = (
        Index(
            "ix_pca_cluster_id_assigned_at",
            "cluster_id",
            "assigned_at",
        ),
    )

    post_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("posts.id", ondelete="CASCADE"),
        primary_key=True,
    )
    cluster_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("story_clusters.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    similarity: Mapped[float] = mapped_column(Float, nullable=False)
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    cluster: Mapped["StoryCluster"] = relationship(back_populates="assignments")


# ─── Auth ───────────────────────────────────────────────────────────────────


class User(Base):
    """
    Учётная запись. Регистрация закрытая — пользователей создаёт только
    scripts/create_user.py (нет HTTP-ручки регистрации и ролей в v1).
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class RefreshToken(Base):
    """
    Refresh-токен: храним только хэш (не сырое значение), чтобы утечка БД не
    давала готовые токены для входа. revoked_at != null — токен отозван
    (logout или ротация при /auth/refresh) и не может быть использован повторно.
    """

    __tablename__ = "refresh_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class LemmaBufferEntry(Base):
    """
    Лемма/словосочетание, выделенное пользователем на фронте при чтении
    постов/трендов — персональный кандидат для последующего добавления в
    словарь через /lemma/append. Одна строка на (user_id, lemma); повторное
    выделение той же леммы не создаёт дубль и не двигает порядок — буфер
    сортируется по first_seen_at (первая выделенная лемма — первая в списке).

    weights/category — nullable, заполняются отдельно от add (action=set_weights
    в POST /lemma/buffer), после LLM-генерации через
    GET /lemma/trend-candidates/{lemma}/weights или ручного ввода на фронте.
    Когда заполнены — {lemma, weights, category} уже в формате, который
    принимает /lemma/append.

    Без своего lang: язык словаря, относительно которого лемма уже есть/в
    чёрном списке, выбирается на этапе просмотра буфера (GET .../buffer?lang=),
    а не на этапе выделения (см. use_case/маршрут).
    """

    __tablename__ = "lemma_buffer_entries"
    __table_args__ = (
        UniqueConstraint("user_id", "lemma", name="uq_lemma_buffer_user_lemma"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    lemma: Mapped[str] = mapped_column(String(255), nullable=False)
    raw_text: Mapped[str] = mapped_column(String(255), nullable=False)
    weights: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    category: Mapped[str | None] = mapped_column(String(512), nullable=True)
    source_post_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("posts.id", ondelete="SET NULL"), nullable=True
    )
    source_cluster_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("story_clusters.id", ondelete="SET NULL"), nullable=True
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ReportDispatchLog(Base):
    """
    Журнал отправки жалоб и отчётов (use_case/complaints): одна запись на одного адресата.

    Фиксирует дату и время, идентификатор угрозы (threat_type + threat_id: пост или кластер),
    тип меры реагирования (prevention — предотвращение, containment — купирование), адресата
    и полный текст сформированного документа. Записи не изменяются и не удаляются.
    status: sent — письмо ушло; dry_run — сформировано, но не отправлено; failed — ошибка (см. error).
    """

    __tablename__ = "report_dispatch_logs"
    __table_args__ = (
        Index("ix_report_dispatch_logs_threat", "threat_type", "threat_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
    # complaint — жалоба по посту; regulator_report — отчёт по связке новостей
    kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    threat_type: Mapped[str] = mapped_column(String(16), nullable=False)  # post | cluster
    threat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # Код из справочника направлений (services/complaints/directions.py)
    direction: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    measure: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    recipient_role: Mapped[str] = mapped_column(String(32), nullable=False)
    recipient_email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    source_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    subject: Mapped[str] = mapped_column(String(512), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_by_user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Collector(Base):
    """
    Клиент-сборщик (контейнер client), известный серверу.

    Появляется при регистрации клиента (POST /collectors/register по общему секрету; клиент
    повторяет вызов раз в минуту). Живость определяется по last_seen_at. Пока что реестр — «витрина»: шедулер по-прежнему
    ходит на COLLECTOR_BASE_URL; распределение задач по этим клиентам — следующий этап.
    Список — GET /api/v1/collection/workers (kind=remote).
    """

    __tablename__ = "collectors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    # Платформы, которые умеет собирать клиент: ["vk", "rss", "telegram"]
    platforms: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", index=True)
    version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Адрес клиента в VPN-сети (если раздавался VPN-конфиг)
    vpn_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    registered_via: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")  # self | manual
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MarkupDocument(Base):
    """
    Размеченный текст со вкладки «Разметка» (нарративы и ценности).

    text — текст вместе с тегами выделений ровно в том виде, как его держит фронт:
    <n><ana id=1, tag='exp'>фрагмент</n> (хранится без изменений). annotations — ПРОИЗВОДНЫЙ
    список [{id, tag, start, end}] со смещениями в тексте без тегов; пересчитывается сервером
    при каждом сохранении (application/services/markup/parser.py). revision растёт при каждом
    сохранении (защита от перезаписи чужих правок: PATCH с expected_revision).
    """

    __tablename__ = "markup_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    annotations: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    updated_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False, index=True
    )


class StoredFile(Base):
    """
    Файл из хранилища проекта (wall / vozd). Лежит на диске в FILES_ROOT/<project>/<stored_name>
    (у каждого проекта своя директория), пользователь скачивает его через API.
    original_name — имя, под которым файл отдаётся при скачивании; stored_name — имя на диске (uuid).
    """

    __tablename__ = "stored_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project: Mapped[str] = mapped_column(String(16), nullable=False, index=True)  # wall | vozd
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    content_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    uploaded_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class ResponseActionLog(Base):
    """
    Журнал мер реагирования (use_case/response_actions): подготовка ответного материала по подборке новостей.

    Одна запись — один запуск «Подготовить ответное действие»: кто и когда, какие новости (post_ids), тип
    действия (код из services/response_actions/catalog.py) и сценарий (prevention | containment),
    параметры (аудитория, канал, тональность, направление), промпт и модель, результат генерации.
    Для обращений после отправки сюда же пишутся статус и ссылки на строки report_dispatch_logs.
    status: generated — подготовлено; dry_run | sent | failed — итог последней отправки обращения.
    """

    __tablename__ = "response_action_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    scenario: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    post_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    primary_post_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    source_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("sources.id", ondelete="SET NULL"), nullable=True, index=True)
    audience: Mapped[str | None] = mapped_column(String(32), nullable=True)
    channel: Mapped[str | None] = mapped_column(String(32), nullable=True)
    tone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    direction: Mapped[str | None] = mapped_column(String(64), nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt_name: Mapped[str] = mapped_column(String(128), nullable=False)
    provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="generated", index=True)
    dispatch_log_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ─── Проекты: изоляция wall / vozd ──────────────────────────────────────────
# Импорт в конце файла: модели vozd регистрируются в Base.metadata (alembic),
# а глобальный фильтр project='wall' вешается на Post и Source.
from app.infrastructure.db.orm import models_vozd  # noqa: E402,F401
from app.infrastructure.db.project_scope import register_project_scope  # noqa: E402

register_project_scope(Post, Source)
