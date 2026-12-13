"""Роль пользователя внутри социальной группы (проект «воздействие»): лидер мнений /
генератор контента / распространитель / активный участник / пассивный участник.

В отличие от профиля и групп по темпераменту (не зависят от конкретной группы или
опциональны по ней), роль осмысленна только «в разрезе» одной социальной группы —
один и тот же человек может быть лидером в одной группе и пассивным наблюдателем в
другой. Поэтому group_id здесь обязателен (не 0/«все данные», как у profiling/
groups_classification).

Алгоритм простой: деterministически считаем сводку активности пользователя именно в
этой группе (свои посты и их вовлечённость, комментарии, полученные на них ответы),
отдаём сводку и несколько примеров текстов в LLM (промт `user_role_system`), LLM
выбирает одну из 5 ролей с уверенностью и коротким обоснованием. Результат — в
отдельной таблице `vozd_user_roles` (ключ user_id+group_id).
"""
from __future__ import annotations

import asyncio
import hashlib
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import BigInteger, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.infrastructure.clients import llm_registry
from app.infrastructure.clients.llm import ask_llm_json
from app.infrastructure.db.orm.models import Post, PostComment, Source
from app.infrastructure.db.orm.models_vozd import VozdUser, VozdUserRole
from app.infrastructure.db.orm.session import AsyncSessionLocal
from app.infrastructure.db.project_scope import PROJECT_VOZD, use_project_scope
from app.infrastructure.prompts import load_prompt
from app.use_case.vozd import blacklist as bl
from app.use_case.vozd import common
from app.use_case.vozd.profiling import _clip, _eng  # переиспользуем те же помощники, что в profiling.py
from app.utils.logger import get_logger

logger = get_logger(__name__)

PROMPT_NAME = "user_role_system"
MAX_TOKENS = 700  # с запасом: модель иногда оборачивает ответ в ```json и тратит токены на это
SAMPLE_TEXTS = 12  # сколько примеров постов/комментариев пользователя показать модели
TEXT_LIMIT = 400

ROLES = {
    1: "Лидеры общественного мнения",
    2: "Генераторы контента",
    3: "Распространители информации",
    4: "Активные участники дискуссий",
    5: "Пассивные участники",
}
ROLE_DESCRIPTION = {
    1: "Пользователи, обладающие выраженным информационным влиянием внутри сообщества",
    2: "Пользователи, создающие оригинальные информационные материалы и инициирующие обсуждения",
    3: "Пользователи, преимущественно распространяющие и транслирующие существующие информационные материалы",
    4: "Пользователи, регулярно участвующие в обсуждениях, выражающие собственное мнение и взаимодействующие с другими участниками",
    5: "Пользователи с низким уровнем наблюдаемой публикационной и коммуникативной активности",
}

_JOBS: dict[tuple[int, int], dict[str, Any]] = {}
_BULK_JOBS: dict[int, dict[str, Any]] = {}
_TASKS: set[asyncio.Task] = set()


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def prompt_hash() -> str:
    return hashlib.sha1(load_prompt(PROMPT_NAME).encode("utf-8")).hexdigest()[:12]


def job_key(user_id: int, group_id: int) -> tuple[int, int]:
    return (user_id, group_id)


def job_state(user_id: int, group_id: int) -> dict[str, Any]:
    return dict(_JOBS.get(job_key(user_id, group_id)) or {"state": "idle"})


def bulk_job_state(group_id: int) -> dict[str, Any]:
    return dict(_BULK_JOBS.get(group_id) or {"state": "idle"})


# ── сводка активности пользователя в группе ──────────────────────────────────


