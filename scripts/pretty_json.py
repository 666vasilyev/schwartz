#!/usr/bin/env python3
"""Делает JSON читаемым: много строк, отступы, кириллица и эмодзи без \\u-экранирования.

Запуск:
    python3 pretty_json.py dump.json                 # -> dump.pretty.json
    python3 pretty_json.py dump.json -o out.json     # свой файл
    python3 pretty_json.py dump.json --indent 4      # отступ 4 пробела
"""
import argparse
import json
import sys


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input")
    ap.add_argument("-o", "--output")
    ap.add_argument("--indent", type=int, default=2)
    a = ap.parse_args()

    try:
        with open(a.input, encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as exc:
        sys.exit(f"Файл не является корректным JSON: {exc}")

    path = a.output or (a.input.rsplit(".", 1)[0] + ".pretty.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=a.indent)
        f.write("\n")
    print(f"Готово: {path}")


if __name__ == "__main__":
    main()
