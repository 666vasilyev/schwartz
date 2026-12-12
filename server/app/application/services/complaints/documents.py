"""Тексты документов: жалоба (шаблон, без LLM) и отчёт регулятору (обвязка вокруг ответа LLM)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

MAX_POST_TEXT_CHARS = 3000


class Measure(StrEnum):
    """Тип меры реагирования."""

    PREVENTION = "prevention"    # предотвращение — жалоба администратору/модерации площадки
    CONTAINMENT = "containment"  # купирование — жалоба в руководящие органы местной власти


class RecipientRole(StrEnum):
    MODERATION = "moderation"          # sources.moderation_email
    LOCAL_AUTHORITY = "local_authority"  # sources.local_authority_email
    DECISION_CENTER = "decision_center"  # source_categories.decision_center_email (копия отчёта)


# Мера по роли адресата: модерации — предотвращение, остальные — купирование.
ROLE_MEASURE: dict[RecipientRole, Measure] = {
    RecipientRole.MODERATION: Measure.PREVENTION,
    RecipientRole.LOCAL_AUTHORITY: Measure.CONTAINMENT,
    RecipientRole.DECISION_CENTER: Measure.CONTAINMENT,
}

MEASURE_ROLE: dict[Measure, RecipientRole] = {
    Measure.PREVENTION: RecipientRole.MODERATION,
    Measure.CONTAINMENT: RecipientRole.LOCAL_AUTHORITY,
}

_MEASURE_TITLE = {
    Measure.PREVENTION: "предотвращение",
    Measure.CONTAINMENT: "купирование",
}

_REQUEST = {
    Measure.PREVENTION: (
        "Просим администрацию (модерацию) площадки рассмотреть материал, "
        "ограничить его распространение и принять меры по его удалению."
    ),
    Measure.CONTAINMENT: (
        "Просим руководство органа местной власти рассмотреть материал и принять меры "
        "по купированию его распространения в пределах своей компетенции."
    ),
}


def source_contact_lines(source: object) -> list[str]:
    """Реквизиты площадки из карточки источника (пустые поля пропускаются)."""
    items = [
        ("Юридическое лицо", getattr(source, "legal_entity", None)),
        ("Контактное лицо", getattr(source, "contact_person", None)),
        ("Телефон", getattr(source, "contact_phone", None)),
        ("Адрес", getattr(source, "contact_address", None)),
        ("Страница подачи жалоб", getattr(source, "complaint_url", None)),
        ("Примечание", getattr(source, "contact_notes", None)),
    ]
    return [f"{title}: {value}" for title, value in items if value]


def regulator_lines(categories: list) -> list[str]:
    """Данные регуляторов групп (категорий) источника; категории без этих данных пропускаются."""
    lines: list[str] = []
    for c in categories:
        parts = [
            ("Регулятор", getattr(c, "regulator_name", None)),
            ("Контактное лицо", getattr(c, "regulator_contact_person", None)),
            ("Телефон", getattr(c, "regulator_phone", None)),
            ("Адрес", getattr(c, "regulator_address", None)),
            ("Сайт", getattr(c, "regulator_website", None)),
            ("E-mail", getattr(c, "decision_center_email", None)),
            ("Примечание", getattr(c, "regulator_notes", None)),
        ]
        filled = [f"  {title}: {value}" for title, value in parts if value]
        if filled:
            lines.append(f"Группа источников «{c.name}»:")
            lines += filled
    return lines


@dataclass(frozen=True)
class Document:
    subject: str
    body: str


def _fmt_dt(value: datetime | None) -> str:
    return value.strftime("%d.%m.%Y %H:%M %Z").strip() if value else "не указана"


def build_complaint(
    *,
    measure: Measure,
    direction_title: str,
    direction_code: str,
    threat_id: str,
    source_name: str | None,
    source_url: str | None,
    post_url: str | None,
    post_text: str | None,
    published_at: datetime | None,
    comment: str | None,
    created_at: datetime,
    source_contacts: list[str] | None = None,
) -> Document:
    text = (post_text or "").strip()
    if len(text) > MAX_POST_TEXT_CHARS:
        text = text[:MAX_POST_TEXT_CHARS].rstrip() + "…"
    lines = [
        f"Жалоба на деструктивный материал ({_MEASURE_TITLE[measure]})",
        "",
        f"Дата формирования: {_fmt_dt(created_at)}",
        f"Идентификатор выявленной угрозы: {threat_id}",
        f"Деструктивное направление: {direction_title} ({direction_code})",
        f"Мера реагирования: {_MEASURE_TITLE[measure]}",
        "",
        f"Источник: {source_name or 'не указан'}",
        f"Адрес источника: {source_url or 'не указан'}",
        f"Ссылка на материал: {post_url or 'не указана'}",
        f"Дата публикации: {_fmt_dt(published_at)}",
        "",
    ]
    if source_contacts:
        lines += ["Реквизиты площадки:"] + source_contacts + [""]
    lines += [
        "Текст материала:",
        text or "(текст отсутствует)",
        "",
    ]
    if comment and comment.strip():
        lines += ["Комментарий оператора:", comment.strip(), ""]
    lines.append(_REQUEST[measure])
    return Document(
        subject=f"Жалоба: {direction_title} — {threat_id}",
        body="\n".join(lines),
    )


@dataclass(frozen=True)
class ReportPostRef:
    post_id: int
    source_name: str | None
    published_at: datetime | None
    url: str | None


def build_regulator_report(
    *,
    cluster_id: int,
    direction_title: str | None,
    direction_code: str | None,
    title: str,
    summary: str,
    assessment: str | None,
    recommendations: list[str],
    first_source_name: str | None,
    first_source_url: str | None,
    first_published_at: datetime | None,
    posts_total: int,
    posts: list[ReportPostRef],
    created_at: datetime,
    source_contacts: list[str] | None = None,
    regulators: list[str] | None = None,
) -> Document:
    lines = [
        f"Отчёт для уполномоченного органа: {title}",
        "",
        f"Дата формирования: {_fmt_dt(created_at)}",
        f"Идентификатор выявленной угрозы: cluster:{cluster_id}",
    ]
    if direction_title and direction_code:
        lines.append(f"Деструктивное направление: {direction_title} ({direction_code})")
    lines += [
        f"Первоисточник: {first_source_name or 'не определён'}"
        + (f" ({first_source_url})" if first_source_url else ""),
        f"Дата первой публикации: {_fmt_dt(first_published_at)}",
        f"Материалов в связке: {posts_total}",
        "",
        "Содержание:",
        summary,
    ]
    if source_contacts:
        lines += ["", "Реквизиты площадки первоисточника:"] + source_contacts
    if regulators:
        lines += ["", "Регуляторы групп источников:"] + regulators
    if assessment:
        lines += ["", "Оценка:", assessment]
    if recommendations:
        lines += ["", "Предлагаемые меры:"] + [f"{i}. {r}" for i, r in enumerate(recommendations, 1)]
    if posts:
        lines += ["", "Материалы связки (свежие):"]
        for p in posts:
            lines.append(
                f"- №{p.post_id}, {p.source_name or 'источник не указан'}, {_fmt_dt(p.published_at)}"
                + (f", {p.url}" if p.url else "")
            )
    return Document(subject=f"Отчёт: {title} — cluster:{cluster_id}", body="\n".join(lines))
