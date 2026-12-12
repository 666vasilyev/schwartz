"""Нормализация контактных полей (телефон, ФИО, адрес и т.п.) источников и регуляторов."""
from __future__ import annotations


def clean_text(value: str | None) -> str | None:
    """Пробелы по краям убираются; пустая строка → None (очистка поля через PATCH)."""
    if value is None:
        return None
    value = value.strip()
    return value or None
