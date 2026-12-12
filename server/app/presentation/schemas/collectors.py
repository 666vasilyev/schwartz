from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

KNOWN_PLATFORMS = ("vk", "rss", "telegram")


class CollectorRegisterRequest(BaseModel):
    """Добавление сборщика: вызывает сам контейнер client при старте (и далее раз в минуту)."""
    name: str = Field(min_length=2, max_length=128, description="Уникальное имя клиента")
    base_url: str = Field(min_length=7, max_length=512, description="Адрес, по которому сервер достучится до клиента, напр. http://10.8.0.5:8080")
    platforms: list[str] = Field(default_factory=lambda: list(KNOWN_PLATFORMS), description="vk | rss | telegram")
    version: str | None = Field(default=None, max_length=64)
    vpn_address: str | None = Field(default=None, max_length=64)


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


class CollectorRegisterResponse(CollectorRead):
    """Ответ регистрации: heartbeat_interval_seconds — как часто клиенту слать heartbeat."""
    heartbeat_interval_seconds: int = 60
