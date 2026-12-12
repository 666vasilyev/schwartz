from datetime import datetime, timezone

from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.infrastructure.db.orm.models import Post, Source, SourceAuditLog, SourceCategoryModel, SourceStatus

_OMIT = object()


def _utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)


# ── Queries ────────────────────────────────────────────────────────────────


async def _load_categories(db: AsyncSession, category_names: list[str]) -> list[SourceCategoryModel]:
    if not category_names:
        return []
    res = await db.execute(
        select(SourceCategoryModel).where(SourceCategoryModel.name.in_(category_names))
    )
    return list(res.scalars().all())


def _check_columns(extra: dict[str, str | None]) -> dict[str, str | None]:
    """Дополнительные поля (контакты площадки и т.п.) — только существующие колонки sources."""
    unknown = [k for k in extra if k not in Source.__table__.columns]
    if unknown:
        raise TypeError(f"Неизвестные поля источника: {unknown}")
    return extra


async def add_source(
    db: AsyncSession,
    *,
    url: str,
    name: str | None = None,
    source_type: str | None = None,
    username: str | None = None,
    external_id: str | None = None,
    description: str | None = None,
    vk_owner_id: int | None = None,
    status: str = SourceStatus.ACTIVE.value,
    priority: int = 0,
    fetch_interval_minutes: int = 60,
    auth_required: bool = False,
    collection_policy: dict | None = None,
    content_policy: dict | None = None,
    media_policy: dict | None = None,
    language_hint: str | None = None,
    region_hint: str | None = None,
    topic_hint: str | None = None,
    owner_id: int | None = None,
    category_names: list[str] | None = None,
    extra: dict | None = None,
    source_metadata: dict | None = None,
    moderation_email: str | None = None,
    local_authority_email: str | None = None,
    **contacts: str | None,
) -> Source:
    row = Source(
        url=url,
        name=name,
        source_type=source_type,
        username=username,
        external_id=external_id or (str(vk_owner_id) if vk_owner_id else None),
        description=description,
        vk_owner_id=vk_owner_id,
        status=status,
        priority=priority,
        fetch_interval_minutes=fetch_interval_minutes,
        auth_required=auth_required,
        collection_policy=collection_policy,
        content_policy=content_policy,
        media_policy=media_policy,
        language_hint=language_hint,
        region_hint=region_hint,
        topic_hint=topic_hint,
        owner_id=owner_id,
        extra=extra,
        source_metadata=source_metadata,
        moderation_email=moderation_email,
        local_authority_email=local_authority_email,
        **_check_columns(contacts),
    )
    if category_names:
        row.categories = await _load_categories(db, category_names)
    db.add(row)
    await db.flush()
    # Re-fetch with `categories` eagerly loaded (selectinload) instead of a bare
    # refresh(): refresh() expires/relies-on-lazy-load for relationships, and a
    # later *synchronous* access (e.g. Pydantic's SourceRead.model_validate(row))
    # would then try to lazy-load outside the async greenlet and raise
    # MissingGreenlet. selectinload guarantees `categories` is already populated
    # on the returned instance.
    result = await db.execute(
        select(Source).options(selectinload(Source.categories)).where(Source.id == row.id)
    )
    return result.scalar_one()


async def get_source_by_id(db: AsyncSession, source_id: int) -> Source | None:
    result = await db.execute(
        select(Source)
        .options(selectinload(Source.categories))
        .where(Source.id == source_id, Source.deleted_at.is_(None))
    )
    return result.scalar_one_or_none()


