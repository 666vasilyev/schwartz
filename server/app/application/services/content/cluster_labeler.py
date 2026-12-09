"""
LLM-разметка сюжетных кластеров: заголовок, краткое содержание, динамические темы.

Динамические темы: модель сама подбирает 1–4 коротких ярлыка для сюжета
(а не выбирает из фиксированного списка). Так покрываем редкие темы и не
поддерживаем таксономию вручную.

Запускается отдельно от инкрементальной кластеризации: после того как кластер
"созрел" (например, ≥ N постов) или давно не обновлялся.
"""
from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.services.content.llm_summarizer import (
    fallback_title_from_text,
    is_generic_title,
    summarize_post_texts,
)
from app.infrastructure.db.orm.models import StoryCluster
from app.infrastructure.db.orm.session import AsyncSessionLocal
from app.infrastructure.repositories import (
    get_cluster_by_id,
    list_cluster_post_texts,
    update_cluster_labels,
)
from app.utils.logger import get_logger

logger = get_logger(__name__)

_MAX_POSTS_FOR_LABELING = 5


async def label_cluster(db: AsyncSession, cluster_id: int) -> bool:
    """
    Сгенерировать/обновить title, summary, topics для одного кластера.
    Возвращает True при успехе. Сам LLM-вызов и разбор ответа — см.
    llm_summarizer.summarize_post_texts (общий с саммари по произвольной
    выборке постов, см. use_case/posts/summarize.py).
    """
    cluster = await get_cluster_by_id(db, cluster_id)
    if cluster is None:
        return False

    texts = await list_cluster_post_texts(
        db, cluster_id, limit=_MAX_POSTS_FOR_LABELING
    )
    if not texts:
        return False

    try:
        title, summary, topics = await summarize_post_texts(texts, max_tokens=800)
    except Exception as exc:
        logger.warning(
            "cluster_labeling_failed",
            cluster_id=cluster_id,
            error=str(exc),
        )
        return False

    # Модель всё равно может выдать «Обзор актуальных новостей» — тогда берём
    # заголовок самого типичного поста, а не показываем отписку в трендах.
    if is_generic_title(title):
        logger.warning("cluster_generic_title_replaced", cluster_id=cluster_id, title=title)
        title = fallback_title_from_text(texts[0]) or title

    await update_cluster_labels(
        db,
        cluster_id=cluster_id,
        title=title,
        summary=summary,
        topics=topics or None,
    )

    logger.info(
        "cluster_labeled",
        cluster_id=cluster_id,
        title=title,
        topics=topics,
    )
    return True


async def _label_cluster_isolated(cluster_id: int) -> bool:
    """
    Разметка одного кластера в собственной сессии/транзакции — так каждый вызов
    коммитится независимо и ошибка одного кластера не откатывает остальные.
    """
    async with AsyncSessionLocal() as session:
        try:
            ok = await label_cluster(session, cluster_id)
            await session.commit()
            return ok
        except Exception as exc:
            await session.rollback()
            logger.warning(
                "cluster_labeling_isolated_failed",
                cluster_id=cluster_id,
                error=str(exc),
            )
            return False


async def ensure_labels_for_clusters(cluster_ids: Sequence[int]) -> None:
    """
    Лениво доразмечает через LLM переданные кластеры последовательно, один за
    другим, каждый — в своей сессии. Ошибки отдельных кластеров не прерывают
    остальные (см. _label_cluster_isolated — сам гасит исключения).

    Раньше запускалось параллельно (до 8 одновременных LLM-вызовов) ради
    скорости, но на практике это било по и без того нестабильному LLM-провайдеру
    (частые ConnectTimeout/502 под всплеском одновременных соединений) — убрали
    параллелизм в пользу предсказуемости и меньшей нагрузки на провайдера.
    """
    ids = list(dict.fromkeys(int(cid) for cid in cluster_ids))  # dedupe, сохраняем порядок
    if not ids:
        return

    for cid in ids:
        await _label_cluster_isolated(cid)


async def label_missing_in_rows(
    db: AsyncSession,
    rows: Sequence[tuple[StoryCluster, int, int]],
) -> None:
    """
    Хелпер для trending-эндпоинтов: находит среди строк (cluster, posts_in_window,
    sources_in_window) кластеры без title, доразмечает их по очереди в изолированных
    сессиях, затем обновляет переданные ORM-объекты в сессии текущего запроса
    (db.refresh), чтобы в ответ ушли свежие title/summary/topics.
    """
    unlabeled = [cluster for cluster, _, _ in rows if cluster.title is None]
    if not unlabeled:
        return
    await ensure_labels_for_clusters([int(c.id) for c in unlabeled])
    for cluster in unlabeled:
        await db.refresh(cluster)
