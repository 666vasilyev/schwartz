from functools import lru_cache
from pydantic import Field
from urllib.parse import quote_plus
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── LLM ───────────────────────────────────────────────────────────────────
    # Всё задаётся в .env: LLM_PROVIDER, LLM_MODEL, OLLAMA_BASE_URL, OLLAMA_API_KEY, OLLAMA_MODELS
    llm_provider: str = Field(default="ollama", alias="LLM_PROVIDER")
    llm_model: str = Field(default="gemma4:31b", alias="LLM_MODEL")

    # Ollama (или любой OpenAI-совместимый сервер): адрес С /v1, например http://host:11434/v1.
    # Адрес без значения по умолчанию — берётся только из .env.
    ollama_base_url: str = Field(default="", alias="OLLAMA_BASE_URL")
    # Ключ (Bearer) — нужен, если перед Ollama стоит прокси/шлюз с авторизацией; пустой — без заголовка
    ollama_api_key: str = Field(default="", alias="OLLAMA_API_KEY")
    # Дополнительные модели для списка выбора (через запятую); активная LLM_MODEL добавляется сама
    ollama_models: str = Field(default="", alias="OLLAMA_MODELS")

    # OpenAI
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    openai_base_url: str = "https://api.openai.com/v1"

    # Прокси для Telegram MTProto (например socks5://host-gateway:1080)
    proxy: str = ""

    # Application
    app_env: str = "development"
    log_level: str = "INFO"
    destruct_threshold: float = 0.75
    POSTGRES_HOST: str = Field(default="localhost", alias="POSTGRES_HOST")
    POSTGRES_PORT: int = Field(default=5432, alias="POSTGRES_PORT")
    POSTGRES_DB: str = Field(default="strag", alias="POSTGRES_DB")
    POSTGRES_USER: str = Field(default="postgres", alias="POSTGRES_USER")
    POSTGRES_PASSWORD: str = Field(default="123", alias="POSTGRES_PASSWORD")

    # Токены VK только из таблицы vk_access_tokens (см. миграции)
    vk_api_version: str = "5.199"
    vk_api_base_url: str = "https://api.vk.com/method"

    # Telegram MTProto (Telethon) — для сбора с Telegram-каналов
    telegram_api_id: int = 0
    telegram_api_hash: str = ""
    telegram_session_string: str = ""  # StringSession от Telethon

    # HTTP collector (client): GET /collect на сервере вызывает POST …/collect/public
    collector_base_url: str = Field(
        default="http://127.0.0.1:8080",
        description="База URL клиента-сборщика, например http://client:8080",
    )
    # Тот же секрет, что у collector; пустой — без заголовка Authorization (локальная разработка)
    collector_shared_secret: str = ""
    # Шаблон клиента-сборщика: docker-образ (docker save → .tar), смонтированный в контейнер server
    collector_image_path: str = Field(
        default="/app/collector_template/collector-client.tar", alias="COLLECTOR_IMAGE_PATH"
    )
    # Клиент считается online, если heartbeat был не позже этого числа секунд назад
    collector_online_seconds: int = Field(default=180, alias="COLLECTOR_ONLINE_SECONDS")

    # Каталог для загружаемых файлов (картинки источников и т.п.). Должен быть
    # на персистентном volume — см. docker-compose.yml (media_uploads).
    media_root: str = Field(default="/app/media", alias="MEDIA_ROOT")
    # Хранилище пользовательских файлов (wall/vozd, скачиваются через API с авторизацией).
    # Намеренно ВНЕ MEDIA_ROOT: тот каталог nginx отдаёт публично, без проверки токена.
    files_root: str = Field(default="/app/files", alias="FILES_ROOT")
    files_max_mb: int = Field(default=200, alias="FILES_MAX_MB")
    prompts_root: str = Field(default="/app/server/prompts", alias="PROMPTS_ROOT")

    # ── Auth ─────────────────────────────────────────────────────────────────
    # Секрет для подписи JWT access-токенов (HS256). ОБЯЗАТЕЛЬНО переопределить
    # в .env для production — дефолт годится только для локальной разработки.
    jwt_secret: str = Field(default="dev-insecure-secret-change-me", alias="JWT_SECRET")
    jwt_access_token_expire_minutes: int = 60
    jwt_refresh_token_expire_days: int = 30

    # ── Clustering / embeddings ────────────────────────────────────────────
    # Имя модели sentence-transformers; должно соответствовать embedding_dim
    embedding_model_name: str = "intfloat/multilingual-e5-base"
    embedding_dim: int = 768
    # Максимальная длина текста, отдаваемая модели (символы, не токены).
    embedding_max_chars: int = 2000
    # Сколько постов считать за один вызов encode(); подбирается под RAM/CPU
    embedding_batch_size: int = 32

    # ── Лемматизация (см. app/application/services/content/lemmatizer/) ────
    # Директория с ресурсами Stanza (модель en) — смонтирована как volume
    # (см. docker-compose.yml), чтобы модель скачивалась один раз и дальше
    # переживала пересборки образа (offline), как HF_HOME для sentence-transformers.
    stanza_resources_dir: str = Field(default="/cache/stanza", alias="STANZA_RESOURCES_DIR")

    # Порог cosine similarity для отнесения поста к существующему сюжету.
    # 1.0 — идентично, 0.0 — ортогонально. 0.78–0.85 — типовой диапазон для новостей.
    cluster_similarity_threshold: float = 0.82
    # Скользящее окно для поиска кандидатов-кластеров (дней).
    cluster_window_days: int = 7
    # Вес нового поста в EMA-центроиде кластера (0..1): c' = alpha*v + (1-alpha)*c.
    # Раньше центроид считался как running mean по ВСЕЙ истории кластера — при
    # тысячах постов вес нового поста стремится к 0, центроид "замерзает" и
    # вырождается в среднее по всему корпусу, которое из-за анизотропии
    # embedding-пространства оказывается неожиданно похоже почти на что угодно
    # ("хаб"-эффект: кластер начинает пожирать всё подряд). EMA держит центроид
    # актуальным для недавнего содержимого, а не всей истории с момента создания.
    cluster_centroid_ema_alpha: float = 0.2
    # Жёсткий потолок размера кластера: при достижении — кластер перестаёт быть
    # кандидатом для новых постов (принудительно создаётся новый кластер).
    # Страховка от мега-кластеров независимо от качества центроида.
    cluster_max_size: int = 500
    # Минимум постов в сюжете, чтобы он считался "созревшим" (для тренд-выборки).
    cluster_min_size_for_trending: int = 3
    # Период фоновой задачи кластеризации (секунды).
    clustering_tick_seconds: int = 120
    # Максимум постов, обрабатываемых за один тик (защита от длинных батчей).
    clustering_batch_size: int = 200
    # Включена ли фоновая задача кластеризации (в тестах можно выключить).
    clustering_enabled: bool = True

    # ── Кеш трендовых ответов (см. application/services/cache/trend_cache.py) ──
    # Кеш GET /clusters/trending, POST /analyze/lemma/categories/overview и
    # GET /analyze/lemma/trend-candidates: ответ считается раз в TTL и отдаётся из памяти.
    trend_cache_enabled: bool = True
    trend_cache_ttl_seconds: int = 10800  # 3 часа
    trend_cache_max_entries: int = 300  # потолок записей (вытесняются самые давние по обращению)
    trend_cache_idle_drop_seconds: int = 86400  # запись без обращений сутки — удаляется, а не обновляется

    # ── Проект «воздействие» (vozd) ────────────────────────────────────────
    # Дампы JSON, которые пишутся по завершении прогона сбора
    vozd_dump_dir: str = "./vozd_dumps"
    vozd_posts_per_source_default: int = 300
    vozd_posts_per_source_max: int = 1000
    # Сколько последних постов/репостов собирать со стены участника
    vozd_profile_posts_limit: int = 100
    # Минимальный интервал между VK-запросами сбора vozd (сек); не влияет на wall
    vozd_vk_min_interval_seconds: float = 0.34
    # Автосбор по расписанию: как часто планировщик проверяет группы (сек) и глубина пересбора
    # комментариев (посты младше N дней собираются заново), если не задана в параметрах группы
    vozd_scheduler_tick_seconds: float = 60.0
    vozd_comments_refresh_days_default: int = 7

    # ── Анализ воздействия: экспертная база знаний SWI-Prolog (выбор добровольно
    # приемлемых методов/способов воздействия по группе/подгруппе; см.
    # infrastructure/clients/prolog_client.py и use_case/vozd/impact.py) ──────
    # Файлы .pl лежат отдельно от кода приложения (volume в docker-compose,
    # как и vozd_prompts), чтобы правки экспертной базы не требовали пересборки.
    prolog_dir: str = "/app/server/prolog"
    swipl_path: str = "swipl"
    prolog_timeout_seconds: float = 30.0

    # ── Жалобы и отчёты (см. app/use_case/complaints) ──────────────────────
    # SMTP для отправки жалоб и отчётов регулятору. Пустой smtp_host — отправка
    # невозможна (запрос с dry_run=false завершится ошибкой 503).
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    # Адрес отправителя; пустой — берётся smtp_user
    smtp_from: str = ""
    # STARTTLS на обычном порту (587); для SMTPS (порт 465) включить smtp_use_ssl
    smtp_starttls: bool = True
    smtp_use_ssl: bool = False
    smtp_timeout_seconds: float = 20.0
    # Безопасный дефолт: пока явно не выключено, письма только формируются и
    # пишутся в журнал (status=dry_run), но реально не уходят. Для боевой отправки:
    # REPORT_DISPATCH_DRY_RUN=false. Переопределяется полем dry_run в запросе.
    report_dispatch_dry_run: bool = True
    # Сколько постов сюжета (по убыванию свежести) уходит в LLM при отчёте регулятору
    regulator_report_max_posts: int = 20

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def ASYNC_DATABASE_URL(self) -> str:
        # Используем psycopg (синхронный) вместо asyncpg из-за проблем совместимости с Python 3.14
        user_quoted = quote_plus(self.POSTGRES_USER)
        password_quoted = quote_plus(self.POSTGRES_PASSWORD)
        return (
            f"postgresql+psycopg://{user_quoted}:{password_quoted}"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )
    
    @property
    def SYNC_DATABASE_URL(self) -> str:
        user_quoted = quote_plus(self.POSTGRES_USER)
        password_quoted = quote_plus(self.POSTGRES_PASSWORD)
        return (
            f"postgresql+psycopg://{user_quoted}:{password_quoted}"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )



@lru_cache
def get_settings() -> Settings:
    return Settings()
