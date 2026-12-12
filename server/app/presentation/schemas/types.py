"""Общие аннотированные типы полей схем."""
from __future__ import annotations

from typing import Annotated

from pydantic import AfterValidator

from app.utils.contacts import clean_text

# Текстовое поле контактов: пробелы по краям убираются, пустая строка → None (очистка в PATCH)
CleanText = Annotated[str | None, AfterValidator(clean_text)]
