"""
Разбор текста вкладки «Разметка». Фронт хранит выделения прямо в тексте тегами:

    <n><ana id=1, tag='exp'>выделенный фрагмент</n>

`<n><ana id=…, tag='…'>` открывает выделение, `</n>` закрывает (без id — закрытие парится со
ближайшим открытым, как скобки). Сервер хранит текст КАК ЕСТЬ, а этот разбор нужен только для
производных данных: чистый текст без тегов, список выделений со смещениями в нём и предупреждения
о незакрытых/лишних тегах (текст при этом всё равно сохраняется — пользователь может быть
посреди правки).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_TOKEN_RE = re.compile(
    r"(?P<open>(?:<n>\s*)?<ana\s+id=(?P<id>[^\s,>]+)\s*,?\s*tag=['\"]?(?P<tag>[^'\">\s]+)['\"]?\s*>)"
    r"|(?P<close></n>)",
    re.IGNORECASE,
)


@dataclass
class ParsedMarkup:
    plain_text: str
    spans: list[dict] = field(default_factory=list)  # {id, tag, start, end} — смещения в plain_text
    warnings: list[str] = field(default_factory=list)


def parse_markup(text: str) -> ParsedMarkup:
    plain: list[str] = []
    plain_len = 0
    pos = 0
    stack: list[tuple[str, str, int]] = []  # (id, tag, start в plain)
    spans: list[dict] = []
    warnings: list[str] = []

    for m in _TOKEN_RE.finditer(text):
        chunk = text[pos : m.start()]
        plain.append(chunk)
        plain_len += len(chunk)
        pos = m.end()

        if m.group("open"):
            stack.append((m.group("id"), m.group("tag"), plain_len))
        else:
            if not stack:
                warnings.append(f"Лишний закрывающий тег </n> на позиции {m.start()}")
                continue
            sid, tag, start = stack.pop()
            if plain_len > start:  # пустые выделения отбрасываем
                spans.append({"id": _num(sid), "tag": tag, "start": start, "end": plain_len})

    tail = text[pos:]
    plain.append(tail)

    for sid, tag, _start in stack:
        warnings.append(f"Выделение id={sid} (tag={tag}) не закрыто тегом </n>")

    spans.sort(key=lambda s: (s["start"], s["end"]))
    return ParsedMarkup(plain_text="".join(plain), spans=spans, warnings=warnings)


def _num(value: str) -> int | str:
    return int(value) if value.isdigit() else value
