"""Daily self-improvement analyzer for Delilah.

Inspects the last 24 hours of logged commands (`history`), system/app events
(`events`), memory richness, and tool/service availability, then produces
grounded, actionable improvement suggestions across 5 categories:
  1. Resources (RAM / CPU / slow local LLM turns)
  2. Internet & Search speed (offline / slow web lookups / SearXNG)
  3. User context (sparse memory / repeated clarifications)
  4. App access (Chrome CDP, GNOME Calendar, WhatsApp/Email auth, missing apps)
  5. Tools & shortcuts (repeated failed tasks or high-friction workflows)

Runs automatically at most once per day when Delilah delivers a daily summary
(`daily_briefing` or `work_summary` / `activity_summary`).
"""
from __future__ import annotations

import datetime as dt
import json
import time

import store


def _today_str() -> str:
    return dt.date.today().isoformat()


def already_ran_today() -> bool:
    """Return True if a daily self-review already ran today."""
    today = _today_str()
    try:
        with store.db() as con:
            row = con.execute(
                "SELECT 1 FROM events WHERE kind = 'self_review_run' AND detail = ? LIMIT 1",
                (today,),
            ).fetchone()
            return row is not None
    except Exception:
        return False


def mark_ran_today(summary: str = ""):
    store.log_event("self_review_run", _today_str())
    if summary:
        store.log_event("self_improvement", summary[:1800])


def analyze_logs(hours: int = 24) -> dict:
    """Inspect recent history, events, memory, and system state for actionable gaps."""
    since = time.time() - hours * 3600
    rows: list[dict] = []
    events: list[dict] = []
    mem: dict = {}
    try:
        with store.db() as con:
            rows = [
                dict(r)
                for r in con.execute(
                    "SELECT command, route, actions, response, ok, duration_ms FROM history WHERE ts >= ? ORDER BY id DESC LIMIT 300",
                    (since,),
                )
            ]
            events = [
                dict(r)
                for r in con.execute(
                    "SELECT kind, detail FROM events WHERE ts >= ? ORDER BY id DESC LIMIT 200",
                    (since,),
                )
            ]
        mem = store.recall_all()
    except Exception:
        pass

    failed = [r for r in rows if not r.get("ok")]
    slow = [r for r in rows if (r.get("duration_ms") or 0) > 8000]
    route_counts: dict[str, int] = {}
    fail_routes: dict[str, int] = {}
    for r in rows:
        rt = (r.get("route") or "unknown").strip()
        route_counts[rt] = route_counts.get(rt, 0) + 1
        if not r.get("ok"):
            fail_routes[rt] = fail_routes.get(rt, 0) + 1

    suggestions: list[tuple[str, str]] = []  # (category, suggestion)

    # 1. Resources (RAM / CPU / slow inference)
    sys_alerts = [e for e in events if e.get("kind") == "system_alert"]
    try:
        import sysmon
        snap = sysmon.snapshot()
        ram_pct = float(snap.get("ram_pct") or snap.get("mem_pct") or snap.get("mem") or 0)
    except Exception:
        ram_pct = 0.0
    if sys_alerts or ram_pct >= 85.0:
        pct_note = f" ({ram_pct:.0f}% RAM)" if ram_pct > 0 else ""
        suggestions.append((
            "resources",
            f"System memory ran high{pct_note}; closing heavy background tabs or adding RAM would keep responses snappy.",
        ))
    elif len(slow) >= 3:
        suggestions.append((
            "resources",
            f"{len(slow)} tasks took over 8 seconds today; more CPU/RAM headroom would speed up local replies.",
        ))

    # 2. Internet & search speed
    web_fails = [
        r for r in failed
        if r.get("route") in ("web_search", "browse_page")
        or any(w in (r.get("response") or "").lower() for w in ("offline", "timed out", "timeout", "couldn't load"))
    ]
    web_slow = [r for r in slow if r.get("route") in ("web_search", "browse_page")]
    if len(web_fails) >= 2 or len(web_slow) >= 2:
        suggestions.append((
            "internet",
            "Several web lookups timed out or ran slowly; a faster internet connection would make live searches much quicker.",
        ))

    # 3. User context
    clarify_count = sum(
        1 for r in rows
        if any(p in (r.get("response") or "").lower() for p in ("which ", "who should", "what time", "clarify"))
    )
    if len(mem) < 3 or clarify_count >= 3:
        suggestions.append((
            "context",
            "I had to ask for clarification a few times; saving a couple of key facts or notes about your preferences will help me act faster.",
        ))

    # 4. App access (Chrome CDP, Calendar, Messaging)
    cal_local = [e for e in events if e.get("kind") == "calendar_local"]
    cdp_misses = [
        r for r in failed
        if "chrome cdp" in (r.get("response") or "").lower()
        or "not open" in (r.get("response") or "").lower()
    ]
    app_fails = [r for r in failed if r.get("route") in ("open_app", "send_whatsapp", "send_email", "send_telegram")]
    if cdp_misses:
        suggestions.append((
            "app_access",
            "Browser automation failed because Chrome debugging wasn't attached; launching Chrome with remote debugging gives me full tab access.",
        ))
    elif cal_local:
        suggestions.append((
            "app_access",
            "Calendar events saved locally because GNOME Calendar wasn't reachable; connecting your calendar app keeps everything synced.",
        ))
    elif len(app_fails) >= 2:
        suggestions.append((
            "app_access",
            "A couple of app or messaging actions failed; checking app permissions or signed-in sessions would fix that.",
        ))

    # 5. Tools & easier access
    if fail_routes:
        worst_route, worst_n = max(fail_routes.items(), key=lambda kv: kv[1])
        if worst_n >= 2:
            suggestions.append((
                "tools",
                f"The '{worst_route}' tool failed {worst_n} times today; adding a simpler voice shortcut or refining that tool would help.",
            ))

    return {
        "total": len(rows),
        "failed": len(failed),
        "slow": len(slow),
        "memory_count": len(mem),
        "suggestions": suggestions,
    }