async def _activity(db, user: VozdUser, sources: list[Source], flt) -> dict[str, Any]:
    """Деterministические метрики: свои посты (и репосты) в источниках группы,
    комментарии и полученные на них ответы. Используется и для признаков роли
    (в промте), и как `data` в кэше — для воспроизводимости расчёта."""
    stype = "vk" if user.platform == "vk" else "telegram"
    src_ids = [s.id for s in sources if s.source_type == stype]

    own_posts: list[dict[str, Any]] = []
    if src_ids:
        rows = (
            await db.execute(
                select(Post)
                .where(Post.source_id.in_(src_ids), Post.payload["author_id"].astext.cast(BigInteger) == user.external_id)
                .order_by(Post.published_at.desc().nulls_last())
                .limit(500)
            )
        ).scalars()
        for p in rows:
            is_repost = bool((p.payload or {}).get("repost"))
            own_posts.append({"repost": is_repost, "eng": _eng(p.reactions), "text": _clip(p.text, TEXT_LIMIT)})

    comments: list[dict[str, Any]] = []
    own_comment_ids: list[int] = []
    replies_received = 0
    if src_ids:
        conds = [Source.source_type == stype, PostComment.from_id == user.external_id, Source.id.in_(src_ids)]
        visible = bl.comment_visible(flt, sources)
        if visible is not None:
            conds.append(visible)
        rows = (
            await db.execute(
                select(PostComment.id, PostComment.text)
                .join(Post, Post.id == PostComment.post_id)
                .join(Source, Source.id == Post.source_id)
                .where(*conds)
                .order_by(PostComment.published_at.desc().nulls_last())
                .limit(2000)
            )
        ).all()
        own_comment_ids = [cid for cid, _t in rows]
        comments = [{"text": _clip(t, TEXT_LIMIT)} for _cid, t in rows]
        if own_comment_ids:
            replies_received = int(
                (
                    await db.execute(select(func.count()).select_from(PostComment).where(PostComment.parent_id.in_(own_comment_ids)))
                ).scalar_one()
            )

    own_eng = sum(p["eng"] for p in own_posts)
    return {
        "own_posts": sum(1 for p in own_posts if not p["repost"]),
        "own_reposts": sum(1 for p in own_posts if p["repost"]),
        "own_posts_engagement": own_eng,
        "comments": len(comments),
        "replies_received": replies_received,
        "samples": [p["text"] for p in own_posts if not p["repost"] and p["text"]][: SAMPLE_TEXTS // 2]
        + [c["text"] for c in comments if c["text"]][: SAMPLE_TEXTS // 2],
    }


def _render_message(user: VozdUser, activity: dict[str, Any]) -> str:
    lines = [
        "[СВОДКА АКТИВНОСТИ В ГРУППЕ]",
        f"собственных публикаций: {activity['own_posts']}, репостов: {activity['own_reposts']}, "
        f"суммарная вовлечённость по ним: {activity['own_posts_engagement']}",
        f"комментариев оставлено: {activity['comments']}, ответов на них от других получено: {activity['replies_received']}",
    ]
    if activity["samples"]:
        lines.append("[ПРИМЕРЫ ТЕКСТОВ]")
        lines.extend(f"- {s}" for s in activity["samples"])
    else:
        lines.append("[ПРИМЕРЫ ТЕКСТОВ]\nнет данных")
    return "\n".join(lines)


def _signature(activity: dict[str, Any]) -> str:
    sig_src = (activity["own_posts"], activity["own_reposts"], activity["comments"], activity["replies_received"])
    return hashlib.sha1(repr(sig_src).encode()).hexdigest()[:16]


def normalize_role(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("ответ модели — не JSON-объект")
    try:
        code = int(raw.get("role"))
    except (TypeError, ValueError):
        code = None
    if code not in ROLES:
        raise ValueError(f"неизвестный код роли: {raw.get('role')!r}")
    confidence = raw.get("confidence")
    try:
        confidence = round(min(max(float(confidence), 0.0), 1.0), 3)
    except (TypeError, ValueError):
        confidence = 0.0
    reasoning = raw.get("reasoning")
    reasoning = " ".join(reasoning.split())[:400] if isinstance(reasoning, str) else ""
    return {"role": code, "role_name": ROLES[code], "confidence": confidence, "reasoning": reasoning}


# ── кэш и пересчёт (один пользователь) ───────────────────────────────────────


async def read_cached(db, user: VozdUser, group_id: int) -> dict[str, Any]:
    row = (
        await db.execute(select(VozdUserRole).where(VozdUserRole.user_id == user.id, VozdUserRole.group_id == group_id))
    ).scalar_one_or_none()
    out: dict[str, Any] = {
        "user": {"uid": common.user_uid(user.platform, user.external_id), "platform": user.platform, "external_id": user.external_id},
        "group_id": group_id,
        "recalculation": job_state(user.id, group_id),
    }
    if row is None:
        out.update(status="not_computed", role=None, computed_at=None, stale=False, stale_reasons=[])
        return out
    from app.use_case.vozd.groups import _get_group  # noqa: PLC0415

    g = await _get_group(db, group_id)
    sources = await common.group_sources(db, group_id)
    flt = await bl.load_filter(db, group_id, sources)
    activity = await _activity(db, user, sources, flt)
    reasons = []
    if row.signature != _signature(activity):
        reasons.append("new_data")
    if (row.llm or {}).get("prompt") != prompt_hash():
        reasons.append("prompt_changed")
    out.update(
        status="computed",
        role={"role": row.role_code, "role_name": ROLES.get(row.role_code, "?"), "confidence": row.confidence, "reasoning": row.reasoning},
        computed_at=common.iso(row.computed_at),
        stale=bool(reasons),
        stale_reasons=reasons,
        data=row.data,
        llm={k: v for k, v in (row.llm or {}).items() if k != "prompt"},
    )
    return out


async def _work(job: dict[str, Any], user_id: int, group_id: int, provider: str | None, model: str | None) -> None:
    t0 = time.monotonic()
    async with AsyncSessionLocal() as db:
        use_project_scope(db, PROJECT_VOZD)
        user = await db.get(VozdUser, user_id)
        if user is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Пользователь не найден")
        sources = await common.group_sources(db, group_id)
        flt = await bl.load_filter(db, group_id, sources)
        activity = await _activity(db, user, sources, flt)
    message = _render_message(user, activity)
    system = load_prompt(PROMPT_NAME)
    raw = await ask_llm_json(message, system=system, temperature=0.2, max_tokens=MAX_TOKENS, provider=provider, model=model)
    try:
        role = normalize_role(raw)
    except ValueError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"LLM вернула непригодный ответ: {exc}") from exc
    if provider is None:
        name, mdl = llm_registry.get_active()
        llm_used = {"provider": name, "model": model or mdl}
    else:
        llm_used = {"provider": provider, "model": model}
    llm = {**llm_used, "prompt": prompt_hash(), "seconds": round(time.monotonic() - t0, 1)}
    row = {
        "user_id": user_id,
        "group_id": group_id,
        "role_code": role["role"],
        "confidence": role["confidence"],
        "reasoning": role["reasoning"],
        "data": activity,
        "llm": llm,
        "signature": _signature(activity),
        "computed_at": _now(),
    }
    async with AsyncSessionLocal() as wdb:
        stmt = pg_insert(VozdUserRole).values(**row)
        await wdb.execute(
            stmt.on_conflict_do_update(
                constraint="uq_vozd_user_roles",
                set_={k: row[k] for k in ("role_code", "confidence", "reasoning", "data", "llm", "signature", "computed_at")},
            )
        )
        await wdb.commit()


async def _run_job(job: dict[str, Any], user_id: int, group_id: int, provider: str | None, model: str | None) -> None:
    try:
        await _work(job, user_id, group_id, provider, model)
        job["state"] = "done"
    except Exception as exc:  # noqa: BLE001
        job["state"] = "failed"
        job["error"] = f"{type(exc).__name__}: {str(getattr(exc, 'detail', exc))[:300]}"
        job["status_code"] = getattr(exc, "status_code", 500)
        logger.error("vozd_role_failed", user_id=user_id, group_id=group_id, error=job["error"], exc_info=exc)
    finally:
        job["finished_at"] = _now().isoformat()


async def recalculate(user_id: int, group_id: int, *, wait: bool, provider: str | None = None, model: str | None = None) -> dict[str, Any]:
    key = job_key(user_id, group_id)
    cur = _JOBS.get(key)
    if cur and cur.get("state") == "running":
        raise HTTPException(status.HTTP_409_CONFLICT, "Определение роли этого пользователя уже идёт")
    job: dict[str, Any] = {"state": "running", "started_at": _now().isoformat(), "finished_at": None, "group_id": group_id, "error": None}
    _JOBS[key] = job
    if wait:
        await _run_job(job, user_id, group_id, provider, model)
        if job["state"] == "failed":
            raise HTTPException(job.get("status_code", 500), f"Определение роли не удалось: {job['error']}")
    else:
        task = asyncio.create_task(_run_job(job, user_id, group_id, provider, model))
        _TASKS.add(task)
        task.add_done_callback(_TASKS.discard)
    return dict(job)


# ── массовый пересчёт по всей группе (все обнаруженные участники) ───────────


async def recalculate_group(group_id: int, *, provider: str | None, model: str | None) -> None:
    """Последовательно определяет роль каждого обнаруженного участника группы
    (common.participants_query — те же посты/комментарии, что и в /groups/{id}/data,
    с учётом чёрных списков). Состояние — bulk_job_state(group_id)."""
    job = _BULK_JOBS[group_id]
    try:
        async with AsyncSessionLocal() as db:
            use_project_scope(db, PROJECT_VOZD)
            sources = await common.group_sources(db, group_id)
            flt = await bl.load_filter(db, group_id, sources)
            pq = common.participants_query(sources, flt).subquery()
            user_ids = [uid for (uid,) in (await db.execute(select(pq.c.id))).all()]
        job["total"] = len(user_ids)
        for uid in user_ids:
            try:
                await _work({}, uid, group_id, provider, model)
                job["done"] += 1
            except Exception as exc:  # noqa: BLE001
                job["failed"] += 1
                logger.error("vozd_role_bulk_item_failed", user_id=uid, group_id=group_id, error=str(exc)[:300])
        job["state"] = "done"
    except Exception as exc:  # noqa: BLE001
        job["state"] = "failed"
        job["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
        logger.error("vozd_role_bulk_failed", group_id=group_id, error=job["error"], exc_info=exc)
    finally:
        job["finished_at"] = _now().isoformat()


async def recalculate_group_start(group_id: int, *, provider: str | None, model: str | None) -> dict[str, Any]:
    from app.use_case.vozd.groups import _get_group  # noqa: PLC0415

    async with AsyncSessionLocal() as db:
        use_project_scope(db, PROJECT_VOZD)
        await _get_group(db, group_id)
    cur = _BULK_JOBS.get(group_id)
    if cur and cur.get("state") == "running":
        raise HTTPException(status.HTTP_409_CONFLICT, "Массовое определение ролей для этой группы уже идёт")
    job = {"state": "running", "started_at": _now().isoformat(), "finished_at": None, "done": 0, "failed": 0, "total": 0, "error": None}
    _BULK_JOBS[group_id] = job
    task = asyncio.create_task(recalculate_group(group_id, provider=provider, model=model))
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return dict(job)


async def list_roles(db, group_id: int) -> dict[str, Any]:
    """Последние рассчитанные роли всех пользователей группы — то же разбиение на
    5 подгрупп, что и в примере вывода (подгруппы_в_группе / пользователи_в_подгруппе)."""
    from app.use_case.vozd.groups import _get_group  # noqa: PLC0415

    await _get_group(db, group_id)
    rows = list((await db.execute(select(VozdUserRole).where(VozdUserRole.group_id == group_id))).scalars())
    user_ids = [r.user_id for r in rows]
    users = {u.id: u for u in (await db.execute(select(VozdUser).where(VozdUser.id.in_(user_ids)))).scalars()} if user_ids else {}
    by_role: dict[int, list[dict[str, Any]]] = {code: [] for code in ROLES}
    for r in rows:
        u = users.get(r.user_id)
        if u is None or r.role_code not in by_role:
            continue
        by_role[r.role_code].append(
            {
                "uid": common.user_uid(u.platform, u.external_id),
                "platform": u.platform,
                "external_id": u.external_id,
                "first_name": u.first_name,
                "last_name": u.last_name,
                "username": u.username,
                "avatar_url": common.avatar_url(u),
                "confidence": r.confidence,
                "computed_at": common.iso(r.computed_at),
            }
        )
    return {
        "group_id": group_id,
        "subgroups": [
            {"role": code, "name": ROLES[code], "description": ROLE_DESCRIPTION[code], "users": by_role[code]}
            for code in ROLES
        ],
    }
