"""
POST /analyze/source/{source_id} — посты стены источника: LLM по каждому; средние Шварца в БД.
GET  /analyze/source/{source_id}/stored — последний сохранённый агрегат Шварца из БД.
"""
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.services.content import lemma_scorer
from app.application.services.content.lemma_llm_extractor import assign_weights_to_lemmas, extract_new_lemmas
from app.application.services.content.lemma_scorer import LemmaLang
from app.application.services.content.lemmatizer import lemmatize
from app.infrastructure.db.orm.models import User
from app.infrastructure.repositories.lemma_buffer import (
    clear_buffer,
    count_buffer_lemmas_for_weight_generation,
    list_buffer_entries,
    list_buffer_lemmas_for_weight_generation,
    remove_buffer_entries,
    set_buffer_weights,
    upsert_buffer_entry,
)
from app.infrastructure.repositories.post import get_post_by_id
from app.presentation.api.dependencies import get_current_user, get_session
from app.infrastructure.clients.llm import ask_llm
from app.presentation.schemas.analysis import (
    CategoriesLemmaCkmResponse,
    CategoriesOverviewResponse,
    CategoriesSchwartzTimeseriesResponse,
    CategoryLemmaByDayResponse,
    CategoryTopResponse,
    CategoryLangItem,
    LemmaAnalysisResult,
    LemmaAppendRequest,
    LemmaAppendResponse,
    LemmaBlacklistActionRequest,
    LemmaBlacklistActionResponse,
    LemmaBlacklistItem,
    LemmaBlacklistListResponse,
    LemmaCategoriesRequest,
    LemmaCategoryActionRequest,
    LemmaCategoryActionResponse,
    LemmaCategoryCount,
    LemmaCategoryCountsResponse,
    LemmaCategoryListResponse,
    LemmaExtractRequest,
    LemmaExtractResponse,
    LemmaListResponse,
    LemmaParameterCountsResponse,
    LemmaSourcesRequest,
    LemmaTextRequest,
    LemmaTrendCandidatesResponse,
    LemmaWeightsRequest,
    LemmaWeightsResponse,
    LLMChatRequest,
    LLMChatResponse,
    LLMOverrideRequest,
    NewLemmaItem,
    SourceAnalyzeResponse,
    SourceLemmaAnalysisResponse,
    SourceStoredSchwartzResponse,
    TimeGranularity,
)
from app.presentation.schemas.lemma_buffer import (
    LemmaBufferActionRequest,
    LemmaBufferActionResponse,
    LemmaBufferItem,
    LemmaBufferListResponse,
    LemmaBufferWeightsItem,
)
from app.use_case.analyze import get_stored as analyze_get_stored
from app.use_case.analyze import lemma as analyze_lemma
from app.application.services.cache.trend_cache import trend_cache
from app.use_case.analyze import lemma_categories as analyze_lemma_categories
from app.use_case.analyze import lemma_categories_by_day as analyze_lemma_categories_by_day
from app.use_case.analyze import lemma_categories_combined as analyze_lemma_categories_combined
from app.use_case.analyze import lemma_categories_overview as analyze_lemma_categories_overview
from app.use_case.analyze import lemma_category as analyze_lemma_category
from app.use_case.analyze import lemma_category_top as analyze_lemma_category_top
from app.use_case.analyze import lemma_category_by_day as analyze_lemma_category_by_day
from app.use_case.analyze import lemma_source as analyze_lemma_source
from app.use_case.analyze import lemma_trend_candidates as analyze_lemma_trend_candidates
from app.use_case.analyze import lemma_trend_weight as analyze_lemma_trend_weight
from app.use_case.analyze import lemma_weights as analyze_lemma_weights
from app.use_case.analyze import post as analyze_post

router = APIRouter(prefix="/analyze", tags=["Content Analysis"], dependencies=[Depends(get_current_user)])

# ── Общие Query-параметры (переиспользуются в нескольких ручках ниже, чтобы не
#    держать одинаковый Query(...)/описание в 7 и 5 местах соответственно) ──
_LANG_QUERY = Query(LemmaLang.ru, description="Язык словаря: ru_ofs, ru_un, ru_ch, usa, usa_un, usa_ch, frg")
_DATE_FROM_QUERY = Query(None, description="Начало диапазона (published_at >=)")
_DATE_TO_QUERY = Query(None, description="Конец диапазона (published_at <=)")


@router.get(
    "/lemma/counts",
    response_model=LemmaParameterCountsResponse,
    summary="Только количество лемм словаря по каждому из 10 параметров ЦКМ",
)
def get_lemma_counts(
    lang: LemmaLang = Query(LemmaLang.ru, description="Язык словаря: ru_ofs, ru_un, ru_ch, ru_merged, usa, usa_un, usa_ch, usa_merged, frg"),
) -> LemmaParameterCountsResponse:
    return LemmaParameterCountsResponse(lang=lang, counts=lemma_scorer.count_lemmas_by_parameter(lang))


@router.post(
    "/lemma",
    response_model=LemmaAnalysisResult,
    summary="Анализ текста по словарному методу",
)
def analyze_text_lemma(
    body: LemmaTextRequest,
    lang: LemmaLang = _LANG_QUERY,
) -> LemmaAnalysisResult:
    return analyze_lemma.execute(body.text, lang)


