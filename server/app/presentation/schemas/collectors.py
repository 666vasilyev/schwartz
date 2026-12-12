from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

KNOWN_PLATFORMS = ("vk", "rss", "telegram")


class CollectorRegisterRequest(BaseModel):
    """Самостоятельная регистрация клиента (вызывает сам контейнер client при старте)."""
    name: str = Field(min_length=2, max_length=128, description="Уникальное имя клиента")
    base_url: str = Field(min_length=7, max_length=512, description="Адрес, по которому сервер достучится до клиента, напр. http://10.8.0.5:8080")
    platforms: list[str] = Field(default_factory=lambda: list(KNOWN_PLATFORMS), description="vk | rss | telegram")
    version: str | None = Field(default=None, max_length=64)
    vpn_address: str | None = Field(default=None, max_length=64)


class CollectorCreateRequest(CollectorRegisterRequest):
    """Ручное добавление клиента оператором."""
    description: str | None = None


class CollectorUpdateRequest(BaseModel):
    base_url: str | None = Field(default=None, min_length=7, max_length=512)
    platforms: list[str] | None = None
    status: str | None = Field(default=None, description="active | disabled")
    vpn_address: str | None = None
    description: str | None = None


class CollectorRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    base_url: str
    platforms: list[str]
    status: str
    online: bool = Field(description="Был heartbeat за последние COLLECTOR_ONLINE_SECONDS")
    version: str | None
    vpn_address: str | None
    description: str | None
    registered_via: str
    created_at: datetime
    last_seen_at: datetime | None


class CollectorListResponse(BaseModel):
    items: list[CollectorRead]
    total: int


class CollectorRegisterResponse(CollectorRead):
    """Ответ регистрации: heartbeat_interval_seconds — как часто клиенту слать heartbeat."""
    heartbeat_interval_seconds: int = 60


class CollectorTemplateInfo(BaseModel):
    """Что можно скачать для развёртывания нового клиента."""
    image_available: bool = Field(description="Файл docker-образа лежит на сервере")
    image_filename: str
    image_size_bytes: int | None
    image_modified_at: datetime | None
    image_download_url: str
    vpn_template_download_url: str
    build_instructions: str = Field(description="Как собрать образ и смонтировать его на сервере")
    deploy_instructions: str = Field(description="Как развернуть клиента и подключить его к серверу")
    env_example: str = Field(description="Пример .env для нового клиента")
