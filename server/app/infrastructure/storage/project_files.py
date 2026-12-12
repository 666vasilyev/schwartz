"""
Хранение пользовательских файлов проектов на диске.

FILES_ROOT/<project>/<stored_name> — у wall и vozd отдельные директории. FILES_ROOT должен быть на
персистентном volume (docker-compose.yml: user_files) и НЕ совпадать с MEDIA_ROOT, который nginx
отдаёт публично: файлы скачиваются только через API с авторизацией.
"""
from __future__ import annotations

import re
import uuid
from pathlib import Path

from fastapi import HTTPException, UploadFile, status

from app.core.config import get_settings

_CHUNK = 1024 * 1024
_EXT_RE = re.compile(r"^\.[A-Za-z0-9]{1,10}$")


def project_dir(project: str) -> Path:
    d = Path(get_settings().files_root) / project
    d.mkdir(parents=True, exist_ok=True)
    return d


def file_path(project: str, stored_name: str) -> Path:
    # stored_name генерируется сервером (uuid + расширение), но подстраховываемся от обхода каталогов
    return project_dir(project) / Path(stored_name).name


def safe_original_name(name: str | None) -> str:
    """Имя для скачивания: без путей и управляющих символов, до 255 символов."""
    base = (name or "").replace("\\", "/").split("/")[-1]
    base = re.sub(r"[\x00-\x1f\x7f]", "", base).strip().strip(".")
    return (base or "file")[:255]


async def save_upload(project: str, file: UploadFile) -> tuple[str, str, int]:
    """Потоково пишет файл на диск. Возвращает (original_name, stored_name, size_bytes)."""
    max_bytes = get_settings().files_max_mb * 1024 * 1024
    original = safe_original_name(file.filename)
    ext = Path(original).suffix.lower()
    stored = uuid.uuid4().hex + (ext if _EXT_RE.match(ext) else "")
    path = file_path(project, stored)

    size = 0
    try:
        with path.open("wb") as out:
            while chunk := await file.read(_CHUNK):
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail=f"Максимальный размер файла — {get_settings().files_max_mb} МБ",
                    )
                out.write(chunk)
        if size == 0:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Пустой файл")
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return original, stored, size


def delete_file(project: str, stored_name: str) -> None:
    file_path(project, stored_name).unlink(missing_ok=True)
