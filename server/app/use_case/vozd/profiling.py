"""Профилирование пользователя через LLM (проект «воздействие»).

Все данные пользователя (посты стены, комментарии с контекстом, поля профиля, подписки, сводка по друзьям из базы)
собираются в один запрос к LLM; промт лежит в server/prompts/user_profiling_system.txt. Ответ модели
проверяется и приводится к фиксированной схеме, результат кэшируется в `vozd_user_profiles`.
"""
from __future__ import annotations

import asyncio
import hashlib
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import aliased

from app.infrastructure.clients import llm_registry
from app.infrastructure.clients.llm import ask_llm_json
from app.infrastructure.db.orm.models import Post, PostComment, Source
from app.infrastructure.db.orm.models_vozd import (
    VozdUser,
    VozdUserFriend,
    VozdUserGroup,
    VozdUserPost,
    VozdUserProfile,
)
from app.infrastructure.db.orm.session import AsyncSessionLocal
from app.infrastructure.db.project_scope import PROJECT_VOZD, use_project_scope
from app.infrastructure.prompts import load_prompt
from app.use_case.vozd import blacklist as bl
from app.use_case.vozd import common
from app.use_case.vozd.analytics.lexicons import STOPWORDS
from app.utils.logger import get_logger

logger = get_logger(__name__)

PROMPT_NAME = "user_profiling_system"
DEFAULT_MAX_CHARS = 60_000  # бюджет текстов в одном запросе
MAX_TOKENS = 6000
LOW_DATA_TEXTS = 5  # меньше стольких текстов — уверенность не выше LOW_DATA_CAP
LOW_DATA_CAP = 0.3

TEXT_LIMIT = 60
POST_CTX_LIMIT = 30
PARENT_LIMIT = 200
MAX_COMMENT_ROWS = 30
MAX_WALL_POSTS = 10  # жёсткий потолок на число постов со стены (раньше запрос был не ограничен)
MAX_FRIEND_POSTS = 40

# ── классификаторы ТЗ ───────────────────────────────────────────────────────

TEMPERAMENT = {"601": "Меланхолик", "602": "Сангвиник", "603": "Холерик", "604": "Флегматик"}
PSYCHOTYPE = {
    "701": "Тревожный",
    "702": "Педантично-эпилептоидный",
    "703": "Эмотивный",
    "704": "Истероидный",
    "705": "Гипертимный",
    "706": "Авторитарно-эпилептоидный",
    "707": "Паранояльный",
    "708": "Шизоидный",
}
NEEDS = {
    "801": "Физиологическая",
    "802": "Безопасность",
    "803": "Материальная",
    "804": "Принадлежность",
    "805": "Признание",
    "806": "Вовлечённость",
    "807": "Доминирование",
    "808": "Познание",
    "809": "Достижение успеха",
    "810": "Самодостаточность",
}
SUBJECTS = {
    "901": "Телесный",
    "902": "Материальный",
    "903": "Отношения",
    "904": "Социальный статус",
    "905": "Отдельные действия",
    "906": "Контроль",
    "907": "Идея",
    "908": "Личностный смысл",
}
ASPECTS = {
    "1001": "Перцептивные",
    "1002": "Когнитивные",
    "1003": "Эмоциональные",
    "1004": "Мотивационные",
    "1005": "Волевые",
    "1006": "Поведенческие",
    "1007": "Материальные",
    "1008": "Профессиональные",
    "1009": "Социальные",
    "1010": "Информационные",
}
SPHERES = {"personal": "Личная", "social": "Социальная", "professional": "Профессиональная", "thematic": "Тематическая"}
_LEVELS = ("none", "limited", "sufficient")
_QUALITY = ("none", "low", "medium", "high")

_JOBS: dict[tuple[int, int], dict[str, Any]] = {}
_TASKS: set[asyncio.Task] = set()


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def prompt_hash() -> str:
    return hashlib.sha1(load_prompt(PROMPT_NAME).encode("utf-8")).hexdigest()[:12]


# ── загрузка данных пользователя ────────────────────────────────────────────


@dataclass
class Dataset:
    user: dict[str, Any]
    group_key: int
    profile_lines: list[str] = field(default_factory=list)
    groups: list[str] = field(default_factory=list)
    posts: list[dict[str, Any]] = field(default_factory=list)
    comments: list[dict[str, Any]] = field(default_factory=list)
    comments_total: int = 0
    friend_ids: list[int] = field(default_factory=list)
    env: dict[str, Any] = field(default_factory=dict)
    signature: str = ""


