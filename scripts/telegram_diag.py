"""Диагностика сбора Telegram-источников.

Запуск (из корня проекта):
    docker compose cp scripts/telegram_diag.py server:/tmp/telegram_diag.py
    docker compose exec server python /tmp/telegram_diag.py          # только чтение
    docker compose exec server python /tmp/telegram_diag.py --fix    # + вернуть источники на сбор
    docker compose exec server python /tmp/telegram_diag.py --fix-active  # + закрыть ВСЕ активные telegram-задачи (освободить слоты)

--fix для telegram-источников со статусом active/error: status=active, error_count=0,
error_message=NULL, next_fetch_at=now(); зависшие задачи (running/queued дольше 30 мин)
помечаются failed. Источники paused/disabled/blocked не трогаются (их выключили намеренно).
"""
from __future__ import annotations

import asyncio
import sys

from sqlalchemy import text

sys.path.insert(0, "/app/server")

from app.core.config import get_settings  # noqa: E402
from app.infrastructure.db.orm.session import AsyncSessionLocal  # noqa: E402
from app.infrastructure.repositories.telegram_session import get_active_session  # noqa: E402
from app.infrastructure.telegram.client import check_session  # noqa: E402


async def main(fix: bool, fix_active: bool = False) -> None:
    settings = get_settings()
    print(f"PROXY: {settings.proxy or '(не задан)'}")

    async with AsyncSessionLocal() as db:
        print("\n=== 1. Telegram-сессии в БД")
        rows = (await db.execute(text(
            "SELECT id, phone, api_id, is_active, updated_at FROM telegram_sessions ORDER BY id"
        ))).all()
        if not rows:
            print("СЕССИЙ НЕТ -> сбор невозможен (POST /api/v1/telegram/sessions)")
        for r in rows:
            print(f"  id={r.id} phone={r.phone} api_id={r.api_id} active={r.is_active} updated={r.updated_at}")

        session = await get_active_session(db)
        if session is None:
            print("Активной сессии нет (is_active=true) -> каждая задача падает с 422")
        else:
            print(f"Проверка активной сессии id={session.id} (живое подключение к Telegram)...")
            try:
                res = await asyncio.wait_for(check_session(session), timeout=60)
            except Exception as exc:  # noqa: BLE001
                res = {"valid": False, "reason": f"{type(exc).__name__}: {exc}"}
            print("  результат:", res)

        print("\n=== 2. Telegram-источники по статусам")
        for r in (await db.execute(text(
            "SELECT status, count(*) c, min(next_fetch_at) min_next, max(last_success_at) last_ok "
            "FROM sources WHERE source_type='telegram' AND deleted_at IS NULL GROUP BY status ORDER BY c DESC"
        ))).all():
            print(f"  {r.status:10} шт={r.c:4} ближайший next_fetch_at={r.min_next} последний успех={r.last_ok}")

        print("\n=== 3. Частые ошибки источников (error_message)")
        for r in (await db.execute(text(
            "SELECT left(error_message, 160) msg, count(*) c FROM sources "
            "WHERE source_type='telegram' AND deleted_at IS NULL AND error_message IS NOT NULL "
            "GROUP BY 1 ORDER BY c DESC LIMIT 8"
        ))).all():
            print(f"  [{r.c}] {r.msg}")

        print("\n=== 4. Последние задачи сбора telegram (по статусам, за 3 суток)")
        for r in (await db.execute(text(
            "SELECT j.status, count(*) c, max(j.created_at) last_at FROM collection_jobs j "
            "JOIN sources s ON s.id=j.source_id WHERE s.source_type='telegram' "
            "AND j.created_at > now() - interval '3 days' GROUP BY j.status ORDER BY c DESC"
        ))).all():
            print(f"  {r.status:10} шт={r.c:4} последняя={r.last_at}")
        print("  Ошибки задач:")
        for r in (await db.execute(text(
            "SELECT left(j.error_message, 160) msg, count(*) c FROM collection_jobs j "
            "JOIN sources s ON s.id=j.source_id WHERE s.source_type='telegram' "
            "AND j.created_at > now() - interval '3 days' AND j.error_message IS NOT NULL "
            "GROUP BY 1 ORDER BY c DESC LIMIT 8"
        ))).all():
            print(f"   [{r.c}] {r.msg}")

        print("\n=== 5. Зависшие задачи (running/queued/created > 30 мин)")
        stuck = (await db.execute(text(
            "SELECT count(*) FROM collection_jobs j JOIN sources s ON s.id=j.source_id "
            "WHERE s.source_type='telegram' AND j.status IN ('running','queued','created') "
            "AND coalesce(j.started_at, j.created_at) < now() - interval '30 minutes'"
        ))).scalar_one()
        print(f"  зависших: {stuck}")
        for r in (await db.execute(text(
            "SELECT j.id, j.source_id, j.status, j.retry_count, j.created_at, j.started_at, j.next_retry_at, "
            "left(coalesce(j.error_message,''), 80) err FROM collection_jobs j JOIN sources s ON s.id=j.source_id "
            "WHERE s.source_type='telegram' AND j.status IN ('running','queued','created') ORDER BY j.created_at LIMIT 10"
        ))).all():
            print(f"   job={r.id} src={r.source_id} {r.status} retry={r.retry_count} created={r.created_at} "
                  f"started={r.started_at} next_retry={r.next_retry_at} err={r.err!r}")
        print("  Правила расписания для telegram:")
        for r in (await db.execute(text(
            "SELECT id, rule_type, platform, is_enabled, max_jobs_per_hour, max_concurrent_jobs FROM schedule_rules "
            "WHERE rule_type='platform' AND platform='telegram' ORDER BY id"
        ))).all():
            print(f"   rule={r.id} {r.platform} enabled={r.is_enabled} jobs/h={r.max_jobs_per_hour} concurrent={r.max_concurrent_jobs}")

        print("\n=== 6. ВСЕ активные telegram-задачи (любого возраста) — именно они занимают слоты платформы")
        act = (await db.execute(text(
            "SELECT j.status, count(*) c FROM collection_jobs j JOIN sources s ON s.id=j.source_id "
            "WHERE s.source_type='telegram' AND j.status IN ('running','queued','created') GROUP BY j.status"
        ))).all()
        print("  по статусам:", {r.status: r.c for r in act} or "нет")
        for r in (await db.execute(text(
            "SELECT j.id, j.source_id, j.status, j.retry_count, j.created_at, j.started_at, j.next_retry_at, "
            "left(coalesce(j.error_message,''), 90) err FROM collection_jobs j JOIN sources s ON s.id=j.source_id "
            "WHERE s.source_type='telegram' AND j.status IN ('running','queued','created') ORDER BY j.created_at LIMIT 15"
        ))).all():
            print(f"   job={r.id} src={r.source_id} {r.status} retry={r.retry_count} created={r.created_at} "
                  f"started={r.started_at} next_retry={r.next_retry_at} err={r.err!r}")

        print("\n=== 7. Решения планировщика по telegram за 24 часа (schedule_logs)")
        for r in (await db.execute(text(
            "SELECT l.trigger_reason, count(*) c, max(l.created_at) last_at FROM schedule_logs l "
            "JOIN sources s ON s.id=l.source_id WHERE s.source_type='telegram' "
            "AND l.created_at > now() - interval '24 hours' GROUP BY l.trigger_reason ORDER BY c DESC"
        ))).all():
            print(f"  {r.trigger_reason:24} шт={r.c:5} последний={r.last_at}")

        print("\n=== 8. Итоги telegram-задач за 24 часа")
        for r in (await db.execute(text(
            "SELECT j.status, count(*) c, max(j.created_at) last_at FROM collection_jobs j "
            "JOIN sources s ON s.id=j.source_id WHERE s.source_type='telegram' "
            "AND j.created_at > now() - interval '24 hours' GROUP BY j.status ORDER BY c DESC"
        ))).all():
            print(f"  {r.status:10} шт={r.c:4} последняя={r.last_at}")
        for r in (await db.execute(text(
            "SELECT left(j.error_message, 110) msg, count(*) c FROM collection_jobs j "
            "JOIN sources s ON s.id=j.source_id WHERE s.source_type='telegram' "
            "AND j.created_at > now() - interval '24 hours' AND j.error_message IS NOT NULL "
            "GROUP BY 1 ORDER BY c DESC LIMIT 8"
        ))).all():
            print(f"   [{r.c}] {r.msg}")

        print("\n=== 9. Сколько telegram-источников «просрочено» (next_fetch_at в прошлом)")
        due = (await db.execute(text(
            "SELECT count(*) FROM sources WHERE source_type='telegram' AND deleted_at IS NULL "
            "AND status IN ('active','error') AND (next_fetch_at IS NULL OR next_fetch_at <= now())"
        ))).scalar_one()
        old = (await db.execute(text(
            "SELECT count(*) FROM sources WHERE source_type='telegram' AND deleted_at IS NULL "
            "AND status='active' AND last_success_at < now() - interval '3 days'"
        ))).scalar_one()
        print(f"  просрочено сейчас: {due}; без успешного сбора > 3 суток: {old}")

        if fix_active:
            print("\n=== FIX-ACTIVE: закрываю ВСЕ активные telegram-задачи")
            r0 = await db.execute(text(
                "UPDATE collection_jobs SET status='failed', finished_at=now(), error_code='MANUAL_RESET', "
                "error_message='закрыта вручную (telegram_diag --fix-active)' "
                "WHERE id IN (SELECT j.id FROM collection_jobs j JOIN sources s ON s.id=j.source_id "
                "WHERE s.source_type='telegram' AND j.status IN ('running','queued','created'))"
            ))
            await db.commit()
            print(f"  закрыто задач: {r0.rowcount}")
        if fix or fix_active:
            print("\n=== FIX")
            r1 = await db.execute(text(
                "UPDATE collection_jobs SET status='failed', finished_at=now(), "
                "error_message=coalesce(error_message,'recovered by telegram_diag') "
                "WHERE id IN (SELECT j.id FROM collection_jobs j JOIN sources s ON s.id=j.source_id "
                "WHERE s.source_type='telegram' AND j.status IN ('running','queued','created') "
                "AND coalesce(j.started_at, j.created_at) < now() - interval '30 minutes')"
            ))
            r2 = await db.execute(text(
                "UPDATE sources SET status='active', error_count=0, error_message=NULL, next_fetch_at=now() "
                "WHERE source_type='telegram' AND deleted_at IS NULL AND status IN ('active','error')"
            ))
            await db.commit()
            print(f"  задач закрыто: {r1.rowcount}; источников поставлено на сбор: {r2.rowcount}")
            print("  Планировщик подхватит их в течение ~минуты (до 20 задач за тик).")
        else:
            print("\n(Только чтение. Для починки добавьте --fix)")


if __name__ == "__main__":
    asyncio.run(main("--fix" in sys.argv, "--fix-active" in sys.argv))
