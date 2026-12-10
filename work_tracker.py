"""Passive work tracker, break reminders, and proactive check-ins.

Polls the focused window via `context.focused_window()`, logs active time
per app/task into SQLite (`delilah.db`), reminds the user to take a break
after sustained work, and checks in occasionally ("How's work going?" /
"Are you still there?").
"""
import datetime as _dt
import random
import re
import sqlite3
import subprocess
import threading
import time

import activity
import config
import context

_NOISE_PREFIX_RE = re.compile(r"^\(\d+\)\s*")


def _fmt_dur(sec: float) -> str:
    m = max(1, int(round(sec / 60.0)))
    if m < 60:
        return f"{m}m"
    h, rem = divmod(m, 60)
    return f"{h}h {rem}m" if rem else f"{h}h"


def _fmt_spoken_dur(sec: float) -> str:
    m = max(1, int(round(sec / 60.0)))
    if m < 60:
        return f"{m} minute" + ("s" if m != 1 else "")
    h, rem = divmod(m, 60)
    hs = f"{h} hour" + ("s" if h != 1 else "")
    if not rem:
        return hs
    return f"{hs} and {rem} minute" + ("s" if rem != 1 else "")


def _clean_label(app: str, title: str) -> str:
    t = _NOISE_PREFIX_RE.sub("", (title or "").strip())
    if not t or t.lower() == app.lower():
        return app or "Desktop"
    # Keep the most informative segment (page/tab/file) plus the site, without huge URLs
    parts = [p.strip() for p in re.split(r"\s+[—–-]\s+", t) if p.strip()]
    browsers = (app.lower(), "brave", "chrome", "firefox", "zen browser", "visual studio code", "antigravity ide")
    while len(parts) >= 2 and parts[-1].lower() in browsers:
        parts.pop()                                     # "... - YouTube - Brave" -> keep "YouTube"
    if len(parts) >= 2:
        head = parts[0] if len(parts[0]) <= 46 else parts[0][:43].rstrip() + "…"
        t = f"{head} ({parts[-1][:32]})"
    else:
        t = parts[0] if parts else t
        if len(t) > 46:
            t = t[:43].rstrip() + "…"
    return f"{app}: {t}" if (app and app.lower() not in t.lower()) else t


def _idle_seconds() -> float | None:
    """Seconds since your last keyboard/mouse input (GNOME), or None if it can't be read."""
    try:
        out = subprocess.run(["gdbus", "call", "--session", "--dest", "org.gnome.Mutter.IdleMonitor",
                              "--object-path", "/org/gnome/Mutter/IdleMonitor/Core", "--method",
                              "org.gnome.Mutter.IdleMonitor.GetIdletime"],
                             capture_output=True, text=True, timeout=1.5).stdout
        m = re.search(r"(\d+)", out)
        return int(m.group(1)) / 1000.0 if m else None
    except Exception:
        return None