def daily_suggestion_text(summarize_fn=None, force: bool = False) -> str:
    """Return a concise spoken self-improvement tip at most once per day."""
    if not force and already_ran_today():
        return ""
    report = analyze_logs(hours=24)
    suggestions = report.get("suggestions") or []
    mark_ran_today("; ".join(s for _, s in suggestions))
    if not suggestions:
        return ""

    # Pick top 2 concrete suggestions so spoken summary stays crisp
    top = [s for _, s in suggestions[:2]]
    raw = " ".join(top)
    if summarize_fn:
        try:
            prompt = (
                "Turn these grounded self-improvement findings from today's logs into 1 to 2 natural, "
                "helpful spoken sentences starting with 'One tip from today:' (plain English, no lists):\n\n"
                + raw
            )
            spoken = (summarize_fn(prompt, "summarize") or "").strip()
            if spoken:
                return spoken
        except Exception:
            pass
    return f"One tip from today: {raw}"


_DEEP_WORK_RE = __import__("re").compile(
    r"\b(?:code|vscode|antigravity|cursor|pycharm|intellij|terminal|gnome-terminal|kitty|alacritty|"
    r"wezterm|vim|nvim|emacs|obsidian|notion|libreoffice|docs|sheets|figma|blender|postman|docker)\b",
    __import__("re").I,
)
_DISTRACTION_RE = __import__("re").compile(
    r"\b(?:youtube|netflix|twitch|reddit|twitter|x\.com|instagram|tiktok|facebook|spotify|vlc|steam)\b",
    __import__("re").I,
)


def _fmt_hm(sec: float) -> str:
    m = max(0, int(round(sec / 60.0)))
    if m < 60:
        return f"{m}m"
    h, rem = divmod(m, 60)
    return f"{h}h {rem}m" if rem else f"{h}h"