def _clip(text: str | None, n: int) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


def _eng(reactions: Any) -> int:
    """Вовлечённость поста: сумма числовых счётчиков реакций (форма JSON может отличаться)."""
    if not isinstance(reactions, dict):
        return 0
    total = 0
    for k, v in reactions.items():
        if k in ("views",):
            continue
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)):
            total += int(v)
        elif isinstance(v, dict) and isinstance(v.get("count"), (int, float)):
            total += int(v["count"])
    return total


def _s(v: Any) -> str:
    return v.strip() if isinstance(v, str) else ""


def _title(v: Any) -> str:
    if isinstance(v, dict):
        return _s(v.get("title") or v.get("name"))
    return _s(v)


def _profile_lines(u: VozdUser) -> list[str]:
    """Только текстовые поля открытого профиля. Имя, пол, дату рождения и фото в запрос не передаём."""
    p = u.profile if isinstance(u.profile, dict) else {}
    lines: list[str] = []

    def add(label: str, value: str) -> None:
        if value:
            lines.append(f"{label}: {_clip(value, 400)}")

    add("О себе", _s(u.about) or _s(p.get("about")))
    add("Статус", _s(p.get("status")))
    add("Интересы", _s(p.get("interests")))
    add("Занятия", _s(p.get("activities")))
    add("Город", _title(p.get("city")))
    add("Страна", _title(p.get("country")))
    add("Родной город", _s(p.get("home_town")))
    occ = p.get("occupation")
    if isinstance(occ, dict):
        add("Занятость", ", ".join(x for x in (_s(occ.get("type")), _s(occ.get("name"))) if x))
    career = p.get("career")
    if isinstance(career, list):
        parts = [
            ", ".join(x for x in (_s(c.get("company")), _s(c.get("position"))) if x)
            for c in career[:5]
            if isinstance(c, dict)
        ]
        add("Карьера", "; ".join(x for x in parts if x))
    unis = p.get("universities")
    if isinstance(unis, list):
        add("Вузы", "; ".join(x for x in (_s(c.get("name")) for c in unis[:4] if isinstance(c, dict)) if x))
    schools = p.get("schools")
    if isinstance(schools, list):
        add("Школы", "; ".join(x for x in (_s(c.get("name")) for c in schools[:3] if isinstance(c, dict)) if x))
    return lines


async def get_user(db, platform: str, external_id: int) -> VozdUser:
    user = (
        await db.execute(select(VozdUser).where(VozdUser.platform == platform, VozdUser.external_id == external_id))
    ).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Пользователь не найден")
    return user


