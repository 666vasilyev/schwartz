"""Диагностика: почему gemma4:31b возвращает пустой content (finish_reason=length).

Запуск (из корня проекта):
    docker compose cp scripts/ollama_probe.py server:/tmp/ollama_probe.py
    docker compose exec server python /tmp/ollama_probe.py
"""
from __future__ import annotations

import json
import os

import httpx

BASE = os.environ["OLLAMA_BASE_URL"].rstrip("/")
MODEL = os.environ.get("PROBE_MODEL") or os.environ.get("LLM_MODEL", "gemma4:31b")
MESSAGES = [
    {"role": "system", "content": 'Ответь только JSON вида {"title": "...", "summary": "..."}'},
    {"role": "user", "content": "Новости: в городе открыли новый мост через реку. Сделай заголовок и саммари."},
]

VARIANTS = {
    "A: как в проекте (think=false, max_tokens=400)": (
        "/chat/completions", {"think": False, "max_tokens": 400}),
    "B: reasoning_effort=none, max_tokens=400": (
        "/chat/completions", {"reasoning_effort": "none", "max_tokens": 400}),
    "C: think=false, max_tokens=3000": (
        "/chat/completions", {"think": False, "max_tokens": 3000}),
}


def main() -> None:
    for name, (path, extra) in VARIANTS.items():
        payload = {"model": MODEL, "messages": MESSAGES, "stream": False, "temperature": 0.1, **extra}
        try:
            r = httpx.post(BASE + path, json=payload, timeout=180, headers={"Authorization": f"Bearer {os.environ['OLLAMA_API_KEY']}"} if os.environ.get("OLLAMA_API_KEY") else None)
            r.raise_for_status()
            ch = r.json()["choices"][0]
            msg = ch["message"]
            print(f"\n=== {name}")
            print("finish_reason:", ch.get("finish_reason"))
            print("поля message:", sorted(msg.keys()))
            print("content_len:", len(msg.get("content") or ""))
            for k in ("reasoning", "thinking", "reasoning_content"):
                if msg.get(k):
                    print(f"{k}_len:", len(msg[k]))
            print("usage:", json.dumps(r.json().get("usage")))
            print("content:", (msg.get("content") or "")[:200])
        except Exception as exc:  # noqa: BLE001
            print(f"\n=== {name}\nОШИБКА: {exc}")


if __name__ == "__main__":
    main()