async def update_source(
    db: AsyncSession,
    source_id: int,
    *,
    name: str | None | object = _OMIT,
    url: str | object = _OMIT,
    status: str | object = _OMIT,
    source_type: str | None | object = _OMIT,
    username: str | None | object = _OMIT,
    external_id: str | None | object = _OMIT,
    description: str | None | object = _OMIT,
    priority: int | object = _OMIT,
    fetch_interval_minutes: int | object = _OMIT,
    last_fetch_at: datetime | None | object = _OMIT,
    next_fetch_at: datetime | None | object = _OMIT,
    last_success_at: datetime | None | object = _OMIT,
    last_error_at: datetime | None | object = _OMIT,
    error_count: int | object = _OMIT,
    auth_required: bool | object = _OMIT,
    collection_policy: dict | None | object = _OMIT,
    content_policy: dict | None | object = _OMIT,
    media_policy: dict | None | object = _OMIT,
    language_hint: str | None | object = _OMIT,
    region_hint: str | None | object = _OMIT,
    topic_hint: str | None | object = _OMIT,
    owner_id: int | None | object = _OMIT,
    category_names: list[str] | None | object = _OMIT,
    last_run_at: datetime | None | object = _OMIT,
    error_message: str | None | object = _OMIT,
    vk_owner_id: int | None | object = _OMIT,
    extra: dict | None | object = _OMIT,
    source_metadata: dict | None | object = _OMIT,
    image_filename: str | None | object = _OMIT,
    image_updated_at: datetime | None | object = _OMIT,
    moderation_email: str | None | object = _OMIT,
    local_authority_email: str | None | object = _OMIT,
    **contacts: str | None,
) -> Source | None:
    row = await get_source_by_id(db, source_id)
    if row is None:
        return None

    fields = {
        "name": name,
        "url": url,
        "status": status,
        "source_type": source_type,
        "username": username,
        "external_id": external_id,
        "description": description,
        "priority": priority,
        "fetch_interval_minutes": fetch_interval_minutes,
        "last_fetch_at": last_fetch_at,
        "next_fetch_at": next_fetch_at,
        "last_success_at": last_success_at,
        "last_error_at": last_error_at,
        "error_count": error_count,
        "auth_required": auth_required,
        "collection_policy": collection_policy,
        "content_policy": content_policy,
        "media_policy": media_policy,
        "language_hint": language_hint,
        "region_hint": region_hint,
        "topic_hint": topic_hint,
        "owner_id": owner_id,
        "last_run_at": last_run_at,
        "error_message": error_message,
        "vk_owner_id": vk_owner_id,
        "extra": extra,
        "source_metadata": source_metadata,
        "image_filename": image_filename,
        "image_updated_at": image_updated_at,
        "moderation_email": moderation_email,
        "local_authority_email": local_authority_email,
        **_check_columns(contacts),
    }
    for attr, value in fields.items():
        if value is not _OMIT:
            setattr(row, attr, value)

    if category_names is not _OMIT and category_names is not None:
        row.categories = await _load_categories(db, category_names)
    elif category_names == []:
        row.categories = []

    await db.flush()
    # Bare refresh() expires the eagerly-loaded `categories` relationship; re-fetch
    # via get_source_by_id (selectinload) instead of refresh()+return row, same
    # reasoning as in add_source above.
    return await get_source_by_id(db, source_id)


async def soft_delete_source(db: AsyncSession, source_id: int) -> bool:
    row = await get_source_by_id(db, source_id)
    if row is None:
        return False
    row.deleted_at = _utcnow()
    row.status = SourceStatus.DELETED.value
    await db.flush()
    return True


async def delete_source(db: AsyncSession, source_id: int) -> bool:
    """Hard delete — используется только внутренне или для очистки."""
    result = await db.execute(select(Source).where(Source.id == source_id))
    row = result.scalar_one_or_none()
    if row is None:
        return False
    await db.delete(row)
    await db.flush()
    return True


async def count_sources(
    db: AsyncSession,
    *,
    search: str | None,
    status: str | None = None,
    source_type: str | None = None,
    owner_id: int | None = None,
    include_deleted: bool = False,
) -> int:
    q = select(func.count()).select_from(Source)
    if not include_deleted:
        q = q.where(Source.deleted_at.is_(None))
    if search and search.strip():
        pat = f"%{search.strip()}%"
        q = q.where(or_(Source.name.ilike(pat), Source.url.ilike(pat)))
    if status:
        q = q.where(Source.status == status)
    if source_type:
        q = q.where(Source.source_type == source_type)
    if owner_id is not None:
        q = q.where(Source.owner_id == owner_id)
    r = await db.execute(q)
    return int(r.scalar_one() or 0)


async def list_sources(
    db: AsyncSession,
    *,
    skip: int,
    limit: int,
    search: str | None = None,
    status: str | None = None,
    source_type: str | None = None,
    owner_id: int | None = None,
    include_deleted: bool = False,
    sort_by: str | None = None,
    sort_dir: str = "asc",
    sort_value: str | None = None,
) -> list[Source]:
    q = select(Source).options(selectinload(Source.categories))
    if not include_deleted:
        q = q.where(Source.deleted_at.is_(None))
    if search and search.strip():
        pat = f"%{search.strip()}%"
        q = q.where(or_(Source.name.ilike(pat), Source.url.ilike(pat)))
    if status:
        q = q.where(Source.status == status)
    if source_type:
        q = q.where(Source.source_type == source_type)
    if owner_id is not None:
        q = q.where(Source.owner_id == owner_id)

    # Сортировка. name — обычный алфавитный порядок. source_type / status —
    # клик пользователя по значению колонки поднимает источники с этим
    # значением наверх (остальные — ниже, порядок между ними не важен);
    # sort_value — то самое выбранное значение (например "rss" или "error").
    # Во всех случаях добавляем Source.id.desc() как стабильный тай-брейкер,
    # чтобы порядок страниц пагинации не "плавал" между запросами.
    if sort_by == "name":
        name_col = Source.name.desc() if sort_dir == "desc" else Source.name.asc()
        q = q.order_by(name_col, Source.id.desc())
    elif sort_by == "source_type" and sort_value:
        boost = case((Source.source_type == sort_value, 0), else_=1)
        q = q.order_by(boost.desc() if sort_dir == "desc" else boost.asc(), Source.id.desc())
    elif sort_by == "status" and sort_value:
        boost = case((Source.status == sort_value, 0), else_=1)
        q = q.order_by(boost.desc() if sort_dir == "desc" else boost.asc(), Source.id.desc())
    else:
        q = q.order_by(Source.id.desc())

    q = q.offset(skip).limit(limit)
    result = await db.execute(q)
    return list(result.scalars().all())


