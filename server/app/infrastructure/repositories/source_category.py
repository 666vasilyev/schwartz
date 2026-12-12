"""CRUD-репозиторий для source_categories."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.infrastructure.db.orm.models import Source, SourceCategoryModel

_OMIT = object()


async def get_category(
    db: AsyncSession, name: str, *, load_sources: bool = False
) -> SourceCategoryModel | None:
    q = select(SourceCategoryModel).where(SourceCategoryModel.name == name)
    if load_sources:
        q = q.options(selectinload(SourceCategoryModel.sources))
    res = await db.execute(q)
    return res.scalar_one_or_none()


async def list_categories(
    db: AsyncSession, *, skip: int = 0, limit: int = 100
) -> tuple[list[SourceCategoryModel], int]:
    total_res = await db.execute(
        select(func.count()).select_from(SourceCategoryModel)
    )
    total = int(total_res.scalar_one())
    res = await db.execute(
        select(SourceCategoryModel)
        .order_by(SourceCategoryModel.name.asc())
        .offset(skip)
        .limit(limit)
    )
    return list(res.scalars().all()), total


def _check_columns(extra: dict[str, str | None]) -> dict[str, str | None]:
    """Дополнительные поля (данные регулятора) — только существующие колонки source_categories."""
    unknown = [k for k in extra if k not in SourceCategoryModel.__table__.columns]
    if unknown:
        raise TypeError(f"Неизвестные поля категории: {unknown}")
    return extra


async def create_category(
    db: AsyncSession,
    *,
    name: str,
    description: str | None,
    decision_center_email: str | None = None,
    **regulator: str | None,
) -> SourceCategoryModel:
    obj = SourceCategoryModel(
        name=name,
        description=description,
        decision_center_email=decision_center_email,
        **_check_columns(regulator),
    )
    db.add(obj)
    await db.flush()
    await db.refresh(obj)
    return obj


async def update_category(
    db: AsyncSession,
    obj: SourceCategoryModel,
    *,
    name: str | None = None,
    description: str | None = None,
    decision_center_email: str | None | object = _OMIT,
    **regulator: str | None,
) -> SourceCategoryModel:
    if name is not None:
        obj.name = name
    if description is not None:
        obj.description = description
    # _OMIT — поле не трогаем; None — адрес очищается
    if decision_center_email is not _OMIT:
        obj.decision_center_email = decision_center_email
    # Поля регулятора: переданные (в т.ч. None — очистка) записываются, остальные не трогаем
    for key, value in _check_columns(regulator).items():
        setattr(obj, key, value)
    await db.flush()
    await db.refresh(obj)
    return obj


async def get_category_sources(db: AsyncSession, name: str) -> list[Source]:
    """Возвращает источники категории (только не удалённые)."""
    res = await db.execute(
        select(SourceCategoryModel)
        .options(
            selectinload(SourceCategoryModel.sources).selectinload(Source.categories)
        )
        .where(SourceCategoryModel.name == name)
    )
    obj = res.scalar_one_or_none()
    if obj is None:
        return []
    return [s for s in obj.sources if s.deleted_at is None]


async def delete_category(db: AsyncSession, obj: SourceCategoryModel) -> None:
    await db.delete(obj)
    await db.flush()
