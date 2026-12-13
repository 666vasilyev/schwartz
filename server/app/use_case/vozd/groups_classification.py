"""Распределение пользователя по группам темперамента/психотипа/потребностей (проект «воздействие»).

Отдельно от основного профилирования (use_case/vozd/profiling.py): тот же собранный
датасет пользователя (профиль, посты, комментарии), но свой короткий промт
(`user_groups_classification_system`), который просит у LLM сырые веса 0..1 по всем
22 кодам (601–604 / 701–708 / 801–810) без порогов — пороги и правило «к какой
подгруппе отнести» применяются уже в коде (см. normalize_groups):

  * темперамент — код с максимальным весом, если вес ≥ 0.4, иначе «mixed» (смешанный);
  * психотип — все коды с весом > 0.2 (пользователь может попасть в несколько подгрупп);
    если таких нет, но есть хоть какие-то основания (максимум > 0) — один приоритетный
    код; если оснований нет вовсе — пусто;
  * потребности — все коды с весом > 0.12 (независимые, можно не найти ни одной).

Результат пишется в те же строки `vozd_user_profiles` (колонки groups_*), отдельно от
основного LLM-профиля — у него свой computed_at/signature/llm.

Кроме того: подтверждение пользователя как участника конкретной социальной группы
(«верификация», vozd_group_verified_users) и сводка/выборка подгрупп по группе —
то, что дальше передаётся на анализ воздействия (см. subgroups_overview/subgroups_users).
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.infrastructure.clients.llm import ask_llm_json
from app.infrastructure.db.orm.models_vozd import VozdGroupVerifiedUser, VozdUser, VozdUserProfile
from app.infrastructure.db.orm.session import AsyncSessionLocal
from app.infrastructure.db.project_scope import PROJECT_VOZD, use_project_scope
from app.infrastructure.prompts import load_prompt
from app.use_case.vozd import blacklist as bl
from app.use_case.vozd import common
from app.use_case.vozd import profiling
from app.utils.logger import get_logger

logger = get_logger(__name__)

PROMPT_NAME = "user_groups_classification_system"
MAX_TOKENS = 2000  # 22 числовых поля + возможная markdown-обёртка модели — с запасом
DEFAULT_MAX_CHARS = 25_000  # свой (меньший, чем у основного профилирования) бюджет текстов — ради скорости:
# для 22 грубых чисел 0..1 не нужен весь объём данных, что и для полного качественного профиля

TEMPERAMENT_PRIMARY_MIN = 0.4  # ниже этого — «mixed» (смешанный темперамент)
PSYCHOTYPE_MIN = 0.2  # выше — попадает в подгруппу; пользователь может быть в нескольких
NEEDS_MIN = 0.12  # выше — потребность считается выраженной; может не найтись ни одной

MIXED_TEMPERAMENT = "mixed"
MIXED_TEMPERAMENT_NAME = "Смешанный темперамент"

_JOBS: dict[tuple[int, int], dict[str, Any]] = {}
_TASKS: set[asyncio.Task] = set()


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def prompt_hash() -> str:
    import hashlib

    return hashlib.sha1(load_prompt(PROMPT_NAME).encode("utf-8")).hexdigest()[:12]


def _num(v: Any) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    if f != f:  # NaN
        return 0.0
    return round(min(max(f, 0.0), 1.0), 3)


def _scores(raw: Any, names: dict[str, str]) -> dict[str, dict[str, Any]]:
    blk = raw if isinstance(raw, dict) else {}
    return {code: {"name": name, "score": _num(blk.get(code))} for code, name in names.items()}


def normalize_groups(raw: Any) -> dict[str, Any]:
    """Сырые веса LLM (0..1 по каждому из 22 кодов) → подгруппы по пороговым правилам."""
    if not isinstance(raw, dict):
        raise ValueError("ответ модели — не JSON-объект")

    temp_scores = _scores(raw.get("temperament"), profiling.TEMPERAMENT)
    best_code = max(temp_scores, key=lambda c: temp_scores[c]["score"])
    best_score = temp_scores[best_code]["score"]
    if best_score >= TEMPERAMENT_PRIMARY_MIN:
        temp_group, temp_group_name = best_code, temp_scores[best_code]["name"]
    else:
        temp_group, temp_group_name = MIXED_TEMPERAMENT, MIXED_TEMPERAMENT_NAME
    temperament = {"scores": temp_scores, "group": temp_group, "group_name": temp_group_name}

    psy_scores = _scores(raw.get("psychotype"), profiling.PSYCHOTYPE)
    psy_ordered = sorted(psy_scores, key=lambda c: (-psy_scores[c]["score"], c))
    psy_groups = [c for c in psy_ordered if psy_scores[c]["score"] > PSYCHOTYPE_MIN]
    if not psy_groups and psy_scores[psy_ordered[0]]["score"] > 0:
        psy_groups = [psy_ordered[0]]  # ни один код не превысил порог — приоритетный (хоть что-то выражено)
    # иначе (максимум == 0) — оснований определить нет, оставляем пусто
    psychotype = {"scores": psy_scores, "groups": psy_groups}

    needs_scores = _scores(raw.get("needs"), profiling.NEEDS)
    needs_present = [
        c for c in sorted(needs_scores, key=lambda c: (-needs_scores[c]["score"], c)) if needs_scores[c]["score"] > NEEDS_MIN
    ]
    needs = {"scores": needs_scores, "present": needs_present}

    return {"temperament": temperament, "psychotype": psychotype, "needs": needs}


# ── кэш и пересчёт (повторяет структуру use_case/vozd/profiling.py) ──────────


def job_key(user_id: int, group_id: int | None) -> tuple[int, int]:
    return (user_id, group_id or 0)


def job_state(user_id: int, group_id: int | None) -> dict[str, Any]:
    return dict(_JOBS.get(job_key(user_id, group_id)) or {"state": "idle"})


async def read_cached(db, user: VozdUser, group_id: int | None) -> dict[str, Any]:
    row = (
        await db.execute(
            select(VozdUserProfile).where(VozdUserProfile.user_id == user.id, VozdUserProfile.group_key == (group_id or 0))
        )
    ).scalar_one_or_none()
    out: dict[str, Any] = {
        "user": {"uid": common.user_uid(user.platform, user.external_id), "platform": user.platform, "external_id": user.external_id},
        "group_id": group_id,
        "recalculation": job_state(user.id, group_id),
    }
    if row is None or row.groups_status is None:
        out.update(status="not_computed", profile=None, computed_at=None, stale=False, stale_reasons=[])
        return out
    ds = await profiling.load_dataset(db, user, group_id)
    reasons = []
    if row.groups_signature != ds.signature:
        reasons.append("new_data")
    if (row.groups_llm or {}).get("prompt") != prompt_hash():
        reasons.append("prompt_changed")
    out.update(
        status=row.groups_status,
        profile=row.groups_profile,
        computed_at=common.iso(row.groups_computed_at),
        stale=bool(reasons),
        stale_reasons=reasons,
        data=row.groups_data,
        llm={k: v for k, v in (row.groups_llm or {}).items() if k != "prompt"},
    )
    return out


async def _work(job: dict[str, Any], user_id: int, p: dict[str, Any]) -> None:
    t0 = time.monotonic()
    async with AsyncSessionLocal() as db:
        use_project_scope(db, PROJECT_VOZD)
        user = await db.get(VozdUser, user_id)
        if user is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Пользователь не найден")
        ds = await profiling.load_dataset(db, user, p["group_id"])
    message, volume = profiling.render_message(ds, p["max_chars"])
    job["volume"] = volume
    system = load_prompt(PROMPT_NAME)
    raw = await ask_llm_json(
        message, system=system, temperature=0.1, max_tokens=MAX_TOKENS, provider=p["provider"], model=p["model"]
    )
    try:
        groups_profile = normalize_groups(raw)
    except ValueError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"LLM вернула непригодный ответ: {exc}") from exc
    if p["provider"] is None:
        from app.infrastructure.clients import llm_registry

        name, mdl = llm_registry.get_active()
        llm_used = {"provider": name, "model": p["model"] or mdl}
    else:
        llm_used = {"provider": p["provider"], "model": p["model"]}
    llm = {**llm_used, "prompt": prompt_hash(), "seconds": round(time.monotonic() - t0, 1)}
    row = {
        "user_id": user_id,
        "group_key": p["group_id"] or 0,
        "groups_status": "computed",
        "groups_profile": groups_profile,
        "groups_data": volume,
        "groups_llm": llm,
        "groups_signature": ds.signature,
        "groups_computed_at": _now(),
    }
    async with AsyncSessionLocal() as wdb:
        # status — колонка ОСНОВНОГО профиля (NOT NULL), её трогаем только при вставке новой строки:
        # если строки для (user_id, group_key) ещё не было, основной профиль в ней ещё не computed
        stmt = pg_insert(VozdUserProfile).values(**row, status="not_computed")
        await wdb.execute(
            stmt.on_conflict_do_update(
                constraint="uq_vozd_user_profiles",
                set_={k: row[k] for k in row if k not in ("user_id", "group_key")},
            )
        )
        await wdb.commit()


async def _run_job(job: dict[str, Any], user_id: int, p: dict[str, Any]) -> None:
    try:
        await _work(job, user_id, p)
        job["state"] = "done"
    except Exception as exc:  # noqa: BLE001
        job["state"] = "failed"
        job["error"] = f"{type(exc).__name__}: {str(getattr(exc, 'detail', exc))[:300]}"
        job["status_code"] = getattr(exc, "status_code", 500)
        logger.error("vozd_groups_classification_failed", user_id=user_id, error=job["error"], exc_info=exc)
    finally:
        job["finished_at"] = _now().isoformat()


async def recalculate(user_id: int, *, wait: bool, **kw: Any) -> dict[str, Any]:
    key = job_key(user_id, kw["group_id"])
    cur = _JOBS.get(key)
    if cur and cur.get("state") == "running":
        raise HTTPException(status.HTTP_409_CONFLICT, "Распределение этого пользователя по группам уже идёт")
    job: dict[str, Any] = {
        "state": "running",
        "started_at": _now().isoformat(),
        "finished_at": None,
        "group_id": kw["group_id"],
        "error": None,
    }
    _JOBS[key] = job
    if wait:
        await _run_job(job, user_id, kw)
        if job["state"] == "failed":
            raise HTTPException(job.get("status_code", 500), f"Распределение не удалось: {job['error']}")
    else:
        task = asyncio.create_task(_run_job(job, user_id, kw))
        _TASKS.add(task)
        task.add_done_callback(_TASKS.discard)
    return dict(job)


# ── верификация участника группы ─────────────────────────────────────────────


def _verified_item(v: VozdGroupVerifiedUser, user: VozdUser | None) -> dict[str, Any]:
    return {
        "id": v.id,
        "uid": common.user_uid(v.platform, v.external_id),
        "platform": v.platform,
        "external_id": v.external_id,
        "first_name": user.first_name if user else None,
        "last_name": user.last_name if user else None,
        "username": user.username if user else None,
        "avatar_url": common.avatar_url(user) if user else None,
        "note": v.note,
        "created_at": common.iso(v.created_at),
    }


async def list_verified(db, group_id: int) -> dict[str, Any]:
    from app.use_case.vozd.groups import _get_group  # noqa: PLC0415

    await _get_group(db, group_id)
    rows = list(
        (
            await db.execute(
                select(VozdGroupVerifiedUser).where(VozdGroupVerifiedUser.group_id == group_id).order_by(VozdGroupVerifiedUser.id)
            )
        ).scalars()
    )
    users: dict[tuple[str, int], VozdUser] = {}
    if rows:
        found = (
            await db.execute(
                select(VozdUser).where(
                    VozdUser.platform.in_({r.platform for r in rows}),
                    VozdUser.external_id.in_([r.external_id for r in rows]),
                )
            )
        ).scalars()
        users = {(u.platform, u.external_id): u for u in found}
    return {"items": [_verified_item(r, users.get((r.platform, r.external_id))) for r in rows]}


async def verify_add(db, group_id: int, uid: str, note: str | None) -> dict[str, Any]:
    from app.use_case.vozd.groups import _get_group  # noqa: PLC0415

    await _get_group(db, group_id)
    platform, external_id = bl.parse_uid(uid)
    stmt = pg_insert(VozdGroupVerifiedUser).values(
        group_id=group_id, platform=platform, external_id=external_id, note=note
    )
    stmt = stmt.on_conflict_do_update(constraint="uq_vozd_group_verified_users", set_={"note": note})
    await db.execute(stmt)
    await db.flush()
    row = (
        await db.execute(
            select(VozdGroupVerifiedUser).where(
                VozdGroupVerifiedUser.group_id == group_id,
                VozdGroupVerifiedUser.platform == platform,
                VozdGroupVerifiedUser.external_id == external_id,
            )
        )
    ).scalar_one()
    user = (
        await db.execute(select(VozdUser).where(VozdUser.platform == platform, VozdUser.external_id == external_id))
    ).scalar_one_or_none()
    return _verified_item(row, user)


async def verify_remove(db, group_id: int, uid: str) -> dict[str, Any]:
    from app.use_case.vozd.groups import _get_group  # noqa: PLC0415

    await _get_group(db, group_id)
    platform, external_id = bl.parse_uid(uid)
    row = (
        await db.execute(
            select(VozdGroupVerifiedUser).where(
                VozdGroupVerifiedUser.group_id == group_id,
                VozdGroupVerifiedUser.platform == platform,
                VozdGroupVerifiedUser.external_id == external_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Пользователь не в списке верифицированных участников этой группы")
    await db.delete(row)
    await db.flush()
    return {"removed": True}


# ── подгруппы: сводка и выборка (то, что передаётся дальше на анализ воздействия) ──

_KIND_CODES = {
    "temperament": {**profiling.TEMPERAMENT, MIXED_TEMPERAMENT: MIXED_TEMPERAMENT_NAME},
    "psychotype": profiling.PSYCHOTYPE,
    "need": profiling.NEEDS,
}


def _verified_user_ids(verified: list[VozdGroupVerifiedUser]) -> list[tuple[str, int]]:
    return [(v.platform, v.external_id) for v in verified]


async def _verified_with_profiles(db, group_id: int) -> list[tuple[VozdUser, dict[str, Any] | None]]:
    """Верифицированные участники группы + их groups_profile (None — ещё не распределён)."""
    verified = list(
        (await db.execute(select(VozdGroupVerifiedUser).where(VozdGroupVerifiedUser.group_id == group_id))).scalars()
    )
    if not verified:
        return []
    pairs = _verified_user_ids(verified)
    users = list(
        (
            await db.execute(
                select(VozdUser).where(
                    VozdUser.platform.in_({p for p, _e in pairs}), VozdUser.external_id.in_([e for _p, e in pairs])
                )
            )
        ).scalars()
    )
    by_key = {(u.platform, u.external_id): u for u in users}
    out: list[tuple[VozdUser, dict[str, Any] | None]] = []
    user_ids = [u.id for u in users]
    profiles: dict[int, dict[str, Any] | None] = {}
    if user_ids:
        rows = list(
            (
                await db.execute(
                    select(VozdUserProfile).where(VozdUserProfile.user_id.in_(user_ids), VozdUserProfile.group_key == group_id)
                )
            ).scalars()
        )
        profiles = {r.user_id: r.groups_profile for r in rows if r.groups_status == "computed"}
    for p, e in pairs:
        u = by_key.get((p, e))
        if u is None:
            continue
        out.append((u, profiles.get(u.id)))
    return out


async def subgroups_overview(db, group_id: int) -> dict[str, Any]:
    """Разбивка верифицированных и уже распределённых участников группы по подгруппам."""
    from app.use_case.vozd.groups import _get_group  # noqa: PLC0415

    await _get_group(db, group_id)
    items = await _verified_with_profiles(db, group_id)
    counts = {"temperament": {}, "psychotype": {}, "need": {}}
    classified = 0
    for _u, profile in items:
        if profile is None:
            continue
        classified += 1
        counts["temperament"][profile["temperament"]["group"]] = counts["temperament"].get(profile["temperament"]["group"], 0) + 1
        for code in profile["psychotype"]["groups"]:
            counts["psychotype"][code] = counts["psychotype"].get(code, 0) + 1
        for code in profile["needs"]["present"]:
            counts["need"][code] = counts["need"].get(code, 0) + 1

    def _rows(kind: str) -> list[dict[str, Any]]:
        names = _KIND_CODES[kind]
        return sorted(
            (
                {"code": code, "name": names.get(code, code), "count": cnt}
                for code, cnt in counts[kind].items()
            ),
            key=lambda r: -r["count"],
        )

    return {
        "group_id": group_id,
        "verified_total": len(items),
        "classified_total": classified,
        "temperament": _rows("temperament"),
        "psychotype": _rows("psychotype"),
        "need": _rows("need"),
    }


async def subgroups_users(db, group_id: int, kind: str, code: str) -> dict[str, Any]:
    """Пользователи верифицированной группы, попавшие в конкретную подгруппу (например, «Пенза — Сангвиник»).

    Это и есть выборка, которую дальше передают на анализ воздействия."""
    from app.use_case.vozd.groups import _get_group  # noqa: PLC0415

    if kind not in _KIND_CODES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "kind: temperament | psychotype | need")
    if code not in _KIND_CODES[kind]:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Неизвестный код для '{kind}': {code}")
    await _get_group(db, group_id)
    items = await _verified_with_profiles(db, group_id)
    out = []
    for u, profile in items:
        if profile is None:
            continue
        hit = (
            (kind == "temperament" and profile["temperament"]["group"] == code)
            or (kind == "psychotype" and code in profile["psychotype"]["groups"])
            or (kind == "need" and code in profile["needs"]["present"])
        )
        if hit:
            out.append(
                {
                    "uid": common.user_uid(u.platform, u.external_id),
                    "platform": u.platform,
                    "external_id": u.external_id,
                    "first_name": u.first_name,
                    "last_name": u.last_name,
                    "username": u.username,
                    "avatar_url": common.avatar_url(u),
                }
            )
    return {
        "group_id": group_id,
        "kind": kind,
        "code": code,
        "name": _KIND_CODES[kind][code],
        "count": len(out),
        "users": out,
    }