@router.get(
    "/lemma/post/{post_id}",
    response_model=LemmaAnalysisResult,
    summary="ЦКМ поста по словарному методу",
)
async def analyze_post_lemma(
    post_id: int,
    lang: LemmaLang = _LANG_QUERY,
    db: AsyncSession = Depends(get_session),
) -> LemmaAnalysisResult:
    post = await get_post_by_id(db, post_id)
    if post is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Пост не найден")
    if not post.text or not post.text.strip():
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Текст поста пуст")
    return analyze_lemma.execute(post.text, lang)


@router.post(
    "/lemma/source",
    response_model=list[SourceLemmaAnalysisResponse],
    summary="ЦКМ по списку источников (словарный метод, один результат на источник)",
)
async def analyze_source_lemma(
    body: LemmaSourcesRequest,
    lang: LemmaLang = _LANG_QUERY,
    limit: int | None = Query(None, ge=1, description="Последние N постов (по дате публикации)"),
    date_from: datetime | None = _DATE_FROM_QUERY,
    date_to: datetime | None = _DATE_TO_QUERY,
    db: AsyncSession = Depends(get_session),
) -> list[SourceLemmaAnalysisResponse]:
    return await analyze_lemma_source.execute(
        db, body.source_ids, lang=lang, limit=limit, date_from=date_from, date_to=date_to
    )


@router.post(
    "/lemma/categories",
    response_model=list[SourceLemmaAnalysisResponse],
    summary="ЦКМ по списку категорий (словарный метод, один результат на категорию)",
)
async def analyze_categories_lemma(
    body: LemmaCategoriesRequest,
    limit: int | None = Query(None, ge=1, description="Последние N постов на категорию (по дате публикации)"),
    date_from: datetime | None = _DATE_FROM_QUERY,
    date_to: datetime | None = _DATE_TO_QUERY,
    db: AsyncSession = Depends(get_session),
) -> list[SourceLemmaAnalysisResponse]:
    categories = [(item.category_name, item.lang) for item in body.categories]
    return await analyze_lemma_categories.execute(
        db, categories, limit=limit, date_from=date_from, date_to=date_to
    )


@router.post(
    "/lemma/categories/combined",
    response_model=CategoriesLemmaCkmResponse,
    summary=(
        "ЦКМ по объединённому результату нескольких категорий (один результат) с леммами по каждому "
        "параметру [DEPRECATED для связки тренды+ЦКМ — см. POST /lemma/categories/overview]"
    ),
)
async def analyze_categories_lemma_combined(
    body: LemmaCategoriesRequest,
    top_n_lemmas: int = Query(
        15, ge=1, le=100, description="Сколько лемм максимум показывать на параметр (по убыванию частоты)"
    ),
    limit: int | None = Query(
        None, ge=1, description="Последние N постов НА КАЖДУЮ категорию (по дате публикации)"
    ),
    date_from: datetime | None = _DATE_FROM_QUERY,
    date_to: datetime | None = _DATE_TO_QUERY,
    per_category: bool = Query(
        False,
        description="true — дополнительно вернуть by_category: топ лемм отдельно для каждой категории",
    ),
    db: AsyncSession = Depends(get_session),
) -> CategoriesLemmaCkmResponse:
    """
    Тело — как у /lemma/categories: список пар {category_name, lang}, у каждой
    категории свой язык словаря. В отличие от /lemma/categories (список
    результатов, по одному на категорию) здесь один комбинированный результат:
    все посты всех категорий (каждая — своим словарём) объединяются в единый
    агрегат с разбивкой по леммам на параметр.

    DEPRECATED для сценария "тренды + ЦКМ по одним и тем же категориям/периоду":
    раньше это требовало отдельного GET /clusters/trending рядом с этим
    запросом — теперь оба среза отдаёт один POST /lemma/categories/overview.
    Этот метод остаётся рабочим и актуальным, если нужна только ЦКМ без трендов.
    """
    categories = [(item.category_name, item.lang) for item in body.categories]
    return await analyze_lemma_categories_combined.execute(
        db,
        categories,
        top_n_lemmas=top_n_lemmas,
        limit=limit,
        date_from=date_from,
        date_to=date_to,
        per_category=per_category,
    )