async def count_sources_by_status(db: AsyncSession, *, include_deleted: bool = False) -> dict[str, int]:
    """Количество источников СМИ, сгруппированное по status (active/paused/disabled/error/blocked)."""
    q = select(Source.status, func.count()).select_from(Source)
    if not include_deleted:
        q = q.where(Source.deleted_at.is_(None))
    q = q.group_by(Source.status)
    result = await db.execute(q)
    return {status_value: int(cnt) for status_value, cnt in result.all()}


async def count_sources_by_type(db: AsyncSession, *, include_deleted: bool = False) -> dict[str, int]:
    """Количество источников СМИ, сгруппированное по source_type (vk/rss/telegram)."""
    q = select(Source.source_type, func.count()).select_from(Source)
    if not include_deleted:
        q = q.where(Source.deleted_at.is_(None))
    q = q.group_by(Source.source_type)
    result = await db.execute(q)
    return {(type_value or "unknown"): int(cnt) for type_value, cnt in result.all()}


async def list_top_sources_by_posts(
    db: AsyncSession,
    *,
    limit: int = 10,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> list[tuple[Source, int]]:
    """
    Топ источников по числу собранных постов (по created_at, если диапазон
    задан) — для аналитики "кто больше всего контента даёт системе". Источники
    без ни одного поста в выборке не попадают в список (inner join).
    """
    q = (
        select(Source, func.count(Post.id).label("posts_count"))
        .join(Post, Post.source_id == Source.id)
        .where(Source.deleted_at.is_(None))
    )
    if date_from is not None:
        q = q.where(Post.created_at >= date_from)
    if date_to is not None:
        q = q.where(Post.created_at <= date_to)
    q = q.group_by(Source.id).order_by(func.count(Post.id).desc()).limit(limit)
    result = await db.execute(q)
    return [(src, int(cnt)) for src, cnt in result.all()]


# ── Status transitions ──────────────────────────────────────────────────────


async def set_source_status(
    db: AsyncSession,
    source_id: int,
    new_status: str,
    *,
    error_message: str | None = _OMIT,  # type: ignore[assignment]
    error_count_delta: int = 0,
) -> Source | None:
    row = await get_source_by_id(db, source_id)
    if row is None:
        return None
    row.status = new_status
    if error_message is not _OMIT:
        row.error_message = error_message  # type: ignore[assignment]
    if error_count_delta != 0:
        row.error_count = (row.error_count or 0) + error_count_delta
    await db.flush()
    return await get_source_by_id(db, source_id)


# ── Audit log ───────────────────────────────────────────────────────────────


async def add_audit_log(
    db: AsyncSession,
    source_id: int,
    action: str,
    *,
    actor_id: int | None = None,
    previous: dict | None = None,
    changes: dict | None = None,
) -> SourceAuditLog:
    entry = SourceAuditLog(
        source_id=source_id,
        action=action,
        actor_id=actor_id,
        previous=previous,
        changes=changes,
    )
    db.add(entry)
    await db.flush()
    return entry


async def list_audit_logs(
    db: AsyncSession,
    source_id: int,
    *,
    skip: int = 0,
    limit: int = 50,
) -> list[SourceAuditLog]:
    q = (
        select(SourceAuditLog)
        .where(SourceAuditLog.source_id == source_id)
        .order_by(SourceAuditLog.id.desc())
        .offset(skip)
        .limit(limit)
    )
    result = await db.execute(q)
    return list(result.scalars().all())


async def count_audit_logs(db: AsyncSession, source_id: int) -> int:
    q = select(func.count()).select_from(SourceAuditLog).where(
        SourceAuditLog.source_id == source_id
    )
    r = await db.execute(q)
    return int(r.scalar_one() or 0)
