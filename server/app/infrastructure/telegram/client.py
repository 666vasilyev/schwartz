"""Telethon client factory — uses TelegramSession from DB."""
from __future__ import annotations

import json
import os
import time
import asyncio
from contextlib import asynccontextmanager
from typing import AsyncGenerator, Any
from urllib.parse import urlparse

from app.core.config import get_settings
from app.infrastructure.db.orm.models import TelegramSession


class TelegramClientError(Exception):
    pass


class NoActiveTelegramSession(TelegramClientError):
    pass


# ── FloodWait cooldown + кэш peer'ов ──────────────────────────────────────────
# ResolveUsernameRequest у Telegram жёстко лимитирован. Раньше каждый сбор делал
# get_entity(username) и при FloodWait планировщик ретраил каждые 1–5 минут,
# продлевая бан. Теперь: (1) resolve выполняется один раз на канал (кэш на диске),
# (2) при FloodWait в Telegram не ходим до конца ожидания.
_CACHE_PATH = os.environ.get("TG_ENTITY_CACHE_PATH", "/app/media/tg_entity_cache.json")
_entity_cache: dict[str, tuple[int, int]] | None = None
_flood_until: float = 0.0  # unix-time, до которого Telegram не трогаем


def _load_cache() -> dict[str, tuple[int, int]]:
    global _entity_cache
    if _entity_cache is None:
        try:
            with open(_CACHE_PATH, encoding="utf-8") as f:
                _entity_cache = {k: (int(v[0]), int(v[1])) for k, v in json.load(f).items()}
        except Exception:
            _entity_cache = {}
    return _entity_cache