@router.post(
    "/lemma/categories/overview",
    response_model=CategoriesOverviewResponse,
    summary="Тренды + комбинированная ЦКМ по категориям за период, одним запросом",
)
async def lemma_categories_overview(
    body: LemmaCategoriesRequest,
    date_from: datetime = Query(..., description="Начало периода (включительно)"),
    date_to: datetime = Query(..., description="Конец периода (включительно)"),
    trending_limit: int = Query(20, ge=1, le=200, description="Максимум трендовых кластеров в ответе"),
    min_posts: int = Query(3, ge=1, description="Минимум постов в трендовом кластере за период"),
    top_n_lemmas: int = Query(
        15, ge=1, le=100, description="Сколько лемм максимум показывать на параметр ЦКМ (по убыванию частоты)"
    ),
    posts_limit: int | None = Query(
        None, ge=1, description="Последние N постов НА КАЖДУЮ категорию для ЦКМ (по дате публикации)"
    ),
    lemma_lang: LemmaLang = Query(
        LemmaLang.ru,
        description="Словарь для new_lemmas трендов (только чёрный список — сами леммы не скорятся): ru_ofs, ru_un, ru_ch, usa, usa_un, usa_ch, frg",
    ),
    lemma_top_n: int = Query(
        10, ge=0, le=50, description="Сколько самых частых лемм на трендовый кластер отдавать в new_lemmas (0 — не считать)"
    ),
    per_category: bool = Query(
        False,
        description=(
            "true — дополнительно вернуть by_category: для КАЖДОЙ категории из body отдельно "
            "тренды и ЦКМ с топом лемм (trending/ckm остаются объединёнными)"
        ),
    ),
    db: AsyncSession = Depends(get_session),
) -> CategoriesOverviewResponse:
    """
    Объединяет то, что раньше требовало двух запросов с одинаковыми фильтрами
    по категориям и периоду:
      - тренды за [date_from; date_to] по объединённому множеству категорий из
        body (как ретроспективный GET /clusters/trending?as_of=...&category_names=...);
      - комбинированную ЦКМ по тем же категориям и периоду, у каждой свой язык
        словаря (как POST /lemma/categories/combined).

    Тело — список пар {category_name, lang}, как у /lemma/categories/combined:
    можно передать сразу несколько категорий за один вызов вместо отдельного
    запроса на каждую. Для тренда важны только имена категорий (объединение);
    lang каждой категории используется только для расчёта её вклада в ЦКМ.
    """
    categories = [(item.category_name, item.lang) for item in body.categories]
    return await analyze_lemma_categories_overview.execute(
        db,
        categories,
        date_from=date_from,
        date_to=date_to,
        trending_limit=trending_limit,
        min_posts=min_posts,
        top_n_lemmas=top_n_lemmas,
        posts_limit=posts_limit,
        lemma_lang=lemma_lang,
        lemma_top_n=lemma_top_n,
        per_category=per_category,
    )


@router.post(
    "/lemma/categories/granularity/{granularity}",
    response_model=CategoriesSchwartzTimeseriesResponse,
    summary="Временны́е ряды ЦКМ по нескольким категориям: data[параметр][категория] = [значения по периодам]",
)
async def analyze_categories_lemma_by_day(
    granularity: TimeGranularity,
    body: LemmaCategoriesRequest,
    date_from: datetime = Query(..., description="Начало диапазона (включительно), принимает дату или datetime"),
    date_to: datetime = Query(..., description="Конец диапазона (включительно), принимает дату или datetime"),
    db: AsyncSession = Depends(get_session),
) -> CategoriesSchwartzTimeseriesResponse:
    df = date_from.date() if isinstance(date_from, datetime) else date_from
    dt_ = date_to.date() if isinstance(date_to, datetime) else date_to
    if dt_ < df:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="date_to не может быть раньше date_from",
        )
    categories = [(item.category_name, item.lang) for item in body.categories]
    return await analyze_lemma_categories_by_day.execute(
        db, categories, date_from=df, date_to=dt_, granularity=granularity
    )


@router.get(
    "/lemma/category/{category_name}",
    response_model=SourceLemmaAnalysisResponse,
    summary="ЦКМ категории источников по словарному методу (агрегат по постам)",
)
async def analyze_category_lemma(
    category_name: str,
    lang: LemmaLang = _LANG_QUERY,
    limit: int | None = Query(None, ge=1, description="Последние N постов (по дате публикации)"),
    date_from: datetime | None = _DATE_FROM_QUERY,
    date_to: datetime | None = _DATE_TO_QUERY,
    db: AsyncSession = Depends(get_session),
) -> SourceLemmaAnalysisResponse:
    return await analyze_lemma_category.execute(
        db, category_name, lang=lang, limit=limit, date_from=date_from, date_to=date_to
    )


@router.get(
    "/lemma/category/{category_name}/top",
    response_model=CategoryTopResponse,
    summary="Топ категорий лемм и параметров ЦКМ для одной категории источников (напр. «Федеральные СМИ»)",
)
async def analyze_category_lemma_top(
    category_name: str,
    lang: LemmaLang = _LANG_QUERY,
    top_n: int = Query(10, ge=1, le=100, description="Сколько категорий лемм / параметров ЦКМ вернуть"),
    top_n_lemmas: int = Query(10, ge=1, le=100, description="Сколько лемм показать у каждого параметра ЦКМ"),
    limit: int | None = Query(None, ge=1, description="Последние N постов категории (по дате публикации)"),
    date_from: datetime | None = _DATE_FROM_QUERY,
    date_to: datetime | None = _DATE_TO_QUERY,
    db: AsyncSession = Depends(get_session),
) -> CategoryTopResponse:
    return await analyze_lemma_category_top.execute(
        db, category_name, lang=lang, top_n=top_n, top_n_lemmas=top_n_lemmas,
        limit=limit, date_from=date_from, date_to=date_to,
    )


