"""
Загрузчик промптов LLM из отдельных файлов (server/prompts/*.txt) — а не из
константных строк в коде.

Смысл: промпты должны быть редактируемы без пересборки образа (см.
docker-compose.yml — server/prompts смонтирован bind-mount'ом внутрь
контейнера) и должны быть видны через API (см.
presentation/api/routes/llm_settings.py — GET /api/v1/llm/prompts).

Намеренно БЕЗ кэширования (в отличие от lemma_scorer._load_index с
lru_cache): весь смысл фичи — редактировать файл на диске и сразу увидеть
эффект без рестарта сервера.
"""
from __future__ import annotations

import re
import string
from datetime import datetime, timezone
from pathlib import Path

from app.core.config import get_settings


class PromptNotFoundError(ValueError):
    """Файл промпта с таким именем не найден в PROMPTS_ROOT."""


def _prompts_dir() -> Path:
    return Path(get_settings().prompts_root)


def _prompt_path(name: str) -> Path:
    # Разрешаем передавать имя как с расширением, так и без — но всегда
    # только простое имя файла (без поддиректорий) во избежание path traversal.
    safe_name = Path(name).name
    if not safe_name.endswith(".txt"):
        safe_name = f"{safe_name}.txt"
    return _prompts_dir() / safe_name


def prompt_file_path(name: str) -> Path:
    """Путь к файлу промпта на диске (для отображения «внутреннего расположения» на фронте)."""
    return _prompt_path(name)


def load_prompt(name: str) -> str:
    """Читает промпт из файла как есть, без .format(). Для статических промптов
    (могут содержать «живые» фигурные скобки — примеры JSON в тексте)."""
    path = _prompt_path(name)
    if not path.is_file():
        raise PromptNotFoundError(f"Файл промпта не найден: {path}")
    return path.read_text(encoding="utf-8")


def render_prompt(name: str, **kwargs: object) -> str:
    """Читает промпт-шаблон и подставляет {placeholder}. Для динамических
    промптов (lemma_llm_extractor) — литеральные фигурные скобки в самом
    файле должны быть экранированы как {{ / }}."""
    return load_prompt(name).format(**kwargs)


def list_prompts() -> list[dict]:
    """Перечисляет все *.txt файлы в PROMPTS_ROOT — имя, файл, путь на диске,
    размер, время изменения. Для «внутреннего расположения» промптов на фронте."""
    d = _prompts_dir()
    if not d.is_dir():
        return []
    items: list[dict] = []
    for path in sorted(d.glob("*.txt")):
        stat = path.stat()
        items.append(
            {
                "name": path.stem,
                "filename": path.name,
                "path": str(path),
                "size_bytes": stat.st_size,
                "modified_at": stat.st_mtime,
            }
        )
    return items


# ── Запись промптов ──────────────────────────────────────────────────────────
_NAME_RE = re.compile(r"^[A-Za-z0-9_\-]{1,100}$")
MAX_PROMPT_BYTES = 200_000
_HISTORY_DIRNAME = ".history"
# Промпты, которые код подставляет через render_prompt(.format): для них при записи проверяются
# плейсхолдеры. Остальные — статичный текст (load_prompt), в нём «живые» скобки допустимы.
DYNAMIC_PROMPTS = frozenset(
    {"lemma_extract_system", "lemma_weight_assignment_system", "value_lemma_classify_system"}
)


class PromptValidationError(ValueError):
    """Имя или содержимое промпта не прошло проверку."""


class PromptExistsError(ValueError):
    """Промпт с таким именем уже существует."""


def _clean_name(name: str) -> str:
    if "/" in name or "\\" in name:
        raise PromptValidationError("Имя промпта не должно содержать «/» или «\\»")
    stem = name
    if stem.endswith(".txt"):
        stem = stem[:-4]
    if not _NAME_RE.match(stem):
        raise PromptValidationError(
            "Имя промпта: латиница, цифры, «_» и «-», до 100 символов (расширение .txt добавится само)"
        )
    return stem


def _placeholders(text: str) -> set[str] | None:
    """Имена {плейсхолдеров} для .format(); None — текст не разбирается как format-шаблон."""
    try:
        return {f for _, f, _, _ in string.Formatter().parse(text) if f}
    except ValueError:
        return None


def _validate_content(content: str) -> None:
    if not content.strip():
        raise PromptValidationError("Текст промпта пуст")
    if len(content.encode("utf-8")) > MAX_PROMPT_BYTES:
        raise PromptValidationError(f"Промпт больше {MAX_PROMPT_BYTES // 1000} КБ")


def _write_atomic(path: Path, content: str) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)


def update_prompt(name: str, content: str) -> dict:
    """
    Перезаписывает существующий промпт. Прежняя версия сохраняется в
    PROMPTS_ROOT/.history/<имя>.<UTC-время>.txt (список list_prompts её не показывает).

    Защита динамических шаблонов (render_prompt → .format): если в старом файле были
    {плейсхолдеры}, новый текст должен разбираться как format-шаблон и не вводить новых
    имён — иначе сервер упал бы на следующем запросе.
    """
    stem = _clean_name(name)
    _validate_content(content)
    path = _prompt_path(stem)
    if not path.is_file():
        raise PromptNotFoundError(f"Файл промпта не найден: {path}")

    old = path.read_text(encoding="utf-8")
    old_fields = _placeholders(old) if stem in DYNAMIC_PROMPTS else None
    if old_fields:  # динамический шаблон с плейсхолдерами
        new_fields = _placeholders(content)
        if new_fields is None:
            raise PromptValidationError(
                "Это динамический шаблон: фигурные скобки, не являющиеся плейсхолдерами, нужно экранировать как {{ }}"
            )
        extra = new_fields - old_fields
        if extra:
            raise PromptValidationError(f"Новые плейсхолдеры недопустимы (код их не подставляет): {sorted(extra)}")

    backup = None
    if old != content:
        hist = _prompts_dir() / _HISTORY_DIRNAME
        hist.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup = hist / f"{stem}.{stamp}.txt"
        backup.write_text(old, encoding="utf-8")
        _write_atomic(path, content)
    return {"name": stem, "path": str(path), "changed": old != content, "backup_path": str(backup) if backup else None}


def create_prompt(name: str, content: str) -> dict:
    """Создаёт новый файл промпта; существующий не перезаписывает (для этого update_prompt)."""
    stem = _clean_name(name)
    _validate_content(content)
    path = _prompt_path(stem)
    if path.exists():
        raise PromptExistsError(f"Промпт '{stem}' уже существует — используйте PUT для перезаписи")
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_atomic(path, content)
    return {"name": stem, "path": str(path), "changed": True, "backup_path": None}