def should_run_first_task_today() -> bool:
    """Return True if today's first-trigger yesterday & productivity review hasn't run yet."""
    today = _today_str()
    try:
        with store.db() as con:
            row = con.execute(
                "SELECT 1 FROM events WHERE kind = 'morning_review_run' AND detail = ? LIMIT 1",
                (today,),
            ).fetchone()
            return row is None
    except Exception:
        return False


def mark_first_task_today(summary: str = ""):
    store.log_event("morning_review_run", _today_str())
    if summary:
        store.log_event("morning_review", summary[:1800])


def yesterday_analytics() -> dict:
    """Compute yesterday's app time, deep-work ratio, tasks, and day/week/month productivity deltas."""
    today = dt.date.today()
    yday = today - dt.timedelta(days=1)
    yday_str = yday.isoformat()
    prev_day_str = (today - dt.timedelta(days=2)).isoformat()
    week_start = (today - dt.timedelta(days=8)).isoformat()
    month_start = (today - dt.timedelta(days=31)).isoformat()

    yday_start_ts = dt.datetime.combine(yday, dt.time.min).timestamp()
    today_start_ts = dt.datetime.combine(today, dt.time.min).timestamp()

    app_rows: list[tuple[str, float]] = []
    day_totals: dict[str, tuple[float, float]] = {}  # day -> (total_sec, deep_sec)
    todos_done = 0
    todos_open = 0
    cmd_total = 0
    cmd_ok = 0

    try:
        with store.db() as con:
            app_rows = [
                (r[0] or "Desktop", float(r[1] or 0))
                for r in con.execute(
                    "SELECT app, SUM(seconds) AS s FROM work_log WHERE day = ? GROUP BY app ORDER BY s DESC LIMIT 5",
                    (yday_str,),
                )
            ]
            for d_str, app_name, label, sec in con.execute(
                "SELECT day, app, label, seconds FROM work_log WHERE day >= ? AND day < ?",
                (month_start, today.isoformat()),
            ):
                s = float(sec or 0)
                tot, deep = day_totals.get(d_str, (0.0, 0.0))
                is_deep = bool(_DEEP_WORK_RE.search(f"{app_name} {label}") and not _DISTRACTION_RE.search(f"{app_name} {label}"))
                day_totals[d_str] = (tot + s, deep + (s if is_deep else 0.0))

            todos_open = con.execute("SELECT COUNT(*) FROM todos WHERE done = 0").fetchone()[0]
            todos_done = con.execute(
                "SELECT COUNT(*) FROM todos WHERE done = 1 AND completed_at >= ? AND completed_at < ?",
                (yday_start_ts, today_start_ts),
            ).fetchone()[0]
            cmd_row = con.execute(
                "SELECT COUNT(*), COALESCE(SUM(ok), 0) FROM history WHERE ts >= ? AND ts < ?",
                (yday_start_ts, today_start_ts),
            ).fetchone()
            if cmd_row:
                cmd_total = int(cmd_row[0] or 0)
                cmd_ok = int(cmd_row[1] or 0)
    except Exception:
        pass

    y_tot, y_deep = day_totals.get(yday_str, (0.0, 0.0))
    p_tot, p_deep = day_totals.get(prev_day_str, (0.0, 0.0))

    # Weighted productivity score: deep work seconds + 0.35 * other active seconds
    def _score(tot: float, deep: float) -> float:
        return deep + 0.35 * max(0.0, tot - deep)

    y_score = _score(y_tot, y_deep)
    p_score = _score(p_tot, p_deep)

    week_scores = [
        _score(*vals)
        for d, vals in day_totals.items()
        if week_start <= d < yday_str and vals[0] > 60
    ]
    month_scores = [
        _score(*vals)
        for d, vals in day_totals.items()
        if month_start <= d < yday_str and vals[0] > 60
    ]

    def _pct_delta(cur: float, base: float) -> int | None:
        if base <= 60 or cur <= 0:
            return None
        return int(round(((cur - base) / base) * 100))

    week_avg = (sum(week_scores) / len(week_scores)) if week_scores else 0.0
    month_avg = (sum(month_scores) / len(month_scores)) if month_scores else 0.0

    focus_ratio = int(round((y_deep / y_tot) * 100)) if y_tot > 60 else 0
    return {
        "day": yday_str,
        "total_sec": y_tot,
        "deep_sec": y_deep,
        "focus_ratio": focus_ratio,
        "top_apps": app_rows,
        "todos_done": todos_done,
        "todos_open": todos_open,
        "cmd_total": cmd_total,
        "cmd_ok": cmd_ok,
        "vs_prev_day_pct": _pct_delta(y_score, p_score),
        "vs_week_pct": _pct_delta(y_score, week_avg),
        "vs_month_pct": _pct_delta(y_score, month_avg),
    }