@router.get(
    "/lemma/category/{category_name}/granularity/{granularity}",
    response_model=CategoryLemmaByDayResponse,
    summary="ЦКМ категории по словарному методу, в разбивке по периодам (день / неделя / месяц)",
)
async def analyze_category_lemma_by_day(
    category_name: str,
    granularity: TimeGranularity,
    lang: LemmaLang = _LANG_QUERY,
    limit: int | None = Query(None, ge=1, description="Последние N постов категории (по дате публикации)"),
    date_from: datetime | None = _DATE_FROM_QUERY,
    date_to: datetime | None = _DATE_TO_QUERY,
    db: AsyncSession = Depends(get_session),
) -> CategoryLemmaByDayResponse:
    return await analyze_lemma_category_by_day.execute(
        db, category_name, lang=lang, granularity=granularity,
        limit=limit, date_from=date_from, date_to=date_to,
    )


@router.post(
    "/lemma/extract",
    response_model=LemmaExtractResponse,
    summary="LLM предлагает до 10 новых лемм для словаря по тексту (ничего не сохраняет)",
)
async def extract_lemma_candidates(
    body: LemmaExtractRequest,
    lang: LemmaLang = Query(
        LemmaLang.ru, description="Словарь, с которым сверяем дубли: ru_ofs, ru_un, ru_ch, usa, usa_un, usa_ch, frg"
    ),
) -> LemmaExtractResponse:
    """
    Прогоняет текст через словарный метод (чтобы узнать, какие леммы `lang` уже
    встретились), затем просит LLM подобрать новые, не повторяющиеся леммы по тем
    же 10 измерениям ЦКМ. Каждая предложенная лемма приводится к начальной форме
    (см. lemmatizer/) перед показом — чтобы результат уже был в каноническом виде.
    Результат — превью для ручной проверки; чтобы сохранить леммы в CSV, передайте
    `new_lemmas` из ответа в `/analyze/lemma/append`.
    """
    new_lemmas, matched = await extract_new_lemmas(
        body.text, lang, count=body.count, provider=body.provider, model=body.model
    )
    for item in new_lemmas:
        item["lemma"] = lemmatize(item["lemma"], lang)
    return LemmaExtractResponse(
        lang=lang,
        already_matched=matched,
        lemmas=[NewLemmaItem(**item) for item in new_lemmas],
    )


def _append_lemmas_to_csv(
    body: LemmaAppendRequest, lang: LemmaLang, *, overwrite_existing: bool = True
) -> LemmaAppendResponse:
    """
    Общая логика для /lemma/append — upsert (или skip-if-exists) в CSV-словарь.
    Перед записью каждая лемма приводится к начальной форме (см.
    app/application/services/content/lemmatizer/) — иначе в словаре могли бы
    накапливаться разные словоформы одного и того же понятия.
    """
    items = []
    for item in body.lemmas:
        data = item.model_dump()
        data["lemma"] = lemmatize(data["lemma"], lang)
        items.append(data)
    try:
        added, updated, skipped, already_in_dict = lemma_scorer.append_lemmas(
            lang, items, overwrite_existing=overwrite_existing
        )
    except lemma_scorer.MergedLangNotWritableError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except lemma_scorer.FrozenLangNotWritableError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    return LemmaAppendResponse(
        lang=lang,
        added=added,
        updated=updated,
        skipped_duplicates=skipped,
        already_in_dictionary=already_in_dict,
    )