async def check_scope(db, user: VozdUser, group_id: int | None) -> None:
    """404, если группы нет или пользователь в её чёрном списке."""
    if group_id is None:
        return
    from app.use_case.vozd.groups import _get_group  # noqa: PLC0415

    await _get_group(db, group_id)
    sources = await common.group_sources(db, group_id)
    flt = await bl.load_filter(db, group_id, sources)
    if flt.is_blocked(user.platform, user.external_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Пользователь в чёрном списке этой группы")


async def load_dataset(db, user: VozdUser, group_id: int | None) -> Dataset:
    ds = Dataset(
        user={"uid": common.user_uid(user.platform, user.external_id), "platform": user.platform, "external_id": user.external_id},
        group_key=group_id or 0,
    )
    ds.profile_lines = _profile_lines(user)

    sources = flt = None
    if group_id is not None:
        sources = await common.group_sources(db, group_id)
        flt = await bl.load_filter(db, group_id, sources)

    # подписки
    ds.groups = [
        g.name.strip()
        for g in (await db.execute(select(VozdUserGroup).where(VozdUserGroup.user_id == user.id))).scalars()
        if g.name and g.name.strip()
    ]

    # посты со стены (включая репосты)
    wall = list(
        (
            await db.execute(
                select(VozdUserPost)
                .where(VozdUserPost.user_id == user.id)
                .order_by(VozdUserPost.published_at.desc().nulls_last())
                .limit(MAX_WALL_POSTS)
            )
        ).scalars()
    )
    texts = []
    for p in wall:
        orig = (common.repost_text_only(p.repost_of) or {}).get("original_text") if p.is_repost else None
        body = _s(p.text)
        if p.is_repost and _s(orig):
            body = f"{body}\n[репост] {_s(orig)}".strip()
        texts.append(body)
    hide = await flt.hide_texts(texts) if flt is not None else [False] * len(texts)
    for p, body, h in zip(wall, texts, hide):
        if h or not body:
            continue
        ds.posts.append(
            {"ts": p.published_at, "eng": _eng(p.reactions), "repost": bool(p.is_repost), "text": _clip(body, TEXT_LIMIT)}
        )

    # комментарии в собранных группах: с текстом публикации и родительского комментария
    stype = "vk" if user.platform == "vk" else "telegram"
    parent = aliased(PostComment)
    conds = [Source.source_type == stype, PostComment.from_id == user.external_id]
    if sources is not None:
        conds.append(Source.id.in_([s.id for s in sources]))
        visible = bl.comment_visible(flt, sources)
        if visible is not None:
            conds.append(visible)
    ds.comments_total = int(
        (
            await db.execute(
                select(func.count())
                .select_from(PostComment)
                .join(Post, Post.id == PostComment.post_id)
                .join(Source, Source.id == Post.source_id)
                .where(*conds)
            )
        ).scalar_one()
    )
    rows = (
        await db.execute(
            select(PostComment.text, PostComment.published_at, Post.text, Source.name, parent.text)
            .join(Post, Post.id == PostComment.post_id)
            .join(Source, Source.id == Post.source_id)
            .outerjoin(parent, parent.id == PostComment.parent_id)
            .where(*conds)
            .order_by(PostComment.published_at.desc().nulls_last(), PostComment.id.desc())
            .limit(MAX_COMMENT_ROWS)
        )
    ).all()
    for text, ts, post_text, src_name, parent_text in rows:
        if not _s(text):
            continue
        ds.comments.append(
            {
                "ts": ts,
                "eng": 0,
                "group": _s(src_name),
                "post": _clip(post_text, POST_CTX_LIMIT),
                "parent": _clip(parent_text, PARENT_LIMIT),
                "text": _clip(text, TEXT_LIMIT),
            }
        )

    ds.friend_ids = [
        f for (f,) in (await db.execute(select(VozdUserFriend.friend_external_id).where(VozdUserFriend.user_id == user.id))).all()
    ]
    ds.env = await _environment(db, user, ds)

    newest = lambda items: max((i["ts"] for i in items if i["ts"]), default=None)  # noqa: E731
    sig_src = (
        ds.group_key,
        len(ds.posts),
        ds.comments_total,
        str(newest(ds.posts)),
        str(newest(ds.comments)),
        len(ds.groups),
        len(ds.friend_ids),
        ds.env.get("friends_in_base", 0),
        str(user.profile_collected_at),
    )
    ds.signature = hashlib.sha1(repr(sig_src).encode()).hexdigest()[:16]
    return ds


async def _environment(db, user: VozdUser, ds: Dataset) -> dict[str, Any]:
    """Сводка по ближайшему окружению (друзья из базы): считаем в коде, в запрос идёт только итог."""
    env: dict[str, Any] = {"friends_total": len(ds.friend_ids), "friends_in_base": 0}
    if not ds.friend_ids:
        return env
    friends: list[VozdUser] = []
    for i in range(0, len(ds.friend_ids), 1000):
        chunk = ds.friend_ids[i : i + 1000]
        friends += list(
            (
                await db.execute(
                    select(VozdUser).where(VozdUser.platform == user.platform, VozdUser.external_id.in_(chunk))
                )
            ).scalars()
        )
    env["friends_in_base"] = len(friends)
    if not friends:
        return env
    fids = [f.id for f in friends]
    mine = {g.strip().lower() for g in ds.groups}
    comm: Counter[str] = Counter()
    for name in (
        await db.execute(select(VozdUserGroup.name).where(VozdUserGroup.user_id.in_(fids), VozdUserGroup.name.is_not(None)))
    ).scalars():
        if name and name.strip():
            comm[name.strip()] += 1
    env["top_communities"] = [{"name": n, "friends": c} for n, c in comm.most_common(10)]
    env["shared_with_user"] = [n for n, _c in comm.most_common(50) if n.lower() in mine][:10]

    words: Counter[str] = Counter()
    texts = 0
    for (t,) in (
        await db.execute(
            select(VozdUserPost.text)
            .where(VozdUserPost.user_id.in_(fids), VozdUserPost.text.is_not(None))
            .order_by(VozdUserPost.published_at.desc().nulls_last())
            .limit(MAX_FRIEND_POSTS)
        )
    ).all():
        toks = [w for w in bl.tokenize(t) if len(w) >= 4 and w not in STOPWORDS and not w.isdigit()]
        if toks:
            texts += 1
            words.update(set(toks))
    env["texts_analyzed"] = texts
    env["frequent_words"] = [w for w, _c in words.most_common(15)]
    return env


def env_level(env: dict[str, Any]) -> str:
    """Достаточность данных об окружении по факту (модель выше этого уровня подняться не может)."""
    n = env.get("friends_in_base", 0)
    if n == 0:
        return "none"
    if n < 5 or env.get("texts_analyzed", 0) < 10:
        return "limited"
    return "sufficient"


# ── сборка запроса к LLM ────────────────────────────────────────────────────


def _fmt_date(ts: datetime | None) -> str:
    return ts.strftime("%Y-%m-%d") if ts else "без даты"


def _render_post(i: int, p: dict[str, Any]) -> str:
    kind = "репост" if p["repost"] else "пост"
    return f"П{i} | {_fmt_date(p['ts'])} | {kind} | вовлечённость {p['eng']}\n{p['text']}"


def _render_comment(i: int, c: dict[str, Any]) -> str:
    lines = [f"К{i} | {_fmt_date(c['ts'])} | группа «{c['group']}»"]
    if c["post"]:
        lines.append(f"  публикация: «{c['post']}»")
    if c["parent"]:
        lines.append(f"  в ответ на: «{c['parent']}»")
    lines.append(f"  комментарий: {c['text']}")
    return "\n".join(lines)


def _pick(items: list[dict[str, Any]], render, budget: int) -> list[dict[str, Any]]:
    """Отбор под бюджет символов: ~60% — самые свежие, остаток — самые вовлечённые/длинные. Порядок — по дате."""
    for it in items:
        it["chars"] = len(render(0, it)) + 2
    chosen: set[int] = set()
    used = 0
    by_date = sorted(items, key=lambda i: i["ts"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    for it in by_date:
        if used + it["chars"] > budget * 0.6:
            break
        chosen.add(id(it))
        used += it["chars"]
    rest = sorted((i for i in items if id(i) not in chosen), key=lambda i: (-i["eng"], -i["chars"]))
    for it in rest:
        if used + it["chars"] <= budget:
            chosen.add(id(it))
            used += it["chars"]
    picked = [i for i in items if id(i) in chosen]
    picked.sort(key=lambda i: i["ts"] or datetime.min.replace(tzinfo=timezone.utc))
    return picked


def render_message(ds: Dataset, max_chars: int) -> tuple[str, dict[str, Any]]:
    """Сообщение для LLM + объём использованных данных."""
    head: list[str] = []
    if ds.profile_lines:
        head.append("[ПРОФИЛЬ]\n" + "\n".join(ds.profile_lines))
    if ds.groups:
        shown = ds.groups[:60]
        more = f" (и ещё {len(ds.groups) - len(shown)})" if len(ds.groups) > len(shown) else ""
        head.append("[ПОДПИСКИ]\n" + "; ".join(shown) + more)
    env = ds.env
    if env.get("friends_total"):
        lines = [f"друзей всего: {env['friends_total']}, из них есть в базе (известны их тексты): {env['friends_in_base']}"]
        if env.get("top_communities"):
            lines.append("частые сообщества друзей: " + "; ".join(f"{c['name']} ({c['friends']})" for c in env["top_communities"]))
        if env.get("shared_with_user"):
            lines.append("сообщества, общие у пользователя с друзьями: " + "; ".join(env["shared_with_user"]))
        if env.get("frequent_words"):
            lines.append("частые слова в публикациях друзей: " + ", ".join(env["frequent_words"]))
        head.append("[ОКРУЖЕНИЕ]\n" + "\n".join(lines))
    head_text = "\n\n".join(head)

    budget = max(max_chars - len(head_text) - 800, 2000)
    has_p, has_c = bool(ds.posts), bool(ds.comments)
    p_budget = budget if not has_c else (budget // 2 if has_p else 0)
    posts = _pick(ds.posts, _render_post, p_budget) if has_p else []
    used_p = sum(p["chars"] for p in posts)
    comments = _pick(ds.comments, _render_comment, budget - used_p) if has_c else []

    post_block = "\n\n".join(_render_post(i, p) for i, p in enumerate(posts, 1))
    comment_block = "\n\n".join(_render_comment(i, c) for i, c in enumerate(comments, 1))
    volume = {
        "posts_total": len(ds.posts),
        "posts_used": len(posts),
        "comments_total": ds.comments_total,
        "comments_used": len(comments),
        "profile_fields": len(ds.profile_lines),
        "subscriptions": len(ds.groups),
        "friends_total": env.get("friends_total", 0),
        "friends_in_base": env.get("friends_in_base", 0),
        "environment_level": env_level(env),
        "scope": "group" if ds.group_key else "all",
        "chars": 0,
        "max_chars": max_chars,
    }
    summary = (
        "[ОБЪЁМ ДАННЫХ]\n"
        f"публикаций доступно: {len(ds.posts)}, показано: {len(posts)}\n"
        f"комментариев доступно: {ds.comments_total}, показано: {len(comments)}\n"
        f"полей профиля: {len(ds.profile_lines)}, подписок: {len(ds.groups)}, "
        f"друзей: {env.get('friends_total', 0)} (в базе: {env.get('friends_in_base', 0)})"
    )
    parts = [summary]
    if head_text:
        parts.append(head_text)
    parts.append("[ПУБЛИКАЦИИ]\n" + (post_block or "нет данных"))
    parts.append("[КОММЕНТАРИИ]\n" + (comment_block or "нет данных"))
    message = "\n\n".join(parts) + "\n\nСформируй профиль пользователя и верни JSON по схеме из инструкции."
    volume["chars"] = len(message)
    return message, volume


# ── проверка и нормализация ответа модели ───────────────────────────────────


def _num(v: Any, cap: float = 1.0) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    if f != f:  # NaN
        return 0.0
    return round(min(max(f, 0.0), 1.0, cap), 3)


def _text(v: Any, n: int) -> str:
    return " ".join(v.split())[:n] if isinstance(v, str) else ""


def _scored(v: Any, cap: float) -> dict[str, float]:
    if isinstance(v, dict):
        return {"score": _num(v.get("score")), "confidence": _num(v.get("confidence"), cap)}
    return {"score": _num(v), "confidence": 0.0}


def _scores_block(raw: Any, names: dict[str, str], cap: float) -> dict[str, Any]:
    blk = raw if isinstance(raw, dict) else {}
    sc = blk.get("scores") if isinstance(blk.get("scores"), dict) else {}
    scores = {code: {"name": name, **_scored(sc.get(code), cap)} for code, name in names.items()}
    primary = blk.get("primary")
    primary = str(primary).strip() if primary is not None else None
    if primary not in names or scores[primary]["score"] <= 0:
        primary = None
    return {"scores": scores, "primary": primary, "primary_name": names.get(primary) if primary else None}


def _code_list(raw: Any, names: dict[str, str], limit: int, cap: float, min_score: float = 0.4) -> list[dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for it in raw if isinstance(raw, list) else []:
        if not isinstance(it, dict):
            continue
        code = str(it.get("code", "")).strip()
        if code not in names or code in out:
            continue
        sc = _scored(it, cap)
        if sc["score"] >= min_score:
            out[code] = {"code": code, "name": names[code], **sc}
    return sorted(out.values(), key=lambda x: (-x["score"], x["code"]))[:limit]


def _labels(raw: Any, cap: float, limit: int = 10) -> list[dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for it in raw if isinstance(raw, list) else []:
        if not isinstance(it, dict):
            continue
        label = _text(it.get("label"), 80)
        key = label.lower()
        if not label or key in out:
            continue
        out[key] = {"label": label, "weight": _num(it.get("weight")), "confidence": _num(it.get("confidence"), cap)}
    return sorted(out.values(), key=lambda x: -x["weight"])[:limit]


def _str_list(raw: Any, limit: int, n: int) -> list[str]:
    out: list[str] = []
    for v in raw if isinstance(raw, list) else []:
        t = _text(v, n)
        if t and t not in out:
            out.append(t)
    return out[:limit]


def normalize_profile(raw: Any, volume: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    """Приводит ответ модели к фиксированной схеме: неизвестные коды отбрасываются, числа ограничиваются [0,1],
    при малом числе текстов уверенность ограничивается сверху, вывод по окружению не выше фактической достаточности."""
    if not isinstance(raw, dict):
        raise ValueError("ответ модели — не JSON-объект")
    texts_used = volume["posts_used"] + volume["comments_used"]
    cap = LOW_DATA_CAP if texts_used < LOW_DATA_TEXTS else 1.0

    temperament = _scores_block(raw.get("temperament"), TEMPERAMENT, cap)
    psychotype = _scores_block(raw.get("psychotype"), PSYCHOTYPE, cap)
    needs = _code_list(raw.get("needs"), NEEDS, 5, cap)
    subjects = _code_list(raw.get("need_subjects"), SUBJECTS, 4, cap)
    aspects = _code_list(raw.get("aspects"), ASPECTS, 6, cap)

    need_codes = {n["code"] for n in needs}
    subj_codes = {s["code"] for s in subjects}
    links: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for it in raw.get("need_subject_links") if isinstance(raw.get("need_subject_links"), list) else []:
        if not isinstance(it, dict):
            continue
        need, subj = str(it.get("need", "")).strip(), str(it.get("subject", "")).strip()
        if need in need_codes and subj in subj_codes and (need, subj) not in seen:
            seen.add((need, subj))
            links.append(
                {
                    "need": need,
                    "need_name": NEEDS[need],
                    "subject": subj,
                    "subject_name": SUBJECTS[subj],
                    "confidence": _num(it.get("confidence"), cap),
                }
            )

    sp_raw = raw.get("communication_spheres") if isinstance(raw.get("communication_spheres"), dict) else {}
    spheres = {}
    for k, name in SPHERES.items():
        item = sp_raw.get(k) if isinstance(sp_raw.get(k), dict) else {}
        spheres[k] = {"name": name, "share": _num(item.get("share")), "confidence": _num(item.get("confidence"), cap)}
    total = sum(s["share"] for s in spheres.values())
    if total > 0:
        for s in spheres.values():
            s["share"] = round(s["share"] / total, 3)

    sc_raw = raw.get("social_context") if isinstance(raw.get("social_context"), dict) else {}
    level = sc_raw.get("level") if sc_raw.get("level") in _LEVELS else "none"
    fact = volume["environment_level"]
    level = _LEVELS[min(_LEVELS.index(level), _LEVELS.index(fact))]
    social = {
        "level": level,
        "common_interests": _str_list(sc_raw.get("common_interests"), 10, 80) if level != "none" else [],
        "recurring_topics": _str_list(sc_raw.get("recurring_topics"), 10, 80) if level != "none" else [],
        "environment_summary": _text(sc_raw.get("environment_summary"), 400) if level != "none" else "",
        "inferred_from_environment": [],
    }
    if level != "none":
        for it in sc_raw.get("inferred_from_environment") if isinstance(sc_raw.get("inferred_from_environment"), list) else []:
            claim = _text(it.get("claim"), 200) if isinstance(it, dict) else ""
            if claim:
                social["inferred_from_environment"].append({"claim": claim, "confidence": _num(it.get("confidence"), cap)})
        social["inferred_from_environment"] = social["inferred_from_environment"][:4]

    dq_raw = raw.get("data_quality") if isinstance(raw.get("data_quality"), dict) else {}
    dq_level = dq_raw.get("level") if dq_raw.get("level") in _QUALITY else "low"
    if texts_used == 0:
        dq_level = "none"
    elif texts_used < LOW_DATA_TEXTS and _QUALITY.index(dq_level) > 1:
        dq_level = "low"
    contradictions = []
    for it in dq_raw.get("contradictions") if isinstance(dq_raw.get("contradictions"), list) else []:
        if isinstance(it, dict) and _text(it.get("description"), 300):
            contradictions.append({"aspect": _text(it.get("aspect"), 80), "description": _text(it.get("description"), 300)})

    return {
        "user": user,
        "temperament": temperament,
        "psychotype": psychotype,
        "needs": needs,
        "need_subjects": subjects,
        "need_subject_links": links[:6],
        "aspects": aspects,
        "interests": _labels(raw.get("interests"), cap),
        "topics": _labels(raw.get("topics"), cap),
        "communication_spheres": spheres,
        "social_context": social,
        "data_quality": {
            "level": dq_level,
            "contradictions": contradictions[:5],
            "limitations": _str_list(dq_raw.get("limitations"), 6, 200),
            "overall_confidence": _num(dq_raw.get("overall_confidence"), cap),
        },
        "summary": _text(raw.get("summary"), 500),
    }


# ── кэш и пересчёт ──────────────────────────────────────────────────────────


def job_key(user_id: int, group_id: int | None) -> tuple[int, int]:
    return (user_id, group_id or 0)


def job_state(user_id: int, group_id: int | None) -> dict[str, Any]:
    return dict(_JOBS.get(job_key(user_id, group_id)) or {"state": "idle"})


def _llm_used(provider: str | None, model: str | None) -> dict[str, str | None]:
    if provider is None:
        name, mdl = llm_registry.get_active()
        return {"provider": name, "model": model or mdl}
    return {"provider": provider, "model": model}


async def read_cached(db, user: VozdUser, group_id: int | None) -> dict[str, Any]:
    """Последний сохранённый профиль (LLM не вызывается). stale — данные изменились или поменялся промт."""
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
    if row is None:
        out.update(status="not_computed", profile=None, computed_at=None, stale=False, stale_reasons=[])
        return out
    ds = await load_dataset(db, user, group_id)
    reasons = []
    if row.signature != ds.signature:
        reasons.append("new_data")
    if (row.llm or {}).get("prompt") != prompt_hash():
        reasons.append("prompt_changed")
    out.update(
        status=row.status,
        profile=row.profile,
        computed_at=common.iso(row.computed_at),
        stale=bool(reasons),
        stale_reasons=reasons,
        data=row.data,
        llm={k: v for k, v in (row.llm or {}).items() if k != "prompt"},
    )
    return out


async def _work(job: dict[str, Any], user_id: int, p: dict[str, Any]) -> None:
    t0 = time.monotonic()
    async with AsyncSessionLocal() as db:
        use_project_scope(db, PROJECT_VOZD)
        user = await db.get(VozdUser, user_id)
        if user is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Пользователь не найден")
        ds = await load_dataset(db, user, p["group_id"])
    message, volume = render_message(ds, p["max_chars"])
    job["volume"] = volume
    system = load_prompt(PROMPT_NAME)
    raw = await ask_llm_json(
        message, system=system, temperature=0.1, max_tokens=MAX_TOKENS, provider=p["provider"], model=p["model"]
    )
    try:
        profile = normalize_profile(raw, volume, ds.user)
    except ValueError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"LLM вернула непригодный ответ: {exc}") from exc
    llm = {**_llm_used(p["provider"], p["model"]), "prompt": prompt_hash(), "seconds": round(time.monotonic() - t0, 1)}
    row = {
        "user_id": user_id,
        "group_key": p["group_id"] or 0,
        "status": "computed",
        "profile": profile,
        "data": volume,
        "llm": llm,
        "signature": ds.signature,
        "computed_at": _now(),
    }
    async with AsyncSessionLocal() as wdb:
        stmt = pg_insert(VozdUserProfile).values(**row)
        await wdb.execute(
            stmt.on_conflict_do_update(
                constraint="uq_vozd_user_profiles",
                set_={k: row[k] for k in ("status", "profile", "data", "llm", "signature", "computed_at")},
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
        logger.error("vozd_profiling_failed", user_id=user_id, error=job["error"], exc_info=exc)
    finally:
        job["finished_at"] = _now().isoformat()


async def recalculate(user_id: int, *, wait: bool, **kw: Any) -> dict[str, Any]:
    """Пересчитать профиль: wait=True — дождаться, wait=False — запустить в фоне. Прежний профиль при сбое не затирается."""
    key = job_key(user_id, kw["group_id"])
    cur = _JOBS.get(key)
    if cur and cur.get("state") == "running":
        raise HTTPException(status.HTTP_409_CONFLICT, "Профилирование этого пользователя уже идёт")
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
            raise HTTPException(job.get("status_code", 500), f"Профилирование не удалось: {job['error']}")
    else:
        task = asyncio.create_task(_run_job(job, user_id, kw))
        _TASKS.add(task)
        task.add_done_callback(_TASKS.discard)
    return dict(job)