class WorkTracker:
    """Tracks focused work time, triggers break suggestions, and sends check-ins."""

    def __init__(self, on_break=None, on_checkin=None, poll_sec: float = 15.0):
        self.on_break = on_break
        self.on_checkin = on_checkin
        self.poll_sec = poll_sec
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()

        now = time.time()
        self.session_sec = 0.0
        self._last_interaction = now
        self._last_activity = now
        self._last_window_key = ""
        self._last_break_alert = 0.0
        self._last_checkin = now
        self.brain = None                      # set by the assistant; names unknown windows in the background
        self.current_activity = ""
        self._last_model_try = 0.0
        self._init_db()

    def _connect(self):
        import store
        return sqlite3.connect(str(store.DB_PATH), timeout=5.0)

    def _init_db(self):
        with self._connect() as con:
            con.execute(
                """CREATE TABLE IF NOT EXISTS work_log (
                    day TEXT NOT NULL,
                    app TEXT NOT NULL,
                    label TEXT NOT NULL,
                    seconds REAL NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (day, app, label)
                )"""
            )
        try:
            activity.ensure_schema()
            threading.Thread(target=activity.backfill, daemon=True, name="work-backfill").start()
        except Exception as e:
            print(f"[work] activity setup: {e}", flush=True)

    def note_interaction(self):
        """Called whenever the user speaks to or interacts with Delilah."""
        now = time.time()
        with self._lock:
            self._last_interaction = now
            self._last_activity = now
            self._last_checkin = now

    def mark_break(self) -> str:
        """Reset the continuous work streak when the user takes a break."""
        with self._lock:
            worked = self.session_sec
            self.session_sec = 0.0
            self._last_break_alert = 0.0
            self._last_activity = time.time()
        if worked >= 120:
            return f"Got it — you worked {_fmt_spoken_dur(worked)}. Enjoy your break!"
        return "Got it — break timer reset. Enjoy your break!"

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.wait(self.poll_sec):
            try:
                self._tick()
            except Exception:
                pass
            self._maybe_name_windows()

    def _maybe_name_windows(self):
        """Every few minutes, when the local model is free, name windows the rules couldn't place."""
        b = self.brain
        now = time.time()
        # the model may be unloaded to save memory: then only wake it every 30 min for this
        wait = 300 if getattr(b, "llm", None) is not None else 1800
        if b is None or now - self._last_model_try < wait:
            return
        try:
            import power
            if power.defer_heavy():        # on battery: don't wake the model for housekeeping
                return
        except Exception:
            pass
        if now - float(getattr(b, "last_used", 0) or 0) < 60:      # you've just been talking to her
            return
        self._last_model_try = now
        try:
            n = activity.model_batch(b)
            if n:
                print(f"[work] named {n} windows", flush=True)
        except Exception as e:
            print(f"[work] naming: {e}", flush=True)

    def _context(self):
        """(media, meeting) — what's playing and whether a meeting is being recorded."""
        media = meeting = None
        try:
            import media as _media
            media = _media.get_now_playing()
        except Exception:
            pass
        try:
            import meetings
            meeting = meetings.recording()
        except Exception:
            pass
        return media, bool(meeting)

    def _tick(self):
        now = time.time()
        w = context.focused_window()
        app = (w.get("app") or "").strip()
        title = (w.get("title") or "").strip()
        win_key = f"{app}|{title}"

        break_after = float(getattr(config, "WORK_BREAK_MIN", 60)) * 60.0
        idle_reset = float(getattr(config, "WORK_IDLE_RESET_MIN", 10)) * 60.0
        away_after = float(getattr(config, "WORK_AWAY_MIN", 5)) * 60.0
        checkin_after = float(getattr(config, "CHECKIN_INTERVAL_MIN", 45)) * 60.0

        fire_break = None
        fire_checkin = None
        input_idle = _idle_seconds()
        media, meeting = self._context()
        watching = bool(media and media.get("status") == "Playing" and media.get("kind") == "video")
        try:
            import quiet
            hush = quiet.active()        # in a meeting or taking notes: say nothing, and ask again after
        except Exception:
            hush = False

        with self._lock:
            if win_key and win_key != self._last_window_key:
                self._last_window_key = win_key
                self._last_activity = now
            if input_idle is not None:
                # No key pressed and no mouse moved for WORK_AWAY_MIN: you've stepped away, so nothing counts
                # until you touch the computer again, even with the screen on or a video playing. The one
                # exception is a meeting Delilah is recording: you can sit through one without typing.
                self._last_activity = max(self._last_activity, now - (0.0 if meeting else input_idle))
                idle_for = 0.0 if meeting else input_idle
            else:
                # can't read keyboard/mouse idle on this desktop: a window change is the best sign of life
                idle_for = 0.0 if meeting else now - self._last_activity
            away = idle_for >= away_after

            if idle_for >= idle_reset:
                self.session_sec = 0.0
            elif not away:
                self.session_sec += self.poll_sec

            # Record active time with what you were doing
            if (app or watching) and not away:
                if watching and (input_idle or 0) >= 90 and not activity._media_matches(media, title):
                    # stepped back from the keyboard to watch something playing in another window
                    w_app = (media.get("player") or "Video").strip()
                    label = _clean_label(w_app, media.get("title") or "")
                    rec_app, rec_title = w_app, media.get("title") or ""
                else:
                    label = _clean_label(app, title)
                    rec_app, rec_title = app, title
                try:
                    act, need = activity.resolve(rec_app, label, rec_title, media, input_idle or 0.0, meeting)
                    if need:
                        activity.queue_for_model(label, rec_app, rec_title)
                except Exception:
                    act = "Other"
                self.current_activity = act
                d = _dt.datetime.now()
                day = d.date().isoformat()
                try:
                    with self._connect() as con:
                        con.execute(
                            """INSERT INTO work_log (day, app, label, seconds, updated_at, activity)
                               VALUES (?, ?, ?, ?, ?, ?)
                               ON CONFLICT(day, app, label) DO UPDATE SET
                                 seconds = seconds + excluded.seconds,
                                 updated_at = excluded.updated_at,
                                 activity = excluded.activity""",
                            (day, rec_app, label, self.poll_sec, now, act),
                        )
                        con.execute(
                            """INSERT INTO work_hourly (day, hour, label, app, activity, seconds)
                               VALUES (?, ?, ?, ?, ?, ?)
                               ON CONFLICT(day, hour, label) DO UPDATE SET
                                 seconds = seconds + excluded.seconds, activity = excluded.activity""",
                            (day, d.hour, label, rec_app, act, self.poll_sec),
                        )
                except Exception:
                    pass
            else:
                self.current_activity = ""

            # Break reminder after sustained work (repeat at most every 30 min)
            if hush:
                pass
            elif (getattr(config, "WORK_BREAK_REMINDERS", True)
                    and break_after > 0
                    and self.session_sec >= break_after
                    and (now - self._last_break_alert) >= 1800.0):
                self._last_break_alert = now
                dur_str = _fmt_spoken_dur(self.session_sec)
                fire_break = (
                    f"You've been working for {dur_str} straight. "
                    f"How about taking a short 5-minute break?"
                )

            # Proactive check-in if no voice interaction for a while
            elif (getattr(config, "PROACTIVE_CHECKIN", True)
                    and checkin_after > 0
                    and (now - self._last_interaction) >= checkin_after
                    and (now - self._last_checkin) >= checkin_after):
                self._last_checkin = now
                if idle_for >= 180.0:
                    fire_checkin = "Hey, are you still there?"
                else:
                    fire_checkin = random.choice([
                        "Hey, how's work going?",
                        "Just checking in — how's everything going?",
                    ])

        if fire_break and self.on_break:
            self.on_break(fire_break)
        elif fire_checkin and self.on_checkin:
            self.on_checkin(fire_checkin)

    def format_summary(self, limit: int = 5) -> str:
        """Return a bulleted summary of today's tracked work and current session."""
        day = _dt.date.today().isoformat()
        with self._connect() as con:
            rows = con.execute(
                "SELECT label, seconds FROM work_log WHERE day = ? ORDER BY seconds DESC LIMIT ?",
                (day, limit),
            ).fetchall()
            tot_row = con.execute(
                "SELECT COALESCE(SUM(seconds), 0) FROM work_log WHERE day = ?",
                (day,),
            ).fetchone()
        total_sec = float(tot_row[0]) if tot_row else 0.0
        with self._lock:
            cur_sec = self.session_sec

        if not rows or total_sec < 30:
            return "I haven't tracked enough work activity yet today."

        lines = [f"Work today: {_fmt_dur(total_sec)} total (current streak: {_fmt_dur(cur_sec)})"]
        for label, sec in rows:
            if sec >= 30:
                lines.append(f"• {label} — {_fmt_dur(sec)}")
        return "\n".join(lines)

    def format_activity_summary(self, limit: int = 5) -> str:
        """Build a full daily activity summary (apps, focus time, voice commands, notifications, tasks)."""
        today = _dt.date.today()
        day = today.isoformat()
        midnight_ts = _dt.datetime.combine(today, _dt.time.min).timestamp()
        with self._connect() as con:
            work_rows = con.execute(
                "SELECT app, label, seconds FROM work_log WHERE day = ? ORDER BY seconds DESC LIMIT ?",
                (day, limit),
            ).fetchall()
            tot_row = con.execute(
                "SELECT COALESCE(SUM(seconds), 0) FROM work_log WHERE day = ?",
                (day,),
            ).fetchone()
            ev_rows = []
            try:
                ev_rows = con.execute(
                    "SELECT kind, COUNT(*) FROM events WHERE ts >= ? GROUP BY kind",
                    (midnight_ts,),
                ).fetchall()
            except Exception:
                pass
            todo_done = 0
            todo_open = 0
            try:
                todo_open = con.execute("SELECT COUNT(*) FROM todos WHERE done = 0").fetchone()[0]
                todo_done = con.execute(
                    "SELECT COUNT(*) FROM todos WHERE done = 1 AND completed_at >= ?",
                    (midnight_ts,),
                ).fetchone()[0]
            except Exception:
                pass

        total_sec = float(tot_row[0]) if tot_row else 0.0
        with self._lock:
            cur_sec = self.session_sec
        ev_map = {k: int(c) for k, c in ev_rows}
        notifs = ev_map.get("notification_read", 0)
        cmds = sum(c for k, c in ev_rows if k in ("command", "skill", "agent", "plan"))

        parts = []
        if total_sec >= 30 and work_rows:
            parts.append(f"Active screen time today: {_fmt_spoken_dur(total_sec)} (current streak {_fmt_spoken_dur(cur_sec)}).")
            top_bits = [f"{lbl} ({_fmt_spoken_dur(sec)})" for _, lbl, sec in work_rows if sec >= 30]
            if top_bits:
                parts.append("Top focus areas: " + "; ".join(top_bits) + ".")
            try:
                rows = activity.breakdown(day)
                g = activity.groups(rows)
                kinds = [f"{a} {_fmt_spoken_dur(sec)}" for a, sec in rows if sec >= 300][:5]
                if kinds:
                    parts.append("By activity: " + "; ".join(kinds) + f". Productive {round(100 * g['productive'] / max(1, total_sec))}%, "
                                 f"leisure {_fmt_spoken_dur(g['leisure'])}.")
            except Exception:
                pass
        else:
            parts.append("Not much active screen time logged yet today.")

        stats = []
        if cmds:
            stats.append(f"{cmds} voice request{'s' if cmds != 1 else ''}")
        if notifs:
            stats.append(f"{notifs} notification{'s' if notifs != 1 else ''} reviewed")
        if todo_done or todo_open:
            stats.append(f"{todo_done} task{'s' if todo_done != 1 else ''} completed, {todo_open} still open")
        if stats:
            parts.append("Daily highlights: " + ", ".join(stats) + ".")
        return "\n".join(parts)