@router.post(
    "/lemma/append",
    response_model=LemmaAppendResponse,
    summary="Добавить новые / обновить существующие леммы в CSV-словаре (и вычистить их из буфера пользователя)",
)
async def append_lemma_candidates(
    body: LemmaAppendRequest,
    lang: LemmaLang = Query(
        ...,
        description=(
            "Словарь для записи: ru_ofs, ru_un, ru_ch, ru_merged, usa, usa_un, usa_ch, "
            "usa_merged, frg — ru_ofs/ru_un/usa/usa_un/frg заморожены (403, см. FrozenLangNotWritableError), "
            "остальные (включая ru_merged/usa_merged — у них теперь свой CSV, не вычисляемые) пишутся как обычно"
        ),
    ),
    overwrite_existing: bool = Query(
        True,
        description=(
            "true (по умолчанию, обратная совместимость) — лемма, уже существующая в словаре, "
            "перезаписывается новыми весами. false — существующие леммы не трогаются, "
            "попадают в already_in_dictionary ответа и не перезаписываются."
        ),
    ),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> LemmaAppendResponse:
    """
    После записи в CSV-словарь автоматически убирает из буфера текущего
    пользователя (см. POST/GET /lemma/buffer) все леммы, переданные в этом
    запросе — неважно, добавлены ли они как новые, перезаписаны или пропущены
    как уже существующие: раз пользователь отправил лемму в append, она
    считается обработанной и больше не кандидат буфера.
    """
    result = _append_lemmas_to_csv(body, lang, overwrite_existing=overwrite_existing)
    lemma_keys = [k for k in (lemma_scorer.clean_lemma(item.lemma) for item in body.lemmas) if k]
    if lemma_keys:
        await remove_buffer_entries(db, user_id=current_user.id, lemmas=lemma_keys)
    return result


@router.get(
    "/lemma/csv",
    response_model=LemmaListResponse,
    summary="Просмотреть текущее содержимое CSV-словаря",
)
def list_lemma_csv(
    lang: LemmaLang = Query(
        ..., description="Словарь: ru_ofs, ru_un, ru_ch, ru_merged, usa, usa_un, usa_ch, usa_merged, frg"
    ),
    search: str | None = Query(None, description="Подстрока для фильтра по лемме (регистронезависимо)"),
    limit: int = Query(100, ge=1, le=1000, description="Сколько строк вернуть за один запрос"),
    offset: int = Query(0, ge=0, description="Сколько строк пропустить (пагинация)"),
) -> LemmaListResponse:
    rows, total = lemma_scorer.list_lemmas(lang, search=search, limit=limit, offset=offset)
    return LemmaListResponse(
        lang=lang,
        total=total,
        offset=offset,
        limit=limit,
        lemmas=[NewLemmaItem(**row) for row in rows],
    )


@router.get(
    "/lemma/categories",
    response_model=LemmaCategoryListResponse,
    summary="Категории лемм словаря — полный список уже существующих значений (для выбора при add)",
)
def list_lemma_categories(
    lang: LemmaLang = _LANG_QUERY,
    limit: int = Query(100, ge=1, le=500, description="Сколько категорий вернуть за один запрос"),
    offset: int = Query(0, ge=0, description="Сколько категорий пропустить (пагинация)"),
) -> LemmaCategoryListResponse:
    all_categories = lemma_scorer.list_categories(lang)
    page = all_categories[offset : offset + limit]
    return LemmaCategoryListResponse(
        lang=lang, total=len(all_categories), offset=offset, limit=limit, categories=page
    )


@router.post(
    "/lemma/categories/action",
    response_model=LemmaCategoryActionResponse,
    summary="Добавить/снять категорию у леммы (action=add|remove; категория обязана уже существовать в словаре)",
)
def lemma_category_action(
    body: LemmaCategoryActionRequest,
    lang: LemmaLang = Query(
        ..., description="Словарь: ru_ofs, ru_un, ru_ch, ru_merged, usa, usa_un, usa_ch, usa_merged, frg"
    ),
) -> LemmaCategoryActionResponse:
    """
    Единая ручка вместо раздельных /categories/add и /categories/remove — тот
    же паттерн, что и POST /lemma/blacklist и POST /sources/{id}/action.

    Пишет в тот же CSV-словарь, что и /lemma/append (через append_lemmas), и
    подчиняется тем же ограничениям: ru_ofs/ru_un/usa/usa_un/frg заморожены
    на уровне сервера (403); ru_merged/usa_merged — у них свой CSV (больше не
    вычисляемые на лету), пишутся как любой другой словарь. Категория, которой ещё нет ни у одной леммы
    словаря, отклоняется (422) — новые категории через эту ручку не
    создаются, только переиспользуются существующие (см. GET /lemma/categories).
    У одной леммы не может быть больше 10 категорий одновременно (422, если
    лимит уже исчерпан). Леммы, которой нет в словаре, — 404.
    """
    try:
        if body.action == "add":
            entry = lemma_scorer.add_lemma_category(lang, body.lemma, body.category)
        else:
            entry = lemma_scorer.remove_lemma_category(lang, body.lemma, body.category)
    except lemma_scorer.MergedLangNotWritableError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except lemma_scorer.FrozenLangNotWritableError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except lemma_scorer.UnknownLemmaCategoryError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except lemma_scorer.TooManyLemmaCategoriesError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except lemma_scorer.LemmaNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return LemmaCategoryActionResponse(
        lang=lang, action=body.action, lemma=entry["lemma"], category=entry["category"]
    )


@router.get(
    "/lemma/categories/counts",
    response_model=LemmaCategoryCountsResponse,
    summary="Подсчёт лемм по категориям — топ используемых категорий словаря",
)
def get_lemma_category_counts(
    lang: LemmaLang = _LANG_QUERY,
    limit: int = Query(10, ge=1, le=100, description="Сколько категорий вернуть — топ по убыванию количества лемм"),
) -> LemmaCategoryCountsResponse:
    counts = lemma_scorer.count_lemmas_by_category(lang)
    top = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:limit]
    return LemmaCategoryCountsResponse(
        lang=lang,
        total_categories=len(counts),
        counts=[LemmaCategoryCount(category=c, count=n) for c, n in top],
    )


