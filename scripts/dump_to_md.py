#!/usr/bin/env python3
"""Превращает JSON-дамп vozd в читаемый отчёт Markdown.

Запуск:
    python3 dump_to_md.py dump.json                    # -> dump.md
    python3 dump_to_md.py dump.json -o report.md --user-posts 10 --user-groups 20
    python3 dump_to_md.py dump.json --user-posts 0 --user-groups 0   # без стен и групп
"""
import argparse
import json
from collections import defaultdict
from datetime import datetime

SEX = {1: "жен.", 2: "муж."}
STATUS = {"ok": "открыт", "closed": "закрыт", "deleted": "удалён", "banned": "заблокирован",
          "unavailable": "недоступен", "pending": "не собран"}


def fmt_dt(s):
    if not s:
        return "—"
    try:
        return datetime.fromisoformat(s).strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return s


def clip(text, n):
    text = (text or "").strip()
    return text if n <= 0 or len(text) <= n else text[:n].rstrip() + "…"


def quote(text, prefix="> "):
    lines = (text or "").strip().splitlines() or ["(без текста)"]
    return "\n".join(prefix + ln if ln.strip() else prefix.rstrip() for ln in lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dump")
    ap.add_argument("-o", "--output")
    ap.add_argument("--user-posts", type=int, default=5, help="сколько постов со стены показывать (0 — не показывать, -1 — все)")
    ap.add_argument("--user-groups", type=int, default=10, help="сколько групп пользователя показывать (-1 — все)")
    ap.add_argument("--clip", type=int, default=300, help="обрезать тексты постов пользователей до N символов (0 — не резать)")
    a = ap.parse_args()

    with open(a.dump, encoding="utf-8") as f:
        d = json.load(f)
    group, posts, users = d.get("group") or {}, d.get("posts") or [], d.get("users") or []

    names = {u["uid"]: f"{u.get('first_name') or ''} {u.get('last_name') or ''}".strip() for u in users}

    def who(uid):
        if not uid:
            return "неизвестно"
        if "community" in uid:
            return f"сообщество [{uid}]"
        return f"{names.get(uid) or 'без имени'} [{uid}]"

    out = []
    w = out.append

    # ── шапка ──
    w(f"# {group.get('name', 'Группа')}")
    if group.get("description"):
        w(f"\n{group['description']}")
    st = d.get("stats") or {}
    w(f"\nДамп сформирован: {fmt_dt(d.get('generated_at'))}  ")
    w(f"Формат: `{d.get('format')}`\n")
    w("| Источников | Постов | Комментариев | Участников | Профилей собрано |")
    w("|---|---|---|---|---|")
    w(f"| {st.get('sources')} | {st.get('posts')} | {st.get('comments')} | {st.get('participants')} | {st.get('profiles_collected')} |")

    w("\n## Состав группы\n")
    for s in group.get("composition") or []:
        members = f", {s['members_count']:,} подписчиков".replace(",", " ") if s.get("members_count") else ""
        w(f"- **{s.get('name')}** ({s.get('platform')}{members}) — {s.get('url')}")
        if s.get("description"):
            w(f"  \n  {clip(s['description'].replace(chr(10), ' '), 200)}")

    # ── посты по источникам ──
    by_src = defaultdict(list)
    for p in posts:
        by_src[(p.get("source_id"), p.get("source_name"))].append(p)

    w("\n## Посты и комментарии")
    for (sid, sname), plist in by_src.items():
        w(f"\n### {sname} ({len(plist)} постов)")
        for p in sorted(plist, key=lambda x: x.get("published_at") or "", reverse=True):
            r = p.get("reactions") or {}
            w(f"\n#### {fmt_dt(p.get('published_at'))} · {p.get('uid')}")
            w(f"{p.get('url')}  ")
            w(f"Автор: {who(p.get('author_uid'))}  ")
            w(f"👍 {r.get('likes_count', 0)} · 🔁 {r.get('reposts_count', 0)} · 💬 {r.get('comments_count', 0)} · 👁 {r.get('views_count', 0)}\n")
            w(quote(p.get("text")))
            rp = p.get("repost")
            if rp:
                w(f"\n  ↪ репост поста {rp.get('original_owner_id')}_{rp.get('original_post_id')} от {fmt_dt(rp.get('original_date'))}:")
                w(quote(rp.get("original_text"), "  > "))

            comments = p.get("comments") or []
            if comments:
                ids = {c["uid"] for c in comments}
                children = defaultdict(list)
                for c in comments:
                    parent = c.get("parent_uid")
                    children[parent if parent in ids else None].append(c)

                w(f"\n**Комментарии ({len(comments)}):**\n")

                def walk(parent, depth):
                    for c in children.get(parent, []):
                        pad = "  " * depth
                        head = f"{pad}- **{who(c.get('author_uid'))}**, {fmt_dt(c.get('published_at'))}"
                        w(head)
                        for ln in (c.get("text") or "(без текста)").strip().splitlines():
                            w(f"{pad}  {ln}")
                        walk(c["uid"], depth + 1)

                walk(None, 0)

    # ── участники ──
    w(f"\n## Участники ({len(users)})\n")
    cnt = defaultdict(int)
    for u in users:
        cnt[u.get("profile_status")] += 1
    w("Статусы профилей: " + ", ".join(f"{STATUS.get(k, k)} — {v}" for k, v in cnt.items()) + "\n")

    for u in sorted(users, key=lambda x: (x.get("profile_status") != "ok", x.get("last_name") or "")):
        p = u.get("profile") or {}
        title = f"{names.get(u['uid']) or 'без имени'} [{u['uid']}]"
        w(f"\n### {title} — {STATUS.get(u.get('profile_status'), u.get('profile_status'))}")
        if u.get("username"):
            w(f"https://vk.com/{u['username']}  ")
        info = []
        if p.get("sex") in SEX:
            info.append(SEX[p["sex"]])
        if p.get("bdate"):
            info.append(f"др: {p['bdate']}")
        city = (p.get("city") or {}).get("title") if isinstance(p.get("city"), dict) else None
        if city:
            info.append(city)
        if p.get("followers_count") is not None:
            info.append(f"подписчиков: {p['followers_count']}")
        if info:
            w(" · ".join(info) + "  ")
        if u.get("about"):
            w(f"О себе: {clip(u['about'].replace(chr(10), ' '), 300)}  ")
        if u.get("profile_status") != "ok":
            continue

        friends, groups, wall = u.get("friends") or [], u.get("groups") or [], u.get("posts") or []
        w(f"Друзей: {len(friends)} · групп: {len(groups)} · постов на стене: {len(wall)} "
          f"({sum(1 for x in wall if x.get('is_repost'))} репостов)")

        if groups and a.user_groups != 0:
            shown = groups if a.user_groups < 0 else groups[: a.user_groups]
            w("\nГруппы: " + "; ".join(g.get("name") or str(g.get("id")) for g in shown)
              + (f" … и ещё {len(groups) - len(shown)}" if len(shown) < len(groups) else ""))

        if wall and a.user_posts != 0:
            shown = wall if a.user_posts < 0 else wall[: a.user_posts]
            w("\nПоследние посты:")
            for x in shown:
                mark = "↪ репост" if x.get("is_repost") else "пост"
                w(f"- {fmt_dt(x.get('published_at'))} · {mark} · {x.get('url')}")
                if (x.get("text") or "").strip():
                    w(quote(clip(x["text"], a.clip), "    > "))
                rp = x.get("repost_of")
                if rp and (rp.get("original_text") or "").strip():
                    w(f"    ↪ оригинал ({rp.get('original_owner_id')}_{rp.get('original_post_id')}):")
                    w(quote(clip(rp["original_text"], a.clip), "    > "))

    path = a.output or (a.dump.rsplit(".", 1)[0] + ".md")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    print(f"Готово: {path} ({len(out)} строк)")


if __name__ == "__main__":
    main()
