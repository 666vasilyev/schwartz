"""Анализ воздействия: добровольно приемлемые методы/способы воздействия по
социальной группе/подгруппе (экспертная база SWI-Prolog, см. use_case/vozd/impact.py
и server/prolog/README.txt). Подгруппа — код темперамента (601–604, 600 — «смешанный»),
психотипа (701–708) или потребности (801–810); см. GET .../subgroups за списком с ID."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Path
from sqlalchemy.ext.asyncio import AsyncSession

from app.presentation.api.dependencies import get_current_user
from app.presentation.api.routes.vozd import get_vozd_session
from app.use_case.vozd import impact

router = APIRouter(prefix="/api/v1/vozd/impact", tags=["Vozd impact (Prolog)"], dependencies=[Depends(get_current_user)])

_GROUP = Path(..., ge=1, description="ID социальной группы")
_SUBGROUP = Path(..., description="ID подгруппы: код темперамента/психотипа/потребности (см. .../subgroups)")
_PERSON = Path(..., ge=1, description="ID участника (VozdUser.id, см. .../members)")


@router.get("/groups/{group_id}/subgroups", summary="Подгруппы группы (темперамент/психотип/потребности)")
async def get_subgroups(group_id: int = _GROUP, db: AsyncSession = Depends(get_vozd_session)) -> list[dict[str, Any]]:
    return await impact.subgroups(db, group_id)


@router.get("/groups/{group_id}/subgroups/{subgroup_id}/members", summary="Участники подгруппы")
async def get_members(
    group_id: int = _GROUP, subgroup_id: int = _SUBGROUP, db: AsyncSession = Depends(get_vozd_session)
) -> list[dict[str, Any]]:
    return await impact.members(db, group_id, subgroup_id)


@router.get("/groups/{group_id}/subgroups/{subgroup_id}/methods", summary="Приемлемые методы воздействия по подгруппе")
async def get_methods(
    group_id: int = _GROUP, subgroup_id: int = _SUBGROUP, db: AsyncSession = Depends(get_vozd_session)
) -> list[dict[str, Any]]:
    """Вес/охват/статус по каждому методу, плюс ситуативный множитель (по профилю
    темперамента/психотипа/потребностей участников — см. use_case/vozd/impact.py)."""
    return await impact.method_rows(db, group_id, subgroup_id)


@router.get(
    "/groups/{group_id}/subgroups/{subgroup_id}/members/{person_id}/methods",
    summary="Приемлемые методы воздействия для одного участника",
)
async def get_person_methods(
    group_id: int = _GROUP, subgroup_id: int = _SUBGROUP, person_id: int = _PERSON, db: AsyncSession = Depends(get_vozd_session)
) -> list[dict[str, Any]]:
    return await impact.person_methods(db, group_id, subgroup_id, person_id)


@router.get("/groups/{group_id}/subgroups/{subgroup_id}/ways", summary="Приемлемые способы воздействия по подгруппе")
async def get_ways(
    group_id: int = _GROUP, subgroup_id: int = _SUBGROUP, db: AsyncSession = Depends(get_vozd_session)
) -> list[dict[str, Any]]:
    return await impact.way_rows(db, group_id, subgroup_id)


@router.get(
    "/groups/{group_id}/subgroups/{subgroup_id}/members/{person_id}/ways",
    summary="Приемлемые способы воздействия для одного участника",
)
async def get_person_ways(
    group_id: int = _GROUP, subgroup_id: int = _SUBGROUP, person_id: int = _PERSON, db: AsyncSession = Depends(get_vozd_session)
) -> list[dict[str, Any]]:
    return await impact.person_ways(db, group_id, subgroup_id, person_id)