@router.get(
    "/lemma/blacklist",
    response_model=LemmaBlacklistListResponse,
    summary="Просмотреть чёрный список лемм (общий на все языки)",
)
def get_lemma_blacklist(
    lang: LemmaLang | None = Query(
        None,
        description=(
            "DEPRECATED: список общий на все языки, параметр ничего не "
            "фильтрует — принимается только чтобы эхом вернуть его в ответе "
            "для старого фронта."
        ),
    ),
    word_lang: Literal["ru", "en", "de"] | None = Query(
        None,
        description=(
            "Фильтр по языку леммы — определяется эвристически по алфавиту "
            "символов (регуляркой, без словарей): кириллица → ru, немецкие "
            "спецсимволы äöüß → de, иначе латиница → en."
        ),
    ),
    search: str | None = Query(None, description="Подстрока для фильтра по лемме (регистронезависимо)"),
    skip: int = Query(0, ge=0, description="Пагинация: сколько лемм пропустить"),
    limit: int | None = Query(
        None, ge=1, le=1000,
        description="Пагинация: размер страницы. Не указан — вернуть весь список (как раньше).",
    ),
    sort: Literal["asc", "desc"] = Query("asc", description="Порядок по алфавиту"),
) -> LemmaBlacklistListResponse:
    matched = lemma_scorer.list_blacklist(search=search, word_lang=word_lang)
    if sort == "desc":
        matched = matched[::-1]
    total = len(matched)
    page = matched[skip : skip + limit] if limit else matched[skip:]

    # Счётчики по языкам для вкладок/фильтров — считаются по search, но без word_lang.
    counts: dict[str, int] = {"ru": 0, "en": 0, "de": 0, "other": 0}
    for lemma in lemma_scorer.list_blacklist(search=search):
        counts[lemma_scorer.detect_lemma_lang(lemma) or "other"] += 1

    return LemmaBlacklistListResponse(
        lang=lang,
        lemmas=page,
        items=[
            LemmaBlacklistItem(lemma=l, lang=lemma_scorer.detect_lemma_lang(l)) for l in page
        ],
        total=total,
        skip=skip,
        limit=limit,
        counts_by_lang=counts,
    )


@router.post(
    "/lemma/blacklist",
    response_model=LemmaBlacklistActionResponse,
    summary="Добавить/удалить леммы в чёрном списке (action=add|remove, общий на все языки) — исключаются из LLM-генерации и поиска трендов",
)
def lemma_blacklist_action(
    body: LemmaBlacklistActionRequest,
    lang: LemmaLang | None = Query(
        None,
        description=(
            "DEPRECATED: пишет в общий список независимо от значения, "
            "принимается только чтобы эхом вернуть его в ответе для старого "
            "фронта."
        ),
    ),
) -> LemmaBlacklistActionResponse:
    """
    Единая ручка вместо раздельных /blacklist/add и /blacklist/remove — тот же
    паттерн, что и POST /sources/{id}/action (SourceActionRequest.action).
    Список один общий на все языки словаря — `lang` больше ни на что не влияет.
    """
    if body.action == "add":
        added, already_present = lemma_scorer.add_to_blacklist(body.lemmas)
        trend_cache.invalidate()  # new_lemmas в кешированных трендах зависят от чёрного списка
        return LemmaBlacklistActionResponse(
            lang=lang, action=body.action, added=added, already_present=already_present,
        )
    removed = lemma_scorer.remove_from_blacklist(body.lemmas)
    trend_cache.invalidate()  # new_lemmas в кешированных трендах зависят от чёрного списка
    return LemmaBlacklistActionResponse(lang=lang, action=body.action, removed=removed)


@router.get(
    "/lemma/trend-candidates",
    response_model=LemmaTrendCandidatesResponse,
    summary="Эмпирические леммы: список частых в трендах за неделю(и) 3/4 (без LLM, только частоты)",
)
async def lemma_trend_candidates_endpoint(
    lang: LemmaLang = _LANG_QUERY,
    source_ids: list[int] = Query(default=[], description="Опционально: фильтр по источникам (union внутри списка)"),
    category_names: list[str] = Query(
        default=[], description="Опционально: фильтр по категориям источников (union внутри списка)"
    ),
    weeks: int = Query(4, ge=1, le=12, description="Сколько последних недель проверить"),
    min_weeks_match: int = Query(
        3, ge=1, description="Минимум недель из `weeks`, в которых лемма должна встретиться в топе"
    ),
    top_n_per_week: int = Query(30, ge=1, le=200, description="Сколько самых частых слов на неделю рассматривать"),
    min_posts: int = Query(3, ge=1, description="Минимум постов в трендовом кластере недели"),
    trending_limit: int = Query(20, ge=1, le=200, description="Максимум трендовых кластеров на неделю"),
    end_date: date | None = Query(None, description="Конец периода (по умолчанию — сегодня, UTC)"),
    db: AsyncSession = Depends(get_session),
) -> LemmaTrendCandidatesResponse:
    """
    Для каждой из последних `weeks` недель берутся трендовые кластеры этой
    недели (ретроспектива, окно 7 суток) и считается частота слов по всем их
    постам; лемма-кандидат ("эмпирическая" лемма) — та, что попала в
    top_n_per_week самых частых слов минимум в min_weeks_match неделях. Леммы
    из чёрного списка (/lemma/blacklist) исключаются из подсчёта.

    Только частотный список — без весов/категории и без обращения к LLM (lazy-load:
    веса для конкретной леммы запрашиваются отдельно через
    GET /lemma/trend-candidates/{lemma}/weights).
    """
    if min_weeks_match > weeks:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="min_weeks_match не может быть больше weeks",
        )
    return await analyze_lemma_trend_candidates.execute(
        db,
        lang=lang,
        source_ids=source_ids,
        category_names=category_names,
        weeks=weeks,
        min_weeks_match=min_weeks_match,
        top_n_per_week=top_n_per_week,
        min_posts=min_posts,
        trending_limit=trending_limit,
        end_date=end_date,
    )


