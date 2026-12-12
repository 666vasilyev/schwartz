"""POST /api/v1/complaints/regulator-report — отчёт по связке новостей (сюжету).

Первоисточник — источник самого раннего поста сюжета (list_first_sources). LLM по постам сюжета
формирует отчёт; он уходит на оба адреса первоисточника (moderation_email → предотвращение,
local_authority_email → купирование), а копия — на decision_center_email категорий первоисточника.
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.services.complaints.documents import (
    Document,
    RecipientRole,
    ReportPostRef,
    build_regulator_report,
    regulator_lines,
    source_contact_lines,
)
from app.core.config import get_settings
from app.infrastructure.clients.llm import ask_llm_json
from app.infrastructure.prompts import load_prompt
from app.infrastructure.repositories import (
    get_cluster_by_id,
    get_source_by_id,
    list_first_sources,
    list_posts_in_cluster,
    list_posts_with_source_by_ids,
)
from app.presentation.schemas.complaint import DispatchResponse, RegulatorReportRequest
from app.use_case.complaints import dispatch
from app.use_case.posts.get_all import _build_post_url

_MAX_CHARS_PER_POST = 800


def _build_prompt(
    *,
    first_source_name: str | None,
    first_published_at: datetime | None,
    direction_title: str | None,
    cluster_title: str | None,
    cluster_summary: str | None,
    blocks: list[str],
) -> str:
    head = [f"Первоисточник: {first_source_name or 'не определён'}"]
    if first_published_at:
        head.append(f"Дата первой публикации: {first_published_at:%d.%m.%Y %H:%M}")
    if direction_title:
        head.append(f"Выявленное направление: {direction_title}")
    if cluster_title:
        head.append(f"Рабочий заголовок сюжета: {cluster_title}")
    if cluster_summary:
        head.append(f"Рабочее описание сюжета: {cluster_summary}")
    return "\n".join(head) + "\n\n" + "\n\n".join(blocks)


def _parse_report(result: object) -> tuple[str, str, str | None, list[str]]:
    if not isinstance(result, dict):
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="LLM вернула неразбираемый отчёт")
    title = str(result.get("title") or "").strip()[:200]
    summary = str(result.get("summary") or "").strip()
    if not summary:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="LLM не вернула текст отчёта")
    assessment = str(result.get("assessment") or "").strip() or None
    raw = result.get("recommendations")
    recommendations = [str(r).strip() for r in raw if str(r).strip()][:5] if isinstance(raw, list) else []
    return title or "Отчёт по связке новостей", summary, assessment, recommendations


async def execute(db: AsyncSession, body: RegulatorReportRequest, *, user_id: int | None) -> DispatchResponse:
    settings = get_settings()
    direction = dispatch.require_direction(body.direction) if body.direction else None
    dry_run = dispatch.resolve_dry_run(body.dry_run)
    dispatch.ensure_mail_ready(dry_run)

    cluster = await get_cluster_by_id(db, body.cluster_id)
    if cluster is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Cluster id={body.cluster_id} not found")

    first = (await list_first_sources(db, [cluster.id])).get(cluster.id)
    if first is None or first[0] is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Не удалось определить первоисточник сюжета"
        )
    first_source_id, first_source_name, first_published_at = first
    source = await get_source_by_id(db, first_source_id)
    if source is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Первоисточник сюжета удалён"
        )

    # Получатели: оба адреса первоисточника + копии центрам принятия решений его категорий
    recipients: list[tuple[RecipientRole, str]] = []
    if source.moderation_email:
        recipients.append((RecipientRole.MODERATION, source.moderation_email))
    if source.local_authority_email:
        recipients.append((RecipientRole.LOCAL_AUTHORITY, source.local_authority_email))
    if not recipients:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"У первоисточника id={source.id} не указаны ни адрес модерации, ни адрес органа местной власти",
        )
    seen = {email for _, email in recipients}
    center_emails = sorted(
        {c.decision_center_email for c in source.categories if c.decision_center_email} - seen
    )

    posts = await list_posts_in_cluster(db, cluster.id, limit=settings.regulator_report_max_posts)
    post_ids = [p.id for p in posts]
    rows = {p.id: (p, st, sn, su) for p, st, sn, su in await list_posts_with_source_by_ids(db, post_ids)}
    refs: list[ReportPostRef] = []
    blocks: list[str] = []
    for i, pid in enumerate(post_ids, 1):
        post, source_type, source_name, source_url = rows[pid]
        url = _build_post_url(post, source_type, source_url)
        refs.append(ReportPostRef(post_id=pid, source_name=source_name, published_at=post.published_at, url=url))
        text = (post.text or "").strip()
        if text:
            published = f"{post.published_at:%d.%m.%Y %H:%M}" if post.published_at else "дата не указана"
            blocks.append(f"[Пост {i} | {source_name or 'источник не указан'} | {published}]\n{text[:_MAX_CHARS_PER_POST]}")
    if not blocks:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="В сюжете нет текстов постов")

    prompt = _build_prompt(
        first_source_name=first_source_name or source.name,
        first_published_at=first_published_at,
        direction_title=direction.title if direction else None,
        cluster_title=cluster.title,
        cluster_summary=cluster.summary,
        blocks=blocks,
    )
    llm_result = await ask_llm_json(
        prompt,
        system=load_prompt("regulator_report_system"),
        max_tokens=900,
        provider=body.provider,
        model=body.model,
    )
    title, summary, assessment, recommendations = _parse_report(llm_result)

    document = build_regulator_report(
        cluster_id=cluster.id,
        direction_title=direction.title if direction else None,
        direction_code=direction.code if direction else None,
        title=title,
        summary=summary,
        assessment=assessment,
        recommendations=recommendations,
        first_source_name=first_source_name or source.name,
        first_source_url=source.url,
        first_published_at=first_published_at,
        posts_total=cluster.posts_count,
        posts=refs,
        created_at=datetime.now(tz=timezone.utc),
        source_contacts=source_contact_lines(source),
        regulators=regulator_lines(list(source.categories)),
    )

    results = []
    common = dict(
        kind="regulator_report",
        threat_type="cluster",
        threat_id=cluster.id,
        direction=direction.code if direction else None,
        source_id=source.id,
        dry_run=dry_run,
        user_id=user_id,
    )
    for role, email in recipients:
        results.append(await dispatch.deliver(db, role=role, email=email, document=document, **common))
    if center_emails:
        copy = Document(subject=f"Копия: {document.subject}", body=f"Копия для центра принятия решений.\n\n{document.body}")
        for email in center_emails:
            results.append(await dispatch.deliver(db, role=RecipientRole.DECISION_CENTER, email=email, document=copy, **common))

    await db.commit()
    failed = [r for r in results if r.status == dispatch.STATUS_FAILED]
    if len(failed) == len(results):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Не удалось отправить отчёт ни одному адресату (журнал: {[r.log_id for r in results]}): {failed[0].error}",
        )
    return DispatchResponse(
        kind="regulator_report",
        threat_type="cluster",
        threat_id=cluster.id,
        direction=direction.code if direction else None,
        dry_run=dry_run,
        subject=document.subject,
        body=document.body,
        results=results,
    )
