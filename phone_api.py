"""What the phone app shows: the same numbers the Hub shows, as plain JSON (phone_link.py serves it).

    today()     the overview: what's next, tasks, time at work, the latest headline, files waiting
    planner()   open tasks, events for the next week, reminders, alarms and timers
    work(span)  Work Analytics for "today" or "week"
    news()      the latest news edition
    files()     what the laptop sent the phone, and what the phone sent the laptop
    money()     Money: balances, this month against last, categories, budgets, recent payments
"""
from __future__ import annotations

import datetime as dt
import time

import store

_PRIO = {"urgent": 0, "high": 1, "normal": 2, "low": 3}


def _fmt(sec: float) -> str:
    sec = int(sec)
    h, m = divmod(sec // 60, 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def _clock(ts: float) -> str:
    """"3 PM", "9:30 AM". Built by hand: under some locales (en_NG once Qt sets it) %p comes out empty."""
    t = time.localtime(ts)
    h = t.tm_hour % 12 or 12
    return (f"{h}" if t.tm_min == 0 else f"{h}:{t.tm_min:02d}") + (" AM" if t.tm_hour < 12 else " PM")


def _when(ts: float) -> str:
    """"Today 3 PM", "Tomorrow 9:30 AM", "Fri 2 PM", "12 Dec"."""
    if not ts:
        return ""
    d = dt.datetime.fromtimestamp(ts)
    days = (d.date() - dt.date.today()).days
    if days == 0:
        return f"Today {_clock(ts)}"
    if days == 1:
        return f"Tomorrow {_clock(ts)}"
    if days == -1:
        return f"Yesterday {_clock(ts)}"
    if 1 < days < 7:
        return f"{d.strftime('%a')} {_clock(ts)}"
    return f"{d.day} {d:%b}"


# ---------------------------------------------------------------------------------------------- planner
def _tasks() -> list[dict]:
    out = []
    now = time.time()
    for t in store.list_todos(include_done=False):
        due = float(t.get("due") or 0)
        out.append({"id": t["id"], "title": t["title"], "priority": t.get("priority") or "normal",
                    "due": due, "when": _when(due), "overdue": bool(due and due < now),
                    "from": t.get("origin") or "", "why": t.get("reason") or ""})
    return sorted(out, key=lambda t: (_PRIO.get(t["priority"], 2), t["due"] or 9e12))


def _events(days: int = 7) -> list[dict]:
    try:
        import gcal
        start = dt.datetime.combine(dt.date.today(), dt.time()).timestamp()
        evs = gcal.list_events(start, start + days * 86400)
    except Exception:
        return []
    out = []
    for e in evs:
        st = float(e.get("start") or 0)
        out.append({"title": e.get("title") or "Event", "start": st, "end": float(e.get("end") or 0),
                    "all_day": bool(e.get("all_day")), "where": e.get("location") or "",
                    "when": "All day" if e.get("all_day") else _when(st),
                    "day": dt.date.fromtimestamp(st).isoformat() if st else ""})
    return sorted(out, key=lambda e: e["start"])


def _alarms() -> list[dict]:
    try:
        import timers
        with timers._con() as con:
            rows = [dict(r) for r in con.execute(
                "SELECT id, label, kind, fire_at, status, paused_left FROM timers "
                "WHERE status IN ('pending','ringing','paused') ORDER BY fire_at LIMIT 30")]
    except Exception:
        return []
    return [{"id": r["id"], "label": r["label"] or r["kind"].title(), "kind": r["kind"], "at": r["fire_at"],
             "when": _when(r["fire_at"]) if r["status"] != "paused" else "Paused",
             "left": max(0, int(r["fire_at"] - time.time())) if r["status"] == "pending" else int(r["paused_left"] or 0)}
            for r in rows]


def planner() -> dict:
    tasks, events = _tasks(), _events()
    today = dt.date.today().isoformat()
    return {"tasks": tasks, "events": events, "alarms": _alarms(),
            "counts": {"tasks": len(tasks), "urgent": sum(t["priority"] == "urgent" for t in tasks),
                       "overdue": sum(t["overdue"] for t in tasks),
                       "events_today": sum(e["day"] == today for e in events)}}


def add_task(title: str, priority: str = "normal") -> int:
    title = (title or "").strip()[:300]
    if not title:
        return 0
    due = 0.0
    try:
        from when import extract_when
        w, rest = extract_when(title)
        if w is not None and getattr(w, "dt", None):
            due, title = w.dt.timestamp(), (rest or title).strip()
    except Exception:
        pass
    return store.add_todo(title, due, priority if priority in _PRIO else "normal", source="phone")


def complete_task(tid: int) -> bool:
    return bool(store.complete_todo(todo_id=int(tid)))


# ---------------------------------------------------------------------------------------------- work
def work(span: str = "today") -> dict:
    import activity as act
    today = dt.date.today()
    days = [today - dt.timedelta(days=o) for o in range(6, -1, -1)]
    d0 = today.isoformat() if span != "week" else days[0].isoformat()
    d1 = today.isoformat()
    with store.db() as con:
        per_day = con.execute("SELECT day, COALESCE(activity,'Other') a, SUM(seconds) s FROM work_log "
                              "WHERE day >= ? GROUP BY day, a", (days[0].isoformat(),)).fetchall()
        items = [dict(r) for r in con.execute(
            "SELECT app, label, COALESCE(activity,'Other') activity, SUM(seconds) seconds FROM work_log "
            "WHERE day BETWEEN ? AND ? GROUP BY app, label ORDER BY seconds DESC LIMIT 12", (d0, d1))]
    by_day = {d.isoformat(): {} for d in days}
    for r in per_day:
        if r["day"] in by_day:
            by_day[r["day"]][r["a"]] = by_day[r["day"]].get(r["a"], 0.0) + float(r["s"])
    rows = act.breakdown(d0, d1)
    total = sum(s for _, s in rows)
    grp = act.groups(rows)
    hours = act.hourly(today.isoformat()) if span != "week" else {}
    groups_meta = {k: {"label": v[0], "color": v[1]} for k, v in act.GROUPS.items()}
    return {
        "span": span, "total": total, "total_fmt": _fmt(total),
        "productive_pct": round(100 * grp["productive"] / total) if total else 0,
        "groups": [{"key": k, **groups_meta[k], "seconds": s, "fmt": _fmt(s)} for k, s in grp.items()],
        "activities": [{"name": a, "color": act.info(a)[0], "group": act.info(a)[2], "seconds": s, "fmt": _fmt(s)}
                       for a, s in rows if s >= 60],
        "hours": [{"hour": h, "groups": {g: sum(s for a, s in hours.get(h, []) if act.group(a) == g)
                                         for g in act.GROUPS}} for h in range(24)] if hours else [],
        "week": [{"day": "Today" if d == today else d.strftime("%a"),
                  "groups": act.groups(list(by_day[d.isoformat()].items()))} for d in days],
        "top": [{"label": (r["label"].partition(": ")[2] or r["label"])[:70], "app": act.pretty_app(r["app"]),
                 "activity": r["activity"], "color": act.info(r["activity"])[0], "fmt": _fmt(r["seconds"])}
                for r in items],
        "group_meta": groups_meta,
    }


# ---------------------------------------------------------------------------------------------- news
def news() -> dict:
    import news as nw
    order = {"morning": ["morning"], "noon": ["noon", "morning"], "evening": ["evening", "noon", "morning"]}
    ed = None
    for day in (dt.date.today().isoformat(), (dt.date.today() - dt.timedelta(days=1)).isoformat()):
        for k in order.get(nw.current_kind(), ["morning"]) if day == dt.date.today().isoformat() else \
                ["evening", "noon", "morning"]:
            ed = nw.edition(k, day)
            if ed:
                break
        if ed:
            break
    if not ed:
        return {"edition": "", "stories": [], "recap": ""}

    def card(s: dict) -> dict:
        mins = int(max(0, time.time() - float(s.get("ts") or time.time())) // 60)
        return {"title": s.get("title", ""), "source": s.get("source", ""), "url": s.get("url") or "",
                "more": max(0, len(s.get("sources") or []) - 1), "topic": nw.TOPIC_LABELS.get(s.get("topic"), "News"),
                "color": nw.TOPIC_COLORS.get(s.get("topic"), "#94a3b8"),
                "descr": nw._first_sentence(s.get("descr") or "", s.get("title") or "") if s.get("descr") else "",
                "when": f"{mins}m" if mins < 60 else (f"{mins // 60}h" if mins < 1440 else f"{mins // 1440}d"),
                "local": s.get("region") == "local"}
    names = {"morning": "Morning", "noon": "Midday", "evening": "Evening"}
    return {"edition": f"{names.get(ed.get('kind'), '')} edition · "
                       f"{dt.date.fromisoformat(ed['day']):%a} {dt.date.fromisoformat(ed['day']).day} {dt.date.fromisoformat(ed['day']):%b}",
            "recap": ed.get("recap") or "",
            "local": [card(s) for s in (ed.get("local") or [])],
            "global": [card(s) for s in (ed.get("global") or [])]}


# ---------------------------------------------------------------------------------------------- files
def files() -> dict:
    import phone_link
    got = []
    try:
        folder = phone_link.inbox_dir()
        for p in sorted((p for p in folder.iterdir() if p.is_file() and not p.name.endswith(".part")),
                        key=lambda p: -p.stat().st_mtime)[:30]:
            st = p.stat()
            got.append({"name": p.name, "size": st.st_size, "at": st.st_mtime, "when": _when(st.st_mtime)})
    except Exception:
        pass
    out = [dict(i, when=_when(i["at"])) for i in phone_link.outbox()]
    return {"to_phone": out, "from_phone": got, "folder": "Downloads › From iPhone"}


# ---------------------------------------------------------------------------------------------- money
def money() -> dict:
    import calendar
    import finance as fin
    now = dt.datetime.now()
    p0 = fin.period("this month")[0]
    lm0, lm1, _ = fin.period("last month")
    this, last = fin.totals(p0), fin.totals(lm0, lm1)
    same = fin.totals(lm0, lm0 + (time.time() - p0))
    accs = fin.accounts()
    total = sum(a["current"] for a in accs if a["currency"] == "NGN" and a["current"] is not None)

    def daily(since: float, until: float, ndays: int) -> list[float]:
        days = [0.0] * ndays
        for r in fin.transactions(since, until, direction="out", limit=100000):
            if r["own"] or r["currency"] != "NGN":
                continue
            i = dt.datetime.fromtimestamp(r["ts"]).day - 1
            if 0 <= i < ndays:
                days[i] += r["amount"]
        return days

    lm_start = dt.datetime.fromtimestamp(lm0)
    last_days = calendar.monthrange(lm_start.year, lm_start.month)[1]
    month_days = calendar.monthrange(now.year, now.month)[1]
    d_this = daily(p0, 0, now.day)
    d_last = daily(lm0, lm1, last_days)
    big = sum(r["amount"] for r in fin.transactions(p0, direction="out", limit=100000)
              if not r["own"] and r["currency"] == "NGN" and r["amount"] >= fin.BIG_ONE_OFF)
    pace = (this["out"] - big) / max(1, now.day) * month_days + big
    hist = list(reversed(fin.month_history(5)))
    months = [{"label": dt.datetime.fromtimestamp(m["start"]).strftime("%b"), "in": m["income"], "out": m["out"]}
              for m in hist] + [{"label": now.strftime("%b"), "in": this["in"], "out": this["out"], "now": True}]
    cats = [{"name": c, "amount": v, "color": fin.CAT_COLORS.get(c, "#94a3b8"),
             "pct": v / this["out"] if this["out"] else 0} for c, v in this["by_category"]]
    buds = [{"category": b["category"], "amount": b["amount"], "spent": b["spent"], "left": b["left"],
             "pct": b["pct"], "color": fin.CAT_COLORS.get(b["category"], "#94a3b8")} for b in fin.budgets()]
    recent = [{"id": r["id"], "party": r["party"] or (r["narration"] or "")[:40] or r["category"],
               "category": r["category"], "color": fin.CAT_COLORS.get(r["category"], "#94a3b8"),
               "amount": r["amount"], "currency": r["currency"], "dir": r["direction"], "own": bool(r["own"]),
               "account": r["account_name"], "when": _when(r["ts"]), "ts": r["ts"]}
              for r in fin.transactions(time.time() - 30 * 86400, limit=20)]
    subs = [{"name": x["name"], "amount": x["amount"], "currency": x["currency"], "cycle": x["cycle"],
             "days": x.get("days_left"), "when": _when(x["next_due"]) if x.get("next_due") else ""}
            for x in fin.subscriptions()[:5]]
    goals = [{"name": g["name"], "target": g["target"], "saved": g["saved_now"], "pct": g["pct"],
              "to_go": g["to_go"], "per_month": g["per_month"]} for g in fin.goals()]
    return {
        "month": now.strftime("%B"), "day": now.day, "month_days": month_days,
        "total": total, "hide": (store.get_setting("finance_hide", "0") or "0") == "1",
        "accounts": [{"name": a["name"], "current": a["current"], "currency": a["currency"],
                      "as_of": _when(a["as_of"]) if a["as_of"] else ""} for a in accs],
        "spent": this["out"], "received": this["in"], "net": this["net"],
        "last_same": same["out"], "last_total": last["out"], "pace": pace,
        "daily": d_this, "daily_last": d_last, "months": months,
        "categories": cats[:8], "budgets": buds, "recent": recent, "subs": subs, "goals": goals,
    }


# ---------------------------------------------------------------------------------------------- today
def today() -> dict:
    p = planner()
    w = work("today")
    now = time.time()
    nxt = next((e for e in p["events"] if (e["end"] or e["start"]) > now and not e["all_day"]), None)
    try:
        import persona
        name = persona.user_name() or ""
    except Exception:
        name = ""
    h = dt.datetime.now().hour
    hello = "Good morning" if h < 12 else "Good afternoon" if h < 17 else "Good evening"
    n = news()
    head = (n.get("local") or n.get("global") or [None])[0]
    f = files()
    try:
        m = money()
        mon = {k: m[k] for k in ("spent", "last_same", "daily", "daily_last", "total", "hide", "month", "pace")}
    except Exception:
        mon = None
    _td = dt.date.today()
    return {"money": mon,"hello": f"{hello}{', ' + name if name else ''}", "date": f"{_td:%A}, {_td.day} {_td:%B}",
            "next": nxt, "tasks": p["tasks"][:4], "counts": p["counts"], "alarms": p["alarms"][:3],
            "work": {"total_fmt": w["total_fmt"], "productive_pct": w["productive_pct"],
                     "top": w["activities"][0] if w["activities"] else None, "groups": w["groups"]},
            "headline": head, "edition": n.get("edition", ""),
            "files_waiting": sum(1 for i in f["to_phone"] if not i.get("got"))}