@router.get(
    "/lemma/trend-candidates/{lemma}/weights",
    response_model=NewLemmaItem,
    summary="[DEPRECATED, см. POST /lemma/weights] Веса ЦКМ и категория для одной леммы",
    deprecated=True,
)
async def lemma_trend_candidate_weights(
    lemma: str,
    lang: LemmaLang = _LANG_QUERY,
    provider: str | None = Query(None, description="Провайдер LLM. По умолчанию — активный."),
    model: str | None = Query(None, description="Модель LLM. По умолчанию — активная."),
) -> NewLemmaItem:
    """
    DEPRECATED — используйте POST /lemma/weights с lemmas=[эта_лемма] (та же
    логика, но универсальная — принимает список лемм из любого источника, не
    только из /lemma/trend-candidates). Оставлена рабочей для обратной
    совместимости, новых вызовов на неё заводить не нужно.
    """
    return await analyze_lemma_trend_weight.execute(lemma, lang, provider=provider, model=model)


@router.post(
    "/lemma/weights",
    response_model=LemmaWeightsResponse,
    summary="Веса ЦКМ и категория для списка лемм (универсально — буфер, тренды, что угодно ещё)",
)
async def lemma_weights(body: LemmaWeightsRequest) -> LemmaWeightsResponse:
    """
    Один вызов LLM на каждую лемму из `lemmas` (последовательно — см.
    assign_weights_to_lemmas), веса по 10 направлениям ЦКМ + категория.
    Леммы могут быть откуда угодно — из буфера выделений, из
    /lemma/trend-candidates, введены вручную на фронте — ручка не привязана
    к конкретному источнику. Для расчёта одной леммы — просто список из
    одного элемента (замена deprecated GET /lemma/trend-candidates/{lemma}/weights).

    Результат в `results` — в формате /lemma/append (lemma, weights,
    category), можно передать туда как есть. Леммы, для которых LLM не дала
    разбираемый ответ, — в `failed` (не включены в results, можно повторить
    тем же вызовом).
    """
    return await analyze_lemma_weights.execute(
        body.lemmas, body.lang, provider=body.provider, model=body.model
    )


@router.post(
    "/lemma/buffer",
    response_model=LemmaBufferActionResponse,
    summary="Буфер лемм: добавить фрагменты / сохранить веса / сгенерировать веса пачкой / удалить / очистить (action=add|set_weights|generate_weights|remove|clear)",
)
async def lemma_buffer_action(
    body: LemmaBufferActionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> LemmaBufferActionResponse:
    """
    Буфер персональный — привязан к текущему пользователю (см. Authorization).

    action=add — фронт вызывает при каждом выделении текста (слово/
    словосочетание где угодно: пост, тренд и т.д.). Повторное выделение уже
    сохранённой леммы не создаёт дубль и не двигает её место в буфере (порядок
    — по первому выделению, см. GET).

    action=set_weights — сохранить веса/категорию для лемм, уже находящихся в
    буфере: либо результат LLM-генерации (уже существующий
    GET /lemma/trend-candidates/{lemma}/weights — эндпоинт общий, лемма не
    обязана быть именно из трендов), либо введённые вручную на фронте
    значения. Леммы, которых нет в буфере, попадают в not_found и
    пропускаются. После сохранения GET /lemma/buffer вернёт эту лемму уже в
    формате /lemma/append (lemma, weights, category).

    action=remove/clear — как раньше.

    action=generate_weights — то же, что несколько раз подряд вызвать
    GET /lemma/trend-candidates/{lemma}/weights для лемм буфера, но одним
    запросом и сразу с сохранением. По умолчанию берёт только леммы без
    весов (не трогает уже размеченные — overwrite=True пересчитывает всех).
    LLM-вызовы последовательные (по одному на лемму), поэтому обрабатывается
    не больше `limit` лемм за раз — remaining в ответе показывает, сколько
    ещё осталось (вызывать снова, пока не станет 0). Леммы, для которых LLM
    не дала разбираемый ответ, попадают в failed и НЕ сохраняются (weights
    остаются NULL — можно повторить тем же вызовом).
    """
    if body.action == "add":
        added = 0
        updated = 0
        for item in body.items:
            key = lemma_scorer.clean_lemma(item.text)
            if not key:
                continue
            _entry, is_new = await upsert_buffer_entry(
                db,
                user_id=current_user.id,
                lemma=key,
                raw_text=item.text.strip(),
                source_post_id=item.source_post_id,
                source_cluster_id=item.source_cluster_id,
            )
            if is_new:
                added += 1
            else:
                updated += 1
        return LemmaBufferActionResponse(action=body.action, added=added, updated=updated)

    if body.action == "set_weights":
        updated = 0
        not_found: list[str] = []
        for item in body.weights_items:
            key = lemma_scorer.clean_lemma(item.lemma)
            if not key:
                continue
            ok = await set_buffer_weights(
                db,
                user_id=current_user.id,
                lemma=key,
                weights=item.weights,
                category=lemma_scorer.join_categories(item.category),
            )
            if ok:
                updated += 1
            else:
                not_found.append(item.lemma)
        return LemmaBufferActionResponse(action=body.action, updated=updated, not_found=not_found)

    if body.action == "generate_weights":
        if body.lang is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="lang обязателен при action=generate_weights",
            )
        only_missing = not body.overwrite
        total_pending = await count_buffer_lemmas_for_weight_generation(
            db, user_id=current_user.id, only_missing=only_missing
        )
        entries = await list_buffer_lemmas_for_weight_generation(
            db, user_id=current_user.id, only_missing=only_missing, limit=body.limit
        )
        results = await assign_weights_to_lemmas(
            [e.lemma for e in entries], body.lang, provider=body.provider, model=body.model
        )
        generated: list[LemmaBufferWeightsItem] = []
        failed: list[str] = []
        for item in results:
            if not item["category"]:
                # LLM не вернула разбираемый ответ (см. docstring assign_weights_to_lemmas) —
                # weights в буфере остаются NULL, лемма попадёт в следующий вызов снова.
                failed.append(item["lemma"])
                continue
            await set_buffer_weights(
                db,
                user_id=current_user.id,
                lemma=item["lemma"],
                weights=item["weights"],
                category=item["category"],
            )
            generated.append(
                LemmaBufferWeightsItem(
                    lemma=item["lemma"], weights=item["weights"], category=item["category"]
                )
            )
        return LemmaBufferActionResponse(
            action=body.action,
            updated=len(generated),
            failed=failed,
            generated=generated,
            remaining=max(0, total_pending - len(entries)),
        )

    if body.action == "remove":
        keys = [k for k in (lemma_scorer.clean_lemma(x) for x in body.lemmas) if k]
        removed = await remove_buffer_entries(db, user_id=current_user.id, lemmas=keys)
        return LemmaBufferActionResponse(action=body.action, removed=removed)

    removed = await clear_buffer(db, user_id=current_user.id)
    return LemmaBufferActionResponse(action=body.action, removed=removed)


