from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# Проект, к которому относится файл. Флаг передаётся query-параметром `project` во всех ручках.
ProjectName = Literal["wall", "vozd"]


class StoredFileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project: ProjectName
    original_name: str = Field(description="Имя файла при скачивании")
    content_type: str | None
    size_bytes: int
    description: str | None
    uploaded_by_user_id: int | None
    created_at: datetime
    download_url: str = Field(description="Относительный URL скачивания (нужен Bearer-токен и тот же project)")


class StoredFileListResponse(BaseModel):
    items: list[StoredFileRead]
    total: int
    skip: int
    limit: int
