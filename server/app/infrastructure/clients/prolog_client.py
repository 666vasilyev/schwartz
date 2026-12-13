"""Мост к SWI-Prolog — экспертная база «анализ воздействия» (выбор добровольно
приемлемых методов/способов воздействия по группе/подгруппе). Статические .pl-файлы
лежат в server/prolog (см. core.config.Settings.prolog_dir) — это код не отсюда,
а из отдельной поставки (см. server/prolog/README.txt, если скопирован), адаптированный
под текущий бридж, но не переписанный на Python: экспертные правила/таблицы остаются
в Prolog, Python только готовит входные факты и вызывает swipl подпроцессом.

Три детали ниже подтверждены опытным путём и КРИТИЧНЫ для корректной работы —
без них часть предикатов либо не грузится вовсе, либо становится "Unknown procedure"
при вызове через -g, хотя сам файл загружается без видимой ошибки:

  1. Кириллица в аргументах командной строки (goal, имя вызываемого предиката) без
     UTF-8-локали в окружении процесса иногда валит swipl на старте с невнятной
     ошибкой "Could not set Prolog flag argv: not enough stack". Поэтому ВСЕГДА
     задаём LANG=C.utf8/LC_ALL=C.utf8 в окружении подпроцесса И дополнительно
     экранируем имя вызываемого предиката через \\uXXXX (на случай отсутствия в
     проде локали C.utf8 — экранированный атом разбирается Prolog-ом независимо
     от локали, т.к. argv на момент парсинга уже чистый ASCII).
  2. rules_comm_methods.pl делает use_module('risks.pl')/('risks_sp.pl') — это
     настоящие Prolog-модули. Если статические файлы и сгенерированные факты
     грузить НЕСКОЛЬКИМИ отдельными -s (или через вложенные :- consult(...) внутри
     файла-обёртки), часть предикатов ПОСЛЕ такой точки загрузки перестаёт быть
     видна верхнеуровневому вызову через -g («Unknown procedure», хотя
     current_predicate(Module:Name/Arity) факты находит) — подтверждено
     экспериментально для web_method_rows/3 и для фактов членства подгруппы.
     Надёжный обход — склеить ВСЕ нужные .pl (статику + сгенерированные факты)
     в ОДИН физический файл и загрузить его ОДНИМ -s. Порядок внутри склейки —
     как в исходном main.pl поставки: methods_web.pl должен идти раньше
     rules_comm_methods.pl, а сгенерированные факты — тоже раньше
     rules_comm_methods.pl (там, где в демо-варианте был profile_g.pl).
  3. risks.pl/risks_sp.pl для ситуативного коэффициента (риск_человека/риск_способа)
     используют профиль_по_темпераметру/3, профиль_по_психотипу/3 и
     профиль_по_потребностям/3 — то есть даже "просто ранжирование методов" без
     отчётов/статистики требует реальных профилей участников, не только фактов
     согласия/предпочтения. профиль_по_категориям/3 (измерение "kat", код
     лемма-категорий 1–72) в нашей интеграции не заполняется (нет надёжного
     соответствия между живой БД vozd_value_categories и жёсткой нумерацией 1–72
     экспертной базы) — предикат объявлен как :- dynamic с пустым множеством
     фактов, это измерение риска просто даёт вклад 0, остальные три — нет.
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.utils.logger import get_logger

logger = get_logger(__name__)

# Порядок важен — см. пункт 2 в шапке файла. methods_web.pl — раньше rules_comm_methods.pl;
# сгенерированные динамические факты подставляются между ними (параметр extra_facts).
_STATIC_BEFORE_FACTS = [
    "mark_i.pl",
    "mark_p.pl",
    "web_rules.pl",
    "kategorii_lemm.pl",
    "kod_kat_potr.pl",
    "kod_kat_values.pl",
    "methods_web.pl",
]
_RULES_FILE = "rules_comm_methods.pl"

_FACTS_HEADER = ":- encoding(utf8).\n:- dynamic профиль_по_категориям/3.\n"


class PrologError(RuntimeError):
    """Ошибка выполнения запроса к SWI-Prolog (включая таймаут и некорректный JSON)."""


def prolog_atom(value: str) -> str:
    """Атом/строка через \\uXXXX-экранирование — корректно разбирается Prolog-ом
    независимо от локали окружения (см. пункт 1 в шапке модуля)."""
    escaped = "".join(f"\\u{ord(ch):04x}" for ch in value)
    return f"'{escaped}'"


def prolog_term(value: Any) -> str:
    """Представление Python-значения как терма в тексте Prolog-запроса."""
    if isinstance(value, bool):
        raise TypeError("bool не поддерживается как аргумент Prolog-запроса")
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        return prolog_atom(value)
    raise TypeError(f"Неподдерживаемый тип аргумента для Prolog-запроса: {type(value)!r}")


def _combined_source(prolog_dir: Path, extra_facts: str) -> str:
    parts = [(prolog_dir / name).read_text(encoding="utf-8") for name in _STATIC_BEFORE_FACTS]
    parts.append(_FACTS_HEADER + extra_facts)
    parts.append((prolog_dir / _RULES_FILE).read_text(encoding="utf-8"))
    return "\n".join(parts)


async def query_rows(goal_predicate: str, args: list[Any], *, extra_facts: str = "") -> list[dict[str, Any]]:
    """Вызывает goal_predicate(*args, Rows) в собранной (статика + extra_facts) базе
    знаний и возвращает Rows как список dict (последний аргумент предиката обязан быть
    списком — все web_*-предикаты поставки уже собирают результат через findall сами)."""
    settings = get_settings()
    prolog_dir = Path(settings.prolog_dir)
    combined_src = _combined_source(prolog_dir, extra_facts)

    args_str = ",".join(prolog_term(a) for a in args)
    sep = "," if args_str else ""
    pred = prolog_atom(goal_predicate)
    goal = (
        "set_stream(current_output, encoding(utf8)), "
        "use_module(library(http/json)), "
        f"{pred}({args_str}{sep}Rows), "
        "json_write_dict(current_output, Rows), nl"
    )

    with tempfile.TemporaryDirectory(prefix="prolog_vozd_") as tmp_dir:
        combined_path = Path(tmp_dir) / f"combined_{uuid.uuid4().hex}.pl"
        combined_path.write_text(combined_src, encoding="utf-8")

        cmd = [settings.swipl_path, "-q", "-f", "none", "-s", str(combined_path), "-g", goal, "-t", "halt"]
        env = dict(os.environ, LANG="C.utf8", LC_ALL="C.utf8")

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            # cwd = prolog_dir, а не tmp_dir: rules_comm_methods.pl делает
            # :- use_module('risks.pl')/('risks_sp.pl') ОТНОСИТЕЛЬНЫМ путём —
            # он должен резолвиться туда, где реально лежат risks.pl/risks_sp.pl,
            # а не в каталог временного склеенного файла.
            cwd=str(prolog_dir),
            env=env,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=settings.prolog_timeout_seconds)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            raise PrologError("SWI-Prolog: превышен таймаут выполнения запроса") from None

    stderr_text = stderr.decode("utf-8", errors="replace")
    if proc.returncode != 0 or "ERROR:" in stderr_text:
        logger.error("prolog_query_failed", predicate=goal_predicate, args=args, stderr=stderr_text[:2000])
        raise PrologError(stderr_text.strip() or f"SWI-Prolog завершился с кодом {proc.returncode}")

    try:
        return json.loads(stdout.decode("utf-8"))
    except json.JSONDecodeError as exc:
        logger.error("prolog_bad_json", predicate=goal_predicate, stdout=stdout.decode("utf-8", errors="replace")[:2000])
        raise PrologError(f"Некорректный JSON от SWI-Prolog: {exc}") from exc