@router.get(
    "/lemma/buffer",
    response_model=LemmaBufferListResponse,
    summary="Буфер лемм текущего пользователя — кандидаты для /lemma/append из выделений на фронте",
)
async def get_lemma_buffer(
    lang: LemmaLang = _LANG_QUERY,
    search: str | None = Query(None, description="Подстрока для фильтра по лемме"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> LemmaBufferListResponse:
    """
    Отсортировано по first_seen_at (первая выделенная лемма — первая в
    списке). in_dictionary считается относительно словаря `lang` — сам буфер
    языка не хранит (лемма может пригодиться сразу для нескольких словарей).
    in_blacklist — общий чёрный список, от `lang` не зависит. Когда у элемента
    заполнены weights/category (см. action=set_weights) — он уже в формате
    /lemma/append.
    """
    rows, total = await list_buffer_entries(
        db, user_id=current_user.id, search=search, limit=limit, offset=offset
    )
    known = lemma_scorer.existing_lemmas(lang)
    items = [
        LemmaBufferItem(
            lemma=row.lemma,
            weights=row.weights,
            category=row.category,
            raw_text=row.raw_text,
            first_seen_at=row.first_seen_at,
            last_seen_at=row.last_seen_at,
            source_post_id=row.source_post_id,
            source_cluster_id=row.source_cluster_id,
            in_dictionary=row.lemma in known,
            in_blacklist=lemma_scorer.is_blacklisted(row.lemma),
        )
        for row in rows
    ]
    return LemmaBufferListResponse(lang=lang, total=total, offset=offset, limit=limit, items=items)


@router.post(
    "/llm/ask",
    response_model=LLMChatResponse,
    summary="Отправить произвольный текст в LLM и получить ответ",
)
async def llm_ask(body: LLMChatRequest) -> LLMChatResponse:
    text = await ask_llm(
        body.text,
        provider=body.provider,
        model=body.model,
    )
    return LLMChatResponse(text=text)


@router.get(
    "/llm/{source_id}/stored",
    response_model=SourceStoredSchwartzResponse,
    summary="Сохранённый анализ Шварца по источнику (только чтение из БД)",
)
async def get_stored_source_schwartz(
    source_id: int,
    db: AsyncSession = Depends(get_session),
) -> SourceStoredSchwartzResponse:
    return await analyze_get_stored.execute(db, source_id)


@router.post(
    "/llm/{source_id}",
    response_model=SourceAnalyzeResponse,
    summary="Проанализировать посты источника (агрегат Шварца сохраняется в БД)",
)
async def analyze_source(
    source_id: int,
    limit: int | None = Query(
        None,
        ge=1,
        le=2000,
        description="Ограничить число постов в порядке id (сначала старые)",
    ),
    body: LLMOverrideRequest = Body(default_factory=LLMOverrideRequest),
    db: AsyncSession = Depends(get_session),
) -> SourceAnalyzeResponse:
    """
    VK: посты с `posts.owner_id == sources.vk_owner_id`. RSS: посты с `posts.source_id`.
    Для каждого с непустым текстом — LLM (деструктивность + Шварц). Средние записываются
    в `source_schwartz_analysis` (одна строка на источник, перезапись при каждом вызове).

    Тело запроса опционально. Передайте `provider` и/или `model` чтобы переопределить
    активный LLM для этого конкретного вызова.
    """
    return await analyze_post.execute(
        db, source_id, limit=limit, provider=body.provider, model=body.model
    )