def _save_cache() -> None:
    try:
        os.makedirs(os.path.dirname(_CACHE_PATH), exist_ok=True)
        with open(_CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(_entity_cache or {}, f)
    except Exception:
        pass


def _check_cooldown() -> None:
    left = int(_flood_until - time.time())
    if left > 0:
        raise TelegramClientError(
            f"Telegram FloodWait: пауза ещё {left} с (запросы к Telegram приостановлены)"
        )


def _set_cooldown(seconds: int) -> None:
    global _flood_until
    _flood_until = max(_flood_until, time.time() + int(seconds) + 10)


async def _get_peer(client: Any, username: str) -> Any:
    """Возвращает peer канала; resolve по username только при промахе кэша."""
    from telethon.tl.types import Channel, InputPeerChannel

    key = username.lower().lstrip("@")
    cache = _load_cache()
    if key in cache:
        cid, ahash = cache[key]
        return InputPeerChannel(cid, ahash)

    entity = await client.get_entity(username)  # единственный ResolveUsername
    if isinstance(entity, Channel) and getattr(entity, "access_hash", None) is not None:
        cache[key] = (entity.id, entity.access_hash)
        _save_cache()
    return entity


def _build_proxy(proxy_url: str) -> dict | None:
    """
    PROXY-URL (socks5://user:pass@host:1080, socks5h://…, socks4://…, http://…) → dict для Telethon.

    Нужен пакет python-socks: без него Telethon МОЛЧА игнорирует proxy и ходит в Telegram
    напрямую (в закрытом контуре это даёт TimeoutError на connect). Поэтому, если прокси
    задан, а python-socks не установлен — падаем с понятной ошибкой, а не подключаемся мимо прокси.
    rdns=True — DNS-резолв на стороне прокси (поведение socks5h).
    """
    if not proxy_url:
        return None
    try:
        import python_socks  # noqa: F401
    except ImportError as exc:
        raise TelegramClientError(
            "Задан PROXY, но не установлен python-socks (pip install 'python-socks[asyncio]'): "
            "без него Telethon игнорирует прокси и подключается к Telegram напрямую"
        ) from exc

    p = urlparse(proxy_url)
    scheme = (p.scheme or "").lower()
    proxy_type = {"socks4": "socks4", "socks4a": "socks4", "http": "http", "https": "http"}.get(scheme, "socks5")
    proxy: dict = {
        "proxy_type": proxy_type,
        "addr": p.hostname or "127.0.0.1",
        "port": p.port or 1080,
        "rdns": True,
    }
    if p.username:
        proxy["username"] = p.username
        proxy["password"] = p.password or ""
    return proxy


# ── Общее подключение ─────────────────────────────────────────────────────────
# Раньше каждая задача сбора открывала собственное MTProto-соединение через прокси:
# рукопожатие через VPN занимало 60+ с (а то и таймаут), до 5 задач параллельно
# использовали одну и ту же сессию (риск AUTH_KEY_DUPLICATED), и очередь из ~100
# источников не успевала разгребаться. Теперь одно живое подключение на сессию,
# обращения к нему сериализуются блокировкой — запросы к Telegram быстрые (секунды).
_CONNECT_TIMEOUT_SECONDS = 30
_shared_client: Any = None
_shared_key: tuple[Any, ...] | None = None
_shared_lock: asyncio.Lock | None = None


def _get_lock() -> asyncio.Lock:
    global _shared_lock
    if _shared_lock is None:
        _shared_lock = asyncio.Lock()
    return _shared_lock


async def _drop_shared() -> None:
    """Закрывает и забывает общее подключение (следующий вызов создаст новое)."""
    global _shared_client, _shared_key
    client, _shared_client, _shared_key = _shared_client, None, None
    if client is not None:
        try:
            await asyncio.wait_for(client.disconnect(), timeout=10)
        except BaseException:  # noqa: BLE001 — отмена/ошибка закрытия не должна ничего ломать
            pass


@asynccontextmanager
async def telegram_client(session: TelegramSession) -> AsyncGenerator[Any, None]:
    """
    Yields a connected Telethon TelegramClient routed through proxy.
    Подключение общее и переиспользуется между задачами; доступ сериализован.
    Usage:
        async with telegram_client(session) as client:
            entity = await client.get_entity(...)
    """
    global _shared_client, _shared_key
    try:
        from telethon import TelegramClient
        from telethon.sessions import StringSession
    except ImportError as exc:
        raise TelegramClientError(
            "telethon не установлен. Добавьте telethon в requirements.txt"
        ) from exc

    settings = get_settings()
    proxy = _build_proxy(settings.proxy)
    key = (session.api_id, session.api_hash, session.session_string, settings.proxy)

    async with _get_lock():
        if _shared_client is not None and _shared_key != key:
            await _drop_shared()  # сессию/прокси сменили

        if _shared_client is not None and not _shared_client.is_connected():
            await _drop_shared()

        if _shared_client is None:
            client = TelegramClient(
                StringSession(session.session_string),
                session.api_id,
                session.api_hash,
                proxy=proxy,
                timeout=15,
                connection_retries=2,
                retry_delay=1,
            )
            try:
                await asyncio.wait_for(client.connect(), timeout=_CONNECT_TIMEOUT_SECONDS)
            except BaseException:
                try:
                    await asyncio.wait_for(client.disconnect(), timeout=5)
                except BaseException:  # noqa: BLE001
                    pass
                raise
            _shared_client, _shared_key = client, key

        try:
            yield _shared_client
        except BaseException as exc:
            # FloodWait и «канал не найден» — штатные ответы Telegram, соединение живо.
            # Любая другая ошибка/таймаут/отмена задачи — подключение могло зависнуть,
            # поэтому пересоздаём его в следующий раз.
            if type(exc).__name__ not in {"FloodWaitError", "TelegramClientError", "UsernameNotOccupiedError",
                                          "UsernameInvalidError", "ChannelPrivateError", "ValueError"}:
                await _drop_shared()
            raise


async def check_session(session: TelegramSession) -> dict[str, Any]:
    """Verify that a session can connect and is authorized."""
    try:
        async with telegram_client(session) as client:
            authorized = await client.is_user_authorized()
            if not authorized:
                return {"valid": False, "reason": "Сессия не авторизована"}
            me = await client.get_me()
            return {
                "valid": True,
                "user_id": me.id if me else None,
                "username": getattr(me, "username", None),
                "phone": getattr(me, "phone", None),
                "first_name": getattr(me, "first_name", None),
            }
    except TelegramClientError as exc:
        return {"valid": False, "reason": str(exc)}
    except Exception as exc:
        return {"valid": False, "reason": f"{type(exc).__name__}: {exc}"}


async def resolve_channel(session: TelegramSession, username: str) -> dict[str, Any]:
    """Get channel/group info by username."""
    async with telegram_client(session) as client:
        entity = await client.get_entity(username)
        return {
            "id": entity.id,
            "title": getattr(entity, "title", None),
            "username": getattr(entity, "username", None),
            "participants_count": getattr(entity, "participants_count", None),
            "description": getattr(getattr(entity, "full_chat", None), "about", None),
        }


async def fetch_channel_posts(
    session: TelegramSession,
    username: str,
    limit: int = 20,
    min_id: int = 0,
) -> tuple[list[dict[str, Any]], int | None]:
    """
    Fetch posts from a Telegram channel.
    Returns (posts, max_message_id_seen).
    min_id: collect only messages with id > min_id (for incremental fetch).
    """
    try:
        from telethon.tl.types import MessageMediaDocument, MessageMediaPhoto, MessageReactions
    except ImportError as exc:
        raise TelegramClientError("telethon не установлен") from exc

    try:
        from telethon.errors import FloodWaitError
    except ImportError as exc:
        raise TelegramClientError("telethon не установлен") from exc

    _check_cooldown()

    posts: list[dict[str, Any]] = []
    max_id_seen: int | None = None

    try:
        async with telegram_client(session) as client:
            entity = await _get_peer(client, username)
            async for msg in client.iter_messages(entity, limit=limit, min_id=min_id):
                if not msg.date:
                    continue

                media_urls: list[str] = []
                if isinstance(msg.media, MessageMediaPhoto):
                    media_urls.append(f"tg://photo/{msg.id}")
                elif isinstance(msg.media, MessageMediaDocument):
                    doc = msg.media.document
                    if doc:
                        media_urls.append(f"tg://document/{doc.id}")

                reactions: dict[str, int] = {}
                if msg.reactions and isinstance(msg.reactions, MessageReactions):
                    for r in (msg.reactions.results or []):
                        emoji = getattr(r.reaction, "emoticon", "?")
                        reactions[emoji] = r.count

                if max_id_seen is None or msg.id > max_id_seen:
                    max_id_seen = msg.id

                posts.append({
                    "external_id": str(msg.id),
                    "text": msg.message or "",
                    "published_at": msg.date.isoformat(),
                    "views": msg.views or 0,
                    "reactions": reactions,
                    "comments": msg.replies.replies if msg.replies else 0,
                    "media_urls": media_urls,
                    "is_forwarded": msg.fwd_from is not None,
                })
    except FloodWaitError as exc:
        _set_cooldown(exc.seconds)
        raise TelegramClientError(
            f"Telegram FloodWait: нужно подождать {exc.seconds} с"
        ) from exc
    except ValueError as exc:
        # устаревший peer в кэше (канал сменил username/удалён) — сбросить и пусть повторит
        _load_cache().pop(username.lower().lstrip("@"), None)
        _save_cache()
        raise TelegramClientError(f"Не удалось получить канал {username}: {exc}") from exc

    return posts, max_id_seen
