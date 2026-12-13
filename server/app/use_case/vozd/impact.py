"""Анализ воздействия: выбор добровольно приемлемых методов/способов воздействия по
социальной группе/подгруппе, через экспертную базу знаний на SWI-Prolog (см.
server/prolog/README.txt и infrastructure/clients/prolog_client.py).

Что берём из своих данных (groups_classification.py), что — заглушки, и почему:

  * социальные_группы / подгруппы_в_группе / пользователи_в_подгруппе — реальные:
    SocialGroup (название группы), подгруппы = коды темперамента (601–604, плюс 600
    для «смешанного» — см. groups_classification.MIXED_TEMPERAMENT), психотипа
    (701–708) и потребностей (801–810); коды уже глобально уникальны по диапазонам,
    это и требуется экспертной базе («Подгруппы должны иметь глобально уникальные ID»).
    Состав — через ту же логику, что subgroups_users() (верифицированные + с
    посчитанным groups_profile участники группы).
  * профиль_по_темпераметру/психотипу/потребностям — реальные: те же сырые веса
    0..1 по всем кодам, что хранятся в groups_profile (нормализуются на сумму, т.к.
    экспертная база ожидает профиль как распределение). Используются только для
    ситуативного коэффициента риска (risks.pl), не для порога приёмки метода.
  * профиль_по_категориям (код лемма-категорий 1–72, "kat"-измерение риска) — НЕ
    заполняется: нет надёжного соответствия между живой БД vozd_value_categories и
    жёсткой нумерацией 1–72 экспертной базы (см. server/prolog/kategorii_lemm.pl).
    Объявлен как :- dynamic с пустым множеством фактов — вклад этого измерения
    риска всегда 0, остальные три измерения считаются по реальным данным.
  * согласие_на_метод/предпочтение_метода (и их аналоги для «способов») — ЗАГЛУШКИ
    из самой экспертной базы (rules_comm_methods.pl: все согласны на всё с
    предпочтением 0.6) — по явному решению пользователя («пока не нужно
    проектировать эти данные с нуля»). Как появятся реальные данные согласия —
    достаточно подменить эти факты в server/prolog/rules_comm_methods.pl, бридж
    и роуты менять не придётся.
  * предпочтение_ситуация(человек, метод, 0..1) — НЕ активируется: в поставке эти
    строки закомментированы, ситуативный коэффициент реально считается через
    risks.pl/риск_человека по профилю (см. выше), а не по отдельным фактам на пару
    человек-метод, которых у нас и нет.

ID участников в Prolog — VozdUser.id (уже целые, уникальные в рамках БД).
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.clients.prolog_client import PrologError, prolog_atom, query_rows
from app.use_case.vozd import groups_classification as gc
from app.use_case.vozd import profiling
from app.use_case.vozd.groups import _get_group

# Группы кодов в справочнике группа_код/3 (аргумент 1) — произвольные целые,
# должны быть согласованы между собой и с web_rules.pl/kod_kat_*.pl (6/7/8 —
# как в оригинальной базе и в "связка с мониторингом.txt").
_CODE_KIND = 6  # temperament
_PSY_KIND = 7  # psychotype
_NEED_KIND = 8  # needs

MIXED_TEMPERAMENT_CODE = 600  # «смешанный» темперамент — не входит в 601–604, но свободен


def _atom_fact(name: str, *args: Any) -> str:
    """Собирает один факт name(args...). — строковые аргументы экранируются как
    безопасные Prolog-атомы (через prolog_atom), числа — как есть."""
    parts = []
    for a in args:
        if isinstance(a, str):
            parts.append(prolog_atom(a))
        else:
            parts.append(str(a))
    return f"{name}({','.join(parts)})."


async def _group_members_with_profiles(db: AsyncSession, group_id: int) -> tuple[Any, list[tuple[int, dict | None]]]:
    group = await _get_group(db, group_id)
    items = await gc._verified_with_profiles(db, group_id)  # noqa: SLF001 — тот же набор, что у subgroups_users
    return group, [(u.id, profile) for u, profile in items]


def _normalized(scores: dict[str, dict[str, Any]]) -> dict[int, float]:
    """{"601": {"score": 0.3, ...}, ...} → {601: нормированный_вес, ...} (сумма 1, если
    хоть один вес > 0; иначе пусто — профиль по этому измерению не заполняется)."""
    total = sum(v["score"] for v in scores.values())
    if total <= 0:
        return {}
    return {int(code): v["score"] / total for code, v in scores.items()}


def build_facts(group_id: int, group_name: str, members: list[tuple[int, dict | None]]) -> str:
    """Текст сгенерированных Prolog-фактов для одной социальной группы: сама группа,
    подгруппы (коды темперамента/психотипа/потребностей с хотя бы одним участником),
    членство и профильные веса классифицированных участников."""
    lines: list[str] = [":- encoding(utf8).", ":- dynamic профиль_по_категориям/3."]

    lines.append(_atom_fact("социальные_группы", group_id, group_name))

    for code, name in profiling.TEMPERAMENT.items():
        lines.append(_atom_fact("группа_код", _CODE_KIND, int(code), name))
    lines.append(_atom_fact("группа_код", _CODE_KIND, MIXED_TEMPERAMENT_CODE, gc.MIXED_TEMPERAMENT_NAME))
    for code, name in profiling.PSYCHOTYPE.items():
        lines.append(_atom_fact("группа_код", _PSY_KIND, int(code), name))
    for code, name in profiling.NEEDS.items():
        lines.append(_atom_fact("группа_код", _NEED_KIND, int(code), name))

    subgroup_members: dict[int, list[int]] = {}
    temp_lines: list[str] = []
    psy_lines: list[str] = []
    need_lines: list[str] = []

    for user_id, profile in members:
        if profile is None:
            continue  # верифицирован, но ещё не классифицирован LLM — не попадает ни в одну подгруппу

        temp_code = profile["temperament"]["group"]
        temp_subgroup = MIXED_TEMPERAMENT_CODE if temp_code == gc.MIXED_TEMPERAMENT else int(temp_code)
        subgroup_members.setdefault(temp_subgroup, []).append(user_id)
        for code in profile["psychotype"]["groups"]:
            subgroup_members.setdefault(int(code), []).append(user_id)
        for code in profile["needs"]["present"]:
            subgroup_members.setdefault(int(code), []).append(user_id)

        for code_int, weight in _normalized(profile["temperament"]["scores"]).items():
            temp_lines.append(_atom_fact("профиль_по_темпераметру", user_id, code_int, round(weight, 6)))
        for code_int, weight in _normalized(profile["psychotype"]["scores"]).items():
            psy_lines.append(_atom_fact("профиль_по_психотипу", user_id, code_int, round(weight, 6)))
        for code_int, weight in _normalized(profile["needs"]["scores"]).items():
            need_lines.append(_atom_fact("профиль_по_потребностям", user_id, code_int, round(weight, 6)))

    names_by_code = {int(c): n for c, n in profiling.TEMPERAMENT.items()}
    names_by_code[MIXED_TEMPERAMENT_CODE] = gc.MIXED_TEMPERAMENT_NAME
    names_by_code.update({int(c): n for c, n in profiling.PSYCHOTYPE.items()})
    names_by_code.update({int(c): n for c, n in profiling.NEEDS.items()})

    # Клаузы одного предиката держим рядом (без этого swipl сыплет безобидные, но
    # шумные "Clauses ... are not together in the source-file" на каждый разрыв).
    for subgroup_code, user_ids in subgroup_members.items():
        name = names_by_code.get(subgroup_code, str(subgroup_code))
        lines.append(_atom_fact("подгруппы_в_группе", group_id, subgroup_code, name))
    for subgroup_code, user_ids in subgroup_members.items():
        for uid in user_ids:
            lines.append(_atom_fact("пользователи_в_подгруппе", subgroup_code, uid))

    lines.extend(temp_lines)
    lines.extend(psy_lines)
    lines.extend(need_lines)
    return "\n".join(lines) + "\n"


async def _facts_for_group(db: AsyncSession, group_id: int) -> str:
    group, members = await _group_members_with_profiles(db, group_id)
    return build_facts(group_id, group.name, members)


async def _run(predicate: str, args: list[Any], extra_facts: str) -> list[dict[str, Any]]:
    try:
        return await query_rows(predicate, args, extra_facts=extra_facts)
    except PrologError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Экспертная база (SWI-Prolog) вернула ошибку: {exc}") from exc


async def social_groups(db: AsyncSession, group_id: int) -> list[dict[str, Any]]:
    facts = await _facts_for_group(db, group_id)
    return await _run("web_social_groups", [], facts)


async def subgroups(db: AsyncSession, group_id: int) -> list[dict[str, Any]]:
    facts = await _facts_for_group(db, group_id)
    return await _run("web_subgroups", [group_id], facts)


async def members(db: AsyncSession, group_id: int, subgroup_id: int) -> list[dict[str, Any]]:
    facts = await _facts_for_group(db, group_id)
    return await _run("web_members", [group_id, subgroup_id], facts)


async def method_rows(db: AsyncSession, group_id: int, subgroup_id: int) -> list[dict[str, Any]]:
    facts = await _facts_for_group(db, group_id)
    return await _run("web_method_rows", [group_id, subgroup_id], facts)


async def person_methods(db: AsyncSession, group_id: int, subgroup_id: int, person_id: int) -> list[dict[str, Any]]:
    facts = await _facts_for_group(db, group_id)
    return await _run("web_person_methods", [group_id, subgroup_id, person_id], facts)


async def way_rows(db: AsyncSession, group_id: int, subgroup_id: int) -> list[dict[str, Any]]:
    facts = await _facts_for_group(db, group_id)
    return await _run("web_way_rows", [group_id, subgroup_id], facts)


async def person_ways(db: AsyncSession, group_id: int, subgroup_id: int, person_id: int) -> list[dict[str, Any]]:
    facts = await _facts_for_group(db, group_id)
    return await _run("web_person_ways", [group_id, subgroup_id, person_id], facts)
