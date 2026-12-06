"""Нормализация и проверка почтовых адресов (контакты источников и категорий)."""
from __future__ import annotations

import re

# Намеренно простая проверка без внешних зависимостей (email-validator в проекте нет).
_EMAIL_RE = re.compile(r"^[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;.]+$")
MAX_EMAIL_LENGTH = 254


def normalize_email(value: str | None) -> str | None:
    """Пустая строка/None → None; иначе адрес в нижнем регистре. Некорректный → ValueError."""
    if value is None:
        return None
    email = value.strip().lower()
    if not email:
        return None
    if len(email) > MAX_EMAIL_LENGTH or not _EMAIL_RE.match(email):
        raise ValueError(f"Некорректный почтовый адрес: {value!r}")
    return email
