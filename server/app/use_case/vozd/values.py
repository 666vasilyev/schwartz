"""Профиль пользователя по категориям ценностей/интересов (проект «воздействие»): какие из ~72
тематических категорий (безопасность, война, свобода, …) заметны в текстах пользователя, и какими
именно словами (леммами) это выражено — плюс редактор реестра категорий/лемм.

Метод — словарный (детерминированный подсчёт по реестру лемм), а не LLM-оценка весов, как в
groups_classification.py: для каждого слова в текстах пользователя берётся его лемма, и если лемма
есть в реестре `vozd_value_lemmas` — засчитывается в соответствующую(-ие) категории. LLM привлекается
только чтобы разметить НОВУЮ (ещё не встречавшуюся в реестре) лемму — промт `value_lemma_classify_system`
— и результат сохраняется в реестр (source="llm"), пополняя его на будущее. Реестр один общий на весь
vozd (не привязан к пользователю/группе), лемма может входить в несколько категорий одновременно.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
import time
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.infrastructure.clients import llm_registry
from app.infrastructure.clients.llm import ask_llm_json
from app.infrastructure.db.orm.models_vozd import VozdUser, VozdUserValue, VozdValueCategory, VozdValueLemma
from app.infrastructure.db.orm.session import AsyncSessionLocal
from app.infrastructure.db.project_scope import PROJECT_VOZD, use_project_scope
from app.infrastructure.prompts import render_prompt
from app.use_case.vozd import blacklist as bl
from app.use_case.vozd import profiling
from app.use_case.vozd.analytics.lexicons import STOPWORDS
from app.application.services.content.lemmatizer.ru import lemmatize_ru_batch
from app.utils.logger import get_logger

logger = get_logger(__name__)

PROMPT_NAME = "value_lemma_classify_system"
MIN_TOKEN_LEN = 3
MIN_COUNT_FOR_NEW_LEMMA = 2  # сколько раз незнакомая лемма должна встретиться, чтобы её вообще смотреть
MAX_NEW_LEMMAS_PER_RUN = 16  # ограничение на число обращений к LLM за один пересчёт одного пользователя
LEMMA_CLASSIFY_CONCURRENCY = 4  # сколько лемм классифицировать параллельно (иначе 16 * ~15-45с подряд = минуты)
MAX_CANDIDATE_CONTEXT = 200
_CYRILLIC_RE = re.compile(r"[а-яё]", re.IGNORECASE)  # леммы совсем без кириллицы (англ. сленг,
# названия жанров/брендов и т.п.) почти никогда не попадают ни в одну из текущих (русскоязычных)
# категорий — не тратим на них вызов LLM вообще, экономит и время, и деньги/нагрузку на модель

_JOBS: dict[tuple[int, int], dict[str, Any]] = {}
_TASKS: set[asyncio.Task] = set()


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def job_key(user_id: int, group_id: int | None) -> tuple[int, int]:
    return (user_id, group_id or 0)


def job_state(user_id: int, group_id: int | None) -> dict[str, Any]:
    return dict(_JOBS.get(job_key(user_id, group_id)) or {"state": "idle"})


# ── редактор категорий/лемм ───────────────────────────────────────────────────


async def list_categories(db) -> dict[str, Any]:
    rows = (
        await db.execute(
            select(VozdValueCategory.id, VozdValueCategory.name, func.count(VozdValueLemma.id))
            .outerjoin(VozdValueLemma, VozdValueLemma.category_id == VozdValueCategory.id)
            .group_by(VozdValueCategory.id)
            .order_by(VozdValueCategory.name)
        )
    ).all()
    return {"categories": [{"id": cid, "name": name, "lemma_count": int(cnt)} for cid, name, cnt in rows]}


async def create_category(db, name: str) -> dict[str, Any]:
    name = " ".join(name.split())
    if not name:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Название категории не может быть пустым")
    exists = (await db.execute(select(VozdValueCategory.id).where(func.lower(VozdValueCategory.name) == name.lower()))).scalar_one_or_none()
    if exists is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Категория с таким названием уже существует")
    row = VozdValueCategory(name=name)
    db.add(row)
    await db.flush()
    await db.commit()
    return {"id": row.id, "name": row.name, "lemma_count": 0}


async def _get_category(db, category_id: int) -> VozdValueCategory:
    row = await db.get(VozdValueCategory, category_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Категория не найдена")
    return row


def _lemma_item(row: VozdValueLemma) -> dict[str, Any]:
    return {"id": row.id, "lemma": row.lemma, "source": row.source, "created_at": profiling.common.iso(row.created_at)}


async def list_lemmas(
    db, category_id: int, *, q: str | None = None, skip: int = 0, limit: int = 100
) -> dict[str, Any]:
    cat = await _get_category(db, category_id)
    cond = [VozdValueLemma.category_id == category_id]
    term = (q or "").strip().lower().replace("ё", "е")
    if term:
        esc = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        cond.append(VozdValueLemma.lemma.ilike(f"%{esc}%", escape="\\"))
    total = (await db.execute(select(func.count()).select_from(VozdValueLemma).where(*cond))).scalar_one()
    rows = list(
        (
            await db.execute(
                select(VozdValueLemma).where(*cond).order_by(VozdValueLemma.lemma).offset(skip).limit(limit)
            )
        ).scalars()
    )
    return {
        "category": {"id": cat.id, "name": cat.name},
        "lemmas": [_lemma_item(r) for r in rows],
        "total": int(total),
        "skip": skip,
        "limit": limit,
    }


async def add_lemmas(db, category_id: int, lemmas: list[str], *, source: str = "operator") -> dict[str, Any]:
    await _get_category(db, category_id)
    for raw in lemmas:
        lemma = " ".join(raw.lower().replace("ё", "е").split())
        if not lemma:
            continue
        stmt = pg_insert(VozdValueLemma).values(category_id=category_id, lemma=lemma, source=source)
        stmt = stmt.on_conflict_do_update(constraint="uq_vozd_value_lemmas", set_={"source": VozdValueLemma.source})
        await db.execute(stmt)
    await db.commit()
    return await list_lemmas(db, category_id)


async def remove_lemma(db, category_id: int, lemma_id: int) -> dict[str, Any]:
    await _get_category(db, category_id)
    row = (await db.execute(select(VozdValueLemma).where(VozdValueLemma.id == lemma_id, VozdValueLemma.category_id == category_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Лемма не найдена в этой категории")
    await db.delete(row)
    await db.commit()
    return await list_lemmas(db, category_id)


async def delete_category(db, category_id: int) -> dict[str, Any]:
    """Удалить категорию целиком вместе со всеми её леммами (ON DELETE CASCADE на уровне БД,
    см. VozdValueLemma.category_id). Профили пользователей, уже посчитанные по этой категории
    (VozdUserValue.scores), не пересчитываются задним числом — просто перестанут её упоминать
    при следующем пересчёте."""
    row = await _get_category(db, category_id)
    await db.delete(row)
    await db.commit()
    return {"id": category_id, "deleted": True}


async def _registry(db) -> tuple[dict[int, str], dict[str, set[int]]]:
    """Весь реестр разом: {category_id: name}, {lemma: {category_id, ...}}."""
    cats = {cid: name for cid, name in (await db.execute(select(VozdValueCategory.id, VozdValueCategory.name))).all()}
    lemma_cats: dict[str, set[int]] = {}
    for lemma, cid in (await db.execute(select(VozdValueLemma.lemma, VozdValueLemma.category_id))).all():
        lemma_cats.setdefault(lemma, set()).add(cid)
    return cats, lemma_cats


async def _name_to_id(db) -> dict[str, int]:
    return {name: cid for cid, name in (await db.execute(select(VozdValueCategory.id, VozdValueCategory.name))).all()}


# ── классификация новых лемм через LLM ────────────────────────────────────────


def normalize_llm_categories(raw: Any, known_names: set[str]) -> list[str]:
    if not isinstance(raw, dict):
        raise ValueError("ответ модели — не JSON-объект")
    items = raw.get("categories")
    if not isinstance(items, list):
        raise ValueError("поле categories должно быть списком")
    out = []
    for it in items:
        if isinstance(it, str) and it.strip() in known_names and it.strip() not in out:
            out.append(it.strip())
    return out[:3]


async def _classify_one_lemma(
    system: str,
    lemma: str,
    context: str,
    known: set[str],
    provider: str | None,
    model: str | None,
    sem: asyncio.Semaphore,
) -> tuple[str, list[str] | None]:
    """Один вызов LLM под семафором (ограничение конкурентности) — None вторым элементом
    значит «не удалось классифицировать», отличимо от [] «ни одна категория не подошла»."""
    async with sem:
        message = f"Лемма: {lemma}\nКонтекст: {context or '—'}"
        try:
            raw = await ask_llm_json(message, system=system, temperature=0.1, max_tokens=500, provider=provider, model=model)
            return lemma, normalize_llm_categories(raw, known)
        except Exception as exc:  # noqa: BLE001
            logger.error("vozd_value_lemma_classify_failed", lemma=lemma, error=str(exc)[:300])
            return lemma, None


async def classify_unknown_lemmas(
    db,
    candidates: list[tuple[str, str]],  # (lemma, контекст-фрагмент)
    *,
    provider: str | None = None,
    model: str | None = None,
) -> dict[str, list[str]]:
    """Для каждой леммы спрашивает LLM, к каким категориям она относится, и сохраняет
    результат в реестр (source="llm"). Возвращает {lemma: [категории]} (может быть пустой список —
    лемма просмотрена, но ни к одной категории не отнесена; повторно классифицировать не нужно,
    т.к. это уже проверено, но в реестр такая лемма не пишется — проверяем заново в следующий раз,
    если имя категорий расширится).

    Вызовы к LLM идут параллельно (до LEMMA_CLASSIFY_CONCURRENCY одновременно) — при
    MAX_NEW_LEMMAS_PER_RUN лемм строго последовательно (как раньше) это легко уходило за
    10+ минут суммарного ожидания (включая ретраи на каждой неудачной лемме). Запись в БД —
    после того как все ответы собраны, строго последовательно: один AsyncSession не рассчитан
    на конкурентные обращения из разных корутин одновременно."""
    cats_by_id, _ = await _registry(db)
    names = list(cats_by_id.values())
    categories_str = ", ".join(names)
    known = set(names)
    name_to_id = {name: cid for cid, name in cats_by_id.items()}
    # статические инструкции + список категорий рендерим ОДИН раз на весь пакет и шлём как system —
    # так же, как в profiling/groups_classification/roles; раньше весь текст (включая список 72
    # категорий) целиком уходил в prompt одним пользовательским сообщением на КАЖДУЮ лемму — лишний
    # и непривычный для модели формат, который на практике (см. логи) стабильно давал пустой ответ
    # (finish_reason=length) даже при большом max_tokens.
    system = render_prompt(PROMPT_NAME, categories_str=categories_str)
    sem = asyncio.Semaphore(LEMMA_CLASSIFY_CONCURRENCY)
    results = await asyncio.gather(
        *(_classify_one_lemma(system, lemma, context, known, provider, model, sem) for lemma, context in candidates)
    )
    out: dict[str, list[str]] = {}
    for lemma, picked in results:
        if picked is None:
            continue
        out[lemma] = picked
        for name in picked:
            stmt = pg_insert(VozdValueLemma).values(category_id=name_to_id[name], lemma=lemma, source="llm")
            stmt = stmt.on_conflict_do_update(constraint="uq_vozd_value_lemmas", set_={"source": VozdValueLemma.source})
            await db.execute(stmt)
    if out:
        await db.commit()
    return out


# ── подсчёт профиля пользователя по категориям ───────────────────────────────


def _corpus_texts(ds) -> list[str]:
    texts = list(ds.profile_lines)
    texts.extend(p["text"] for p in ds.posts if p.get("text"))
    texts.extend(c["text"] for c in ds.comments if c.get("text"))
    return texts


def _signature(token_total: int, unique_tokens: int, ds_signature: str) -> str:
    return hashlib.sha1(repr((token_total, unique_tokens, ds_signature)).encode()).hexdigest()[:16]


async def _work(user_id: int, group_id: int | None, provider: str | None, model: str | None) -> None:
    t0 = time.monotonic()
    async with AsyncSessionLocal() as db:
        use_project_scope(db, PROJECT_VOZD)
        user = await db.get(VozdUser, user_id)
        if user is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Пользователь не найден")
        ds = await profiling.load_dataset(db, user, group_id)
        texts = _corpus_texts(ds)

        # токенизация + батч-лемматизация уникальных слов (так дешевле, чем лемматизировать каждое вхождение)
        raw_tokens: list[str] = []
        for t in texts:
            raw_tokens.extend(bl.tokenize(t))
        raw_tokens = [w for w in raw_tokens if len(w) >= MIN_TOKEN_LEN and w not in STOPWORDS]
        uniq = sorted(set(raw_tokens))
        lemma_by_token = dict(zip(uniq, await asyncio.to_thread(lemmatize_ru_batch, uniq))) if uniq else {}
        lemma_counts: Counter[str] = Counter(lemma_by_token.get(w, w) for w in raw_tokens)
        total_tokens = sum(lemma_counts.values())

        cats_by_id, lemma_cats = await _registry(db)
        hits: Counter[int] = Counter()
        matched_lemmas: dict[int, dict[str, int]] = {cid: {} for cid in cats_by_id}
        unknown: list[tuple[str, int]] = []
        for lemma, cnt in lemma_counts.items():
            cids = lemma_cats.get(lemma)
            if cids:
                for cid in cids:
                    hits[cid] += cnt
                    matched_lemmas[cid][lemma] = cnt
            elif cnt >= MIN_COUNT_FOR_NEW_LEMMA and _CYRILLIC_RE.search(lemma):
                unknown.append((lemma, cnt))

        # новые леммы — самые частые сначала, не больше MAX_NEW_LEMMAS_PER_RUN штук за прогон
        unknown.sort(key=lambda p: p[1], reverse=True)
        unknown = unknown[:MAX_NEW_LEMMAS_PER_RUN]
        if unknown:
            # контекст — первый подходящий фрагмент текста, где лемма встречается (по исходному слову)
            token_to_lemma_rev: dict[str, list[str]] = {}
            for tok, lm in lemma_by_token.items():
                token_to_lemma_rev.setdefault(lm, []).append(tok)
            candidates = []
            for lemma, _cnt in unknown:
                ctx = ""
                toks = token_to_lemma_rev.get(lemma, [lemma])
                for t in texts:
                    low = t.lower()
                    if any(tok in low for tok in toks):
                        ctx = t[:MAX_CANDIDATE_CONTEXT]
                        break
                candidates.append((lemma, ctx))
            classified = await classify_unknown_lemmas(db, candidates, provider=provider, model=model)
            name_to_id = {name: cid for cid, name in cats_by_id.items()}
            for lemma, names in classified.items():
                cnt = lemma_counts[lemma]
                for name in names:
                    cid = name_to_id.get(name)
                    if cid is None:
                        continue
                    hits[cid] += cnt
                    matched_lemmas.setdefault(cid, {})[lemma] = cnt

        scores = {cats_by_id[cid]: round(cnt / total_tokens, 4) for cid, cnt in hits.items() if total_tokens}
        tags = [name for name, _s in sorted(scores.items(), key=lambda kv: kv[1], reverse=True)]
        data = {
            "total_tokens": total_tokens,
            "unique_lemmas": len(lemma_counts),
            "new_lemmas_classified": len(unknown),
            "lemmas_by_category": {cats_by_id[cid]: m for cid, m in matched_lemmas.items() if m},
        }
        row = {
            "user_id": user_id,
            "group_key": group_id or 0,
            "scores": scores,
            "data": {**data, "tags": tags, "seconds": round(time.monotonic() - t0, 1)},
            "signature": _signature(total_tokens, len(lemma_counts), ds.signature),
            "computed_at": _now(),
        }
    async with AsyncSessionLocal() as wdb:
        stmt = pg_insert(VozdUserValue).values(**row)
        await wdb.execute(
            stmt.on_conflict_do_update(
                constraint="uq_vozd_user_values",
                set_={k: row[k] for k in ("scores", "data", "signature", "computed_at")},
            )
        )
        await wdb.commit()


async def _run_job(job: dict[str, Any], user_id: int, group_id: int | None, provider: str | None, model: str | None) -> None:
    try:
        await _work(user_id, group_id, provider, model)
        job["state"] = "done"
    except Exception as exc:  # noqa: BLE001
        job["state"] = "failed"
        job["error"] = f"{type(exc).__name__}: {str(getattr(exc, 'detail', exc))[:300]}"
        job["status_code"] = getattr(exc, "status_code", 500)
        logger.error("vozd_values_failed", user_id=user_id, group_id=group_id, error=job["error"], exc_info=exc)
    finally:
        job["finished_at"] = _now().isoformat()


async def recalculate(
    user_id: int, group_id: int | None, *, wait: bool, provider: str | None = None, model: str | None = None
) -> dict[str, Any]:
    key = job_key(user_id, group_id)
    cur = _JOBS.get(key)
    if cur and cur.get("state") == "running":
        raise HTTPException(status.HTTP_409_CONFLICT, "Расчёт профиля по категориям для этого пользователя уже идёт")
    job: dict[str, Any] = {"state": "running", "started_at": _now().isoformat(), "finished_at": None, "error": None}
    _JOBS[key] = job
    if wait:
        await _run_job(job, user_id, group_id, provider, model)
        if job["state"] == "failed":
            raise HTTPException(job.get("status_code", 500), f"Расчёт не удался: {job['error']}")
    else:
        task = asyncio.create_task(_run_job(job, user_id, group_id, provider, model))
        _TASKS.add(task)
        task.add_done_callback(_TASKS.discard)
    return dict(job)


async def read_cached(db, user: VozdUser, group_id: int | None) -> dict[str, Any]:
    gk = group_id or 0
    row = (
        await db.execute(select(VozdUserValue).where(VozdUserValue.user_id == user.id, VozdUserValue.group_key == gk))
    ).scalar_one_or_none()
    out: dict[str, Any] = {
        "user": {"uid": profiling.common.user_uid(user.platform, user.external_id), "platform": user.platform, "external_id": user.external_id},
        "group_id": group_id,
        "recalculation": job_state(user.id, group_id),
    }
    if row is None:
        out.update(status="not_computed", scores=None, tags=[], computed_at=None)
        return out
    out.update(
        status="computed",
        scores=row.scores or {},
        tags=(row.data or {}).get("tags", []),
        data={k: v for k, v in (row.data or {}).items() if k != "tags"},
        computed_at=profiling.common.iso(row.computed_at),
        signature=row.signature,
    )
    return out
