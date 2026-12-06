"""Модели проекта «воздействие» (vozd): социальные группы, участники, профили, прогоны."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.db.orm.session import Base


class RunStatus:
    QUEUED = "queued"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    CANCELLED = "cancelled"


class RunStage:
    POSTS = "posts"
    COMMENTS = "comments"
    PROFILES = "profiles"
    DONE = "done"


social_group_sources = Table(
    "social_group_sources",
    Base.metadata,
    Column("group_id", Integer, ForeignKey("social_groups.id", ondelete="CASCADE"), primary_key=True),
    Column("source_id", Integer, ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True),
    Index("ix_social_group_sources_source_id", "source_id"),
)


class SocialGroup(Base):
    """Социальная группа: название/описание задаёт оператор, состав — набор источников."""

    __tablename__ = "social_groups"
    __table_args__ = (
        Index(
            "uq_social_groups_name",
            "name",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # posts_per_source, comments_enabled, collect_profiles, profile_posts_limit …
    params: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Автосбор по расписанию: включён ли, интервал (часы), время следующего запуска
    schedule_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    schedule_interval_hours: Mapped[int] = mapped_column(
        Integer, nullable=False, default=24, server_default=text("24")
    )
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    last_scheduled_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class VozdUser(Base):
    """Пользователь соцсети (участник обсуждений, автор). Уникален по (platform, external_id)."""

    __tablename__ = "vozd_users"
    __table_args__ = (
        UniqueConstraint("platform", "external_id", name="uq_vozd_users_platform_external"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform: Mapped[str] = mapped_column(String(16), nullable=False)  # vk | telegram
    external_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    first_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    about: Mapped[str | None] = mapped_column(Text, nullable=True)
    profile: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # pending | ok | closed | deleted | banned | unavailable
    profile_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    friends_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    groups_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    posts_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    profile_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    profile_collected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class VozdUserGroup(Base):
    __tablename__ = "vozd_user_groups"

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("vozd_users.id", ondelete="CASCADE"), primary_key=True
    )
    group_external_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str | None] = mapped_column(String(512), nullable=True)
    screen_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)


class VozdUserFriend(Base):
    __tablename__ = "vozd_user_friends"

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("vozd_users.id", ondelete="CASCADE"), primary_key=True
    )
    friend_external_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)


class VozdUserPost(Base):
    """Пост со стены пользователя (собственный или репост)."""

    __tablename__ = "vozd_user_posts"
    __table_args__ = (
        UniqueConstraint("user_id", "owner_id", "vk_post_id", name="uq_vozd_user_posts"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("vozd_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    owner_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    vk_post_id: Mapped[str] = mapped_column(String(64), nullable=False)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_repost: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    repost_of: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    reactions: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class VozdRun(Base):
    """Прогон сбора для социальной группы: стадия, прогресс, чекпойнты."""

    __tablename__ = "vozd_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("social_groups.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default=RunStatus.QUEUED, index=True)
    stage: Mapped[str] = mapped_column(String(32), nullable=False, default=RunStage.POSTS)
    params: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    progress: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class VozdBlacklistUser(Base):
    """Чёрный список пользователей социальной группы: скрываются из выдачи и статистики."""

    __tablename__ = "vozd_blacklist_users"
    __table_args__ = (
        UniqueConstraint("group_id", "platform", "external_id", name="uq_vozd_blacklist_users"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("social_groups.id", ondelete="CASCADE"), nullable=False, index=True
    )
    platform: Mapped[str] = mapped_column(String(16), nullable=False)  # vk | telegram
    external_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class VozdBlacklistWord(Base):
    """Чёрный список слов социальной группы: посты и комментарии с этими словами (с учётом словоформ)
    скрываются из выдачи и статистики."""

    __tablename__ = "vozd_blacklist_words"
    __table_args__ = (UniqueConstraint("group_id", "lemma", name="uq_vozd_blacklist_words"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("social_groups.id", ondelete="CASCADE"), nullable=False, index=True
    )
    word: Mapped[str] = mapped_column(String(255), nullable=False)  # как ввёл оператор
    lemma: Mapped[str] = mapped_column(String(255), nullable=False)  # начальная форма (для сопоставления)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class VozdAnalyticsExpert(Base):
    """Экспертная оценка метрики аналитики для группы (метрики E/N и раздел IV)."""

    __tablename__ = "vozd_analytics_expert"
    __table_args__ = (UniqueConstraint("group_id", "metric_id", name="uq_vozd_analytics_expert"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("social_groups.id", ondelete="CASCADE"), nullable=False, index=True
    )
    metric_id: Mapped[str] = mapped_column(String(16), nullable=False)
    value: Mapped[dict | list | str | int | float | None] = mapped_column(JSON, nullable=True)
    justification: Mapped[str | None] = mapped_column(Text, nullable=True)
    expert: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class VozdAnalyticsResult(Base):
    """Кэш дорогих (LLM) результатов аналитики: ключ — группа + метрика + параметры расчёта."""

    __tablename__ = "vozd_analytics_results"
    __table_args__ = (UniqueConstraint("group_id", "metric_id", "params_key", name="uq_vozd_analytics_results"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("social_groups.id", ondelete="CASCADE"), nullable=False, index=True
    )
    metric_id: Mapped[str] = mapped_column(String(16), nullable=False)
    params_key: Mapped[str] = mapped_column(String(64), nullable=False)
    value: Mapped[dict | list | str | int | float | None] = mapped_column(JSON, nullable=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class VozdMemberSnapshot(Base):
    """Снимок численности источника (паблика/канала) — для динамики численности группы (I.2)."""

    __tablename__ = "vozd_member_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("social_groups.id", ondelete="CASCADE"), nullable=False
    )
    source_id: Mapped[int] = mapped_column(Integer, ForeignKey("sources.id", ondelete="CASCADE"), nullable=False)
    members_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_vozd_member_snapshots_group_time", "group_id", "captured_at"),)


class VozdAnalyticsCache(Base):
    """Последний рассчитанный результат метрики аналитики для группы и окна расчёта."""

    __tablename__ = "vozd_analytics_cache"
    __table_args__ = (
        UniqueConstraint("group_id", "metric_id", "window_key", name="uq_vozd_analytics_cache"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("social_groups.id", ondelete="CASCADE"), nullable=False, index=True
    )
    metric_id: Mapped[str] = mapped_column(String(16), nullable=False)
    # all | d<N> (последние N дней) | YYYY-MM-DD..YYYY-MM-DD
    window_key: Mapped[str] = mapped_column(String(64), nullable=False, default="all")
    status: Mapped[str] = mapped_column(String(32), nullable=False)  # computed | insufficient_data | not_available | failed
    quality: Mapped[str | None] = mapped_column(String(32), nullable=True)  # auto | llm_hypothesis
    value: Mapped[dict | list | str | int | float | None] = mapped_column(JSON, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # inputs: на каких данных считали (последний успешный сбор, чёрные списки) — для пометки «устарело»
    meta: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class VozdUserProfile(Base):
    """Последний профиль пользователя, рассчитанный LLM (по всем данным или в разрезе социальной группы)."""

    __tablename__ = "vozd_user_profiles"
    __table_args__ = (UniqueConstraint("user_id", "group_key", name="uq_vozd_user_profiles"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("vozd_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 0 — по всем данным пользователя; иначе id социальной группы (комментарии только из неё, с учётом ЧС)
    group_key: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="computed")
    profile: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # объём данных, ушедших в запрос (тексты, связи, символы) — связь результата с достаточностью данных
    data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # провайдер, модель, хэш промта — для пометки «устарело» и воспроизводимости
    llm: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # сигнатура исходных данных на момент расчёта
    signature: Mapped[str | None] = mapped_column(String(64), nullable=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    # ── распределение по группам (темперамент/психотип/потребности, коды 601–604/701–708/801–810) ──
    # отдельный расчёт (см. use_case/vozd/groups_classification.py): не промт основного профиля,
    # а простой прицельный LLM-вызов + пороговые правила, пишется в те же строки vozd_user_profiles
    groups_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    groups_profile: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    groups_data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    groups_llm: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    groups_signature: Mapped[str | None] = mapped_column(String(64), nullable=True)
    groups_computed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)



class VozdGroupVerifiedUser(Base):
    """Пользователь, которого оператор подтвердил как участника именно этой социальной группы
    (например, «точно из Пензы»). Отдельно от обнаруженных по постам/комментариям участников
    (common.participants_query) — верификация делается вручную и влияет на подгруппы по
    темпераменту/психотипу/потребностям (см. use_case/vozd/groups_classification.subgroups*)."""

    __tablename__ = "vozd_group_verified_users"
    __table_args__ = (
        UniqueConstraint("group_id", "platform", "external_id", name="uq_vozd_group_verified_users"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("social_groups.id", ondelete="CASCADE"), nullable=False, index=True
    )
    platform: Mapped[str] = mapped_column(String(16), nullable=False)  # vk | telegram
    external_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class VozdUserRole(Base):
    """Роль пользователя внутри конкретной социальной группы (лидер мнений / генератор контента /
    распространитель / активный участник / пассивный участник) — см. use_case/vozd/roles.py.
    В отличие от профиля и групп по темпераменту, роль осмысленна только в разрезе группы."""

    __tablename__ = "vozd_user_roles"
    __table_args__ = (UniqueConstraint("user_id", "group_id", name="uq_vozd_user_roles"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("vozd_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    group_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("social_groups.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    reasoning: Mapped[str | None] = mapped_column(Text, nullable=True)
    data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    llm: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    signature: Mapped[str | None] = mapped_column(String(64), nullable=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class VozdValueCategory(Base):
    """Категория тематических интересов/ценностей (безопасность, война, свобода, …) — общий
    справочник на весь проект vozd, редактируется оператором (POST/DELETE .../values/categories)."""

    __tablename__ = "vozd_value_categories"
    __table_args__ = (UniqueConstraint("name", name="uq_vozd_value_categories_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class VozdValueLemma(Base):
    """Лемма, отнесённая к категории ценностей/интересов — реестр, по которому считается профиль
    пользователя по категориям (словарный метод). Пополняется оператором вручную или LLM
    (см. use_case/vozd/values.py: classify_unknown_lemmas), source различает происхождение записи.
    Одна лемма может быть в нескольких категориях (как в словарях ЦКМ wall)."""

    __tablename__ = "vozd_value_lemmas"
    __table_args__ = (UniqueConstraint("category_id", "lemma", name="uq_vozd_value_lemmas"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    category_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("vozd_value_categories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    lemma: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="operator")  # operator | llm
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class VozdUserValue(Base):
    """Профиль пользователя по категориям ценностей/интересов: доля упоминаний лемм каждой
    категории в его текстах (словарный метод, см. use_case/vozd/values.py: compute_user_values)."""

    __tablename__ = "vozd_user_values"
    __table_args__ = (UniqueConstraint("user_id", "group_key", name="uq_vozd_user_values"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("vozd_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    group_key: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    scores: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    signature: Mapped[str | None] = mapped_column(String(64), nullable=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
