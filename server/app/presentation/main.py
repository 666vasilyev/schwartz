import asyncio
from contextlib import asynccontextmanager
from collections.abc import AsyncGenerator

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.application.services.cache.trend_cache import trend_cache
from app.application.services.content.clustering_runner import runner as clustering_runner
from app.application.services.content import embedder
from app.application.services.scheduler.runner import scheduler
from app.application.services.worker.runner import worker as collection_worker
from app.application.services.vozd.runner import runner as vozd_runner
from app.application.services.vozd.scheduler import vozd_scheduler
from app.core.config import get_settings
from app.infrastructure.clients import llm_registry
from app.infrastructure.db.orm.session import AsyncSessionLocal
from app.infrastructure.repositories.collection_job import recover_stuck_jobs
from app.presentation.api.routes import collect, content, sources
from app.presentation.api.routes.analytics import router as analytics_router
from app.presentation.api.routes.auth import router as auth_router
from app.presentation.api.routes.clusters import router as clusters_router
from app.presentation.api.routes.source_categories import router as source_categories_router
from app.presentation.api.routes.collection import router as collection_router
from app.presentation.api.routes.collectors import router as collectors_router
from app.presentation.api.routes.complaints import router as complaints_router
from app.presentation.api.routes.response_actions import router as response_actions_router
from app.presentation.api.routes.files import router as files_router
from app.presentation.api.routes.markups import router as markups_router
from app.presentation.api.routes.trend_cache import router as trend_cache_router
from app.presentation.api.routes.posts import router as posts_router
from app.presentation.api.routes.schedule import router as schedule_router
from app.presentation.api.routes.vk import router as vk_router
from app.presentation.api.routes.telegram import router as telegram_router
from app.presentation.api.routes.llm_settings import router as llm_settings_router
from app.presentation.api.routes.vozd import router as vozd_router
from app.presentation.api.routes.vozd_analytics import router as vozd_analytics_router
from app.presentation.api.routes.vozd_profiling import router as vozd_profiling_router
from app.presentation.api.routes.vozd_roles import router as vozd_roles_router
from app.presentation.api.routes.vozd_values import router as vozd_values_router
from app.presentation.api.routes.vozd_groups_classification import router as vozd_groups_classification_router
from app.presentation.api.routes.vozd_impact import router as vozd_impact_router
from app.presentation.middleware.request_logging import RequestLoggingMiddleware
from app.utils.log_events import Events
from app.utils.logger import configure_logging, get_logger

configure_logging()
logger = get_logger(__name__)
settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    llm_registry.init_from_settings()
    logger.info(Events.WORKER_HEARTBEAT, message="Application startup", environment=settings.app_env)
    if settings.clustering_enabled:
        # Прогреваем модель заранее — чтобы первый запрос к /clusters/run
        # не тратил 10+ секунд на загрузку и не гонялся с фоновым runner'ом.
        # Не падаем при ошибке: модель подгрузится лениво при первом запросе.
        try:
            await asyncio.to_thread(embedder._get_model)
        except Exception as exc:
            logger.warning("embedder_warmup_failed", error=str(exc))
    # Та же причина, что и у эмбеддера выше: lemmatize_ru_batch (используется
    # в vozd-фильтрах по чёрному списку слов, см. blacklist.load_filter) грузит
    # spaCy ru_core_news_sm лениво, синглтоном на процесс — без прогрева первый
    # же вызов /api/v1/vozd/groups для группы с непустым чёрным списком слов
    # платит эту загрузку (несколько секунд) целиком сам, хотя сама загрузка
    # и вынесена в поток и event loop не блокирует.
    try:
        from app.application.services.content.lemmatizer.ru import _get_nlp_light
        await asyncio.to_thread(_get_nlp_light)
    except Exception as exc:
        logger.warning("lemmatizer_ru_warmup_failed", error=str(exc))
    # Подчистить задачи, застрявшие в running/queued/created с прошлого запуска
    # процесса (redeploy/restart/OOM во время выполнения — worker и scheduler
    # живут как asyncio-таски внутри этого же контейнера, и при его смерти
    # такие записи иначе остаются "активными" навсегда, блокируя источник в
    # find_due_sources — см. историю: так 3 telegram-источника простояли без
    # сборки 29+ дней после redeploy, пока их не нашли вручную через SQL).
    # Дальше SchedulerService подхватывает то же самое периодически (см.
    # _sweep_stuck_jobs в scheduler/runner.py) — здесь только "нулевой" прогон,
    # чтобы не ждать первого тика после свежего деплоя.
    try:
        async with AsyncSessionLocal() as db:
            recovered = await recover_stuck_jobs(db, stale_minutes=30)
            await db.commit()  # сессия не из get_db — без commit изменения откатываются
        if recovered:
            logger.warning(
                Events.WORKER_HEARTBEAT,
                message=f"Startup: recovered {len(recovered)} stuck job(s) from previous process: {recovered}",
                job_ids=recovered,
            )
    except Exception as exc:
        logger.error(Events.WORKER_UNEXPECTED_ERROR, message=f"Startup stuck-job recovery failed: {exc}", error=str(exc))

    collection_worker.start()
    scheduler.start()
    clustering_runner.start()
    trend_cache.start()
    vozd_runner.start()
    vozd_scheduler.start()
    yield
    logger.info(Events.WORKER_SHUTDOWN, message="Application shutdown")
    await vozd_scheduler.stop()
    await vozd_runner.stop()
    await trend_cache.stop()
    await clustering_runner.stop()
    await scheduler.stop()
    await collection_worker.stop()


app = FastAPI(
    title="Destructive Content Analyzer",
    description=(
        "Detects destructive social-media content and identifies psychologically "
        "vulnerable users using LLM and PostgreSQL."
    ),
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(RequestLoggingMiddleware)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.error(
        Events.HTTP_REQUEST_ERROR,
        message="Unhandled server error",
        path=request.url.path,
        method=request.method,
        error_code=type(exc).__name__,
        error_message=str(exc)[:500],
        exc_info=exc,
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Internal server error"},
    )


# Register routers
app.include_router(auth_router)
app.include_router(content.router)
app.include_router(sources.router)
app.include_router(posts_router)
app.include_router(collect.router)
app.include_router(collection_router)
app.include_router(vk_router)
app.include_router(telegram_router)
app.include_router(schedule_router)
app.include_router(clusters_router)
app.include_router(source_categories_router)
app.include_router(llm_settings_router)
app.include_router(complaints_router)
app.include_router(response_actions_router)
app.include_router(collectors_router)
app.include_router(markups_router)
app.include_router(files_router)
app.include_router(trend_cache_router)
app.include_router(analytics_router)
app.include_router(vozd_analytics_router)
app.include_router(vozd_profiling_router)
app.include_router(vozd_roles_router)
app.include_router(vozd_values_router)
app.include_router(vozd_groups_classification_router)
app.include_router(vozd_impact_router)
app.include_router(vozd_router)


@app.get("/health", tags=["Health"], summary="Liveness probe")
async def health() -> dict:
    return {
        "status": "ok",
        "env": settings.app_env,
        "worker": {
            "id": collection_worker.worker_id,
            "running": collection_worker.is_running,
            "active_jobs": collection_worker.running_jobs,
        },
        "scheduler": scheduler.state(),
        "clustering": clustering_runner.state(),
        "trend_cache": {k: v for k, v in trend_cache.state().items() if k != "items"},
        "vozd_scheduler": vozd_scheduler.state(),
    }