def yesterday_productivity_summary(summarize_fn=None, force: bool = False) -> str:
    """Build the first-task-of-the-day recap: yesterday's work, top apps, comparisons, tips & task prompt."""
    if not force and not should_run_first_task_today():
        return ""

    st = yesterday_analytics()
    log_rep = analyze_logs(hours=36)

    parts: list[str] = []
    if st["total_sec"] >= 60:
        apps_txt = ", ".join(f"{a} ({_fmt_hm(s)})" for a, s in st["top_apps"][:3] if s >= 60)
        parts.append(
            f"Yesterday you logged {_fmt_hm(st['total_sec'])} of active screen time"
            + (f", mostly in {apps_txt}" if apps_txt else "")
            + f", with a {st['focus_ratio']}% deep-focus ratio."
        )
    else:
        parts.append("I didn't log enough screen time yesterday for a full app breakdown.")

    if st["todos_done"] or st["cmd_total"]:
        bits = []
        if st["todos_done"]:
            bits.append(f"completed {st['todos_done']} task{'s' if st['todos_done'] != 1 else ''}")
        if st["cmd_total"]:
            rate = int(round((st["cmd_ok"] / max(1, st["cmd_total"])) * 100))
            bits.append(f"ran {st['cmd_total']} voice commands ({rate}% succeeded)")
        parts.append("You " + " and ".join(bits) + ".")

    comps = []
    for label, pct in (
        ("the day before", st["vs_prev_day_pct"]),
        ("last week's daily average", st["vs_week_pct"]),
        ("last month's daily average", st["vs_month_pct"]),
    ):
        if pct is not None:
            word = "more" if pct >= 0 else "less"
            comps.append(f"{abs(pct)}% {word} productive than {label}")
    if comps:
        parts.append("Overall you were " + ", and ".join(comps) + ".")

    # Productivity + system improvement tips
    tips: list[str] = []
    if st["total_sec"] >= 1800 and st["focus_ratio"] < 45:
        tips.append("Try batching browser or chat checks into short blocks so your deep-work ratio rises above 50%.")
    for _, sug in (log_rep.get("suggestions") or [])[:1]:
        tips.append(sug)
    if tips:
        parts.append(" ".join(tips))

    if st["todos_open"]:
        parts.append(f"You have {st['todos_open']} open task{'s' if st['todos_open'] != 1 else ''} left — what tasks do you want to focus on today?")
    else:
        parts.append("What tasks would you like to tackle today?")

    raw = " ".join(parts)
    mark_first_task_today(raw)

    if summarize_fn:
        try:
            prompt = (
                "Deliver this morning productivity recap warmly and concisely in 3 to 5 plain spoken sentences, "
                "keeping EVERY number, app name, percentage comparison, improvement tip, and the closing question "
                "asking for today's tasks accurate:\n\n" + raw
            )
            spoken = (summarize_fn(prompt, "summarize") or "").strip()
            if spoken:
                return spoken
        except Exception:
            pass
    return raw
