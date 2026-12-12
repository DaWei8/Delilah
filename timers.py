"""Alarms, timers and reminders (SQLite timers.db, shared with the Hub app).

kinds:   timer | reminder | alarm
status:  pending -> (timer/reminder) done
                 -> (alarm) ringing -> dismissed | missed | pending (snoozed / next repeat)
         cancelled at any point
Alarms ring with rising volume until dismissed (voice, Hub, or after ALARM_RING_MAX_SEC).
The Hub dismisses/snoozes by writing the row's status; the ring loop notices within 0.3 s.
"""
from contextlib import contextmanager
import paths
import datetime as dt
import sqlite3
import subprocess
import threading
import time

import config
from when import extract_when, fmt_duration, next_occurrence, When

DB_PATH = paths.data("timers.db")
SCHEMA_STAMP = paths.data(".timers_schema_v2")
ALARM_SOUND = config.BASE / "sounds" / "ui" / "alarm.wav"
_tl = threading.local()
_init_done = False


@contextmanager
def _con():
    con = getattr(_tl, "con", None)
    if con is None:
        con = sqlite3.connect(DB_PATH, timeout=5, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode = WAL")
        con.execute("PRAGMA synchronous = NORMAL")
        con.execute("PRAGMA temp_store = MEMORY")
        con.execute("PRAGMA cache_size = -2000")
        _tl.con = con
    try:
        yield con
        if con.in_transaction:
            con.commit()
    except Exception:
        if con.in_transaction:
            try:
                con.rollback()
            except Exception:
                pass
        raise


def init_db(force: bool = False):
    global _init_done
    if _init_done and not force:
        return
    if not force and SCHEMA_STAMP.exists() and DB_PATH.exists():
        _init_done = True
        return
    with _con() as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute(
            "CREATE TABLE IF NOT EXISTS timers ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, fire_at REAL NOT NULL, "
            "label TEXT NOT NULL, fired INTEGER DEFAULT 0)")
        cols = {r[1] for r in con.execute("PRAGMA table_info(timers)")}
        for name, ddl in [("kind", "TEXT DEFAULT 'reminder'"), ("repeat", "TEXT DEFAULT ''"),
                          ("status", "TEXT DEFAULT 'pending'"), ("created_at", "REAL DEFAULT 0"),
                          ("anchor", "REAL DEFAULT 0"), ("snoozes", "INTEGER DEFAULT 0"),
                          ("paused_left", "REAL DEFAULT 0")]:
            if name not in cols:
                con.execute(f"ALTER TABLE timers ADD COLUMN {name} {ddl}")
        # rows from the old schema
        con.execute("UPDATE timers SET status='done' WHERE fired=1 AND status='pending'")
        con.execute("UPDATE timers SET anchor=fire_at WHERE anchor=0")
    try:
        SCHEMA_STAMP.write_text("v2\n", encoding="utf-8")
    except OSError:
        pass
    _init_done = True


def finish_alarm(r: dict, how: str):
    """Stop a ringing alarm row: repeating alarms move to their next occurrence."""
    with _con() as con:
        if r.get("repeat"):
            nxt = next_occurrence(dt.datetime.fromtimestamp(r["anchor"] or r["fire_at"]), r["repeat"])
            while nxt.timestamp() <= time.time():
                nxt = next_occurrence(nxt, r["repeat"])
            con.execute("UPDATE timers SET status='pending', fire_at=?, anchor=?, snoozes=0 WHERE id=?",
                        (nxt.timestamp(), nxt.timestamp(), r["id"]))
        else:
            con.execute("UPDATE timers SET status=? WHERE id=?", (how, r["id"]))


def snooze_alarm(r: dict, minutes: float):
    with _con() as con:
        con.execute("UPDATE timers SET status='pending', fire_at=?, snoozes=snoozes+1 WHERE id=?",
                    (time.time() + minutes * 60, r["id"]))


def ringing_row():
    with _con() as con:
        r = con.execute("SELECT * FROM timers WHERE status='ringing' ORDER BY fire_at LIMIT 1").fetchone()
        return dict(r) if r else None


def get_row(timer_id: int):
    with _con() as con:
        r = con.execute("SELECT * FROM timers WHERE id=?", (timer_id,)).fetchone()
        return dict(r) if r else None


class TimerManager:
    def __init__(self, on_fire, on_alarm=None, on_alarm_end=None):
        """on_fire(row) for timers/reminders; on_alarm(row) when an alarm starts ringing;
        on_alarm_end(row, how) when it stops ('dismissed' | 'snoozed' | 'missed')."""
        self.on_fire = on_fire
        self.on_alarm = on_alarm
        self.on_alarm_end = on_alarm_end
        self._lock = threading.Lock()
        self._ring_thread = None
        init_db()
        self._catch_up()
        threading.Thread(target=self._loop, daemon=True, name="delilah-timers").start()

    # ------------------------------------------------------------------ create
    def add(self, kind: str, when: dt.datetime, label: str, repeat: str = "") -> int:
        ts = when.timestamp()
        with self._lock, _con() as con:
            cur = con.execute(
                "INSERT INTO timers (fire_at, label, kind, repeat, status, created_at, anchor)"
                " VALUES (?,?,?,?, 'pending', ?, ?)", (ts, label, kind, repeat, time.time(), ts))
            return cur.lastrowid

    def add_in(self, seconds: float, label: str, kind: str = "timer") -> str:
        self.add(kind, dt.datetime.now() + dt.timedelta(seconds=seconds), label)
        what = "Timer" if kind == "timer" else "Reminder"
        return f"{what} set for {fmt_duration(seconds)}" + (f": {label}." if label else ".")

    def add_at(self, hour: int, minute: int, label: str) -> str:
        now = dt.datetime.now()
        target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if target <= now:
            target += dt.timedelta(days=1)
        self.add("reminder", target, label)
        return f"Reminder set for {When(target, True).spoken()}: {label}."

    # ------------------------------------------------------------------ query / edit
    def upcoming(self, kinds=("timer", "reminder", "alarm"), limit: int = 50):
        q = ",".join("?" * len(kinds))
        with _con() as con:
            return [dict(r) for r in con.execute(
                f"SELECT * FROM timers WHERE status IN ('pending','ringing') AND kind IN ({q})"
                " ORDER BY fire_at LIMIT ?", (*kinds, limit))]

    def cancel(self, timer_id: int) -> bool:
        with self._lock, _con() as con:
            return con.execute("UPDATE timers SET status='cancelled' WHERE id=? AND status IN "
                               "('pending','ringing','paused')", (timer_id,)).rowcount > 0

    def pause(self, timer_id: int) -> bool:
        """Stop the clock on a running timer, remembering how long was left."""
        with self._lock, _con() as con:
            return con.execute("UPDATE timers SET status='paused', paused_left=MAX(0, fire_at - ?) "
                               "WHERE id=? AND status='pending' AND kind='timer'", (time.time(), timer_id)).rowcount > 0

    def resume(self, timer_id: int) -> bool:
        with self._lock, _con() as con:
            return con.execute("UPDATE timers SET status='pending', fire_at=? + paused_left, anchor=? + paused_left "
                               "WHERE id=? AND status='paused'", (time.time(), time.time(), timer_id)).rowcount > 0

    def adjust(self, timer_id: int, delta_sec: int) -> bool:
        """Add or subtract seconds on an active/paused timer (floor 10s)."""
        now = time.time()
        with self._lock, _con() as con:
            row = con.execute("SELECT status, fire_at, paused_left FROM timers WHERE id=?", (timer_id,)).fetchone()
            if not row:
                return False
            st, fire_at, paused_left = row[0], float(row[1] or 0), float(row[2] or 0)
            if st == "paused":
                new_left = max(10.0, paused_left + delta_sec)
                return con.execute("UPDATE timers SET paused_left=? WHERE id=?", (new_left, timer_id)).rowcount > 0
            if st == "pending":
                new_fire = max(now + 10.0, fire_at + delta_sec)
                return con.execute("UPDATE timers SET fire_at=?, anchor=? WHERE id=?", (new_fire, new_fire, timer_id)).rowcount > 0
        return False

    def cancel_matching(self, kind: str | None = None, text: str = "", when: dt.datetime | None = None):
        """Cancel the best-matching pending item(s). Returns list of cancelled rows."""
        from rapidfuzz import fuzz
        rows = self.upcoming((kind,) if kind else ("timer", "reminder", "alarm"))
        if when:
            rows = [r for r in rows if abs(r["fire_at"] - when.timestamp()) < 90]
        if text:
            scored = [(fuzz.partial_ratio(text.lower(), r["label"].lower()), r) for r in rows]
            rows = [r for s, r in scored if s >= 70]
        for r in rows:
            self.cancel(r["id"])
        return rows

    def ringing(self):
        return ringing_row()

    def dismiss(self) -> bool:
        """The ring loop notices and reports on_alarm_end(row, 'dismissed')."""
        r = self.ringing()
        if not r:
            return False
        with self._lock:
            finish_alarm(r, "dismissed")
        return True

    def snooze(self, minutes: float | None = None) -> float:
        r = self.ringing()
        if not r:
            return 0
        minutes = minutes or config.ALARM_SNOOZE_MIN
        with self._lock:
            snooze_alarm(r, minutes)
        return minutes

    # ------------------------------------------------------------------ engine
    def _catch_up(self):
        """Handle items that came due while Delilah wasn't running."""
        now = time.time()
        with self._lock, _con() as con:
            stale = [dict(r) for r in con.execute(
                "SELECT * FROM timers WHERE status IN ('pending','ringing') AND fire_at < ?", (now - 600,))]
        for r in stale:
            if r["kind"] == "alarm":
                self._finish_alarm(r, "missed", notify=False)
            elif now - r["fire_at"] > 6 * 3600:
                self._set_status(r["id"], "missed")
            # recent reminders/timers stay pending and fire (late) on the first tick

    def _set_status(self, timer_id, status):
        with self._lock, _con() as con:
            con.execute("UPDATE timers SET status=? WHERE id=?", (status, timer_id))

    def _finish_alarm(self, r, how, notify=True):
        with self._lock:
            finish_alarm(r, how)
        if notify and self.on_alarm_end:
            self.on_alarm_end(r, how)

    def _loop(self):
        while True:
            time.sleep(0.5)
            try:
                self._tick()
            except Exception as e:
                print(f"[timers] {e}", flush=True)

    def _tick(self):
        now = time.time()
        with self._lock, _con() as con:
            due = [dict(r) for r in con.execute(
                "SELECT * FROM timers WHERE status='pending' AND fire_at <= ? ORDER BY fire_at", (now,))]
            for r in due:
                if r["kind"] == "alarm":
                    con.execute("UPDATE timers SET status='ringing' WHERE id=?", (r["id"],))
                elif r["repeat"]:
                    nxt = next_occurrence(dt.datetime.fromtimestamp(r["anchor"] or r["fire_at"]), r["repeat"])
                    con.execute("UPDATE timers SET fire_at=?, anchor=? WHERE id=?",
                                (nxt.timestamp(), nxt.timestamp(), r["id"]))
                else:
                    con.execute("UPDATE timers SET status='done', fired=1 WHERE id=?", (r["id"],))
        for r in due:
            if r["kind"] == "alarm":
                self._start_ringing(r)
            else:
                try:
                    self.on_fire(r)
                except Exception as e:
                    print(f"[timers] on_fire: {e}", flush=True)

    def _start_ringing(self, r):
        if self._ring_thread and self._ring_thread.is_alive():
            return  # one ring loop handles whichever alarm is ringing
        self._ring_thread = threading.Thread(target=self._ring, args=(r,), daemon=True, name="delilah-alarm")
        self._ring_thread.start()

    def _ring(self, r):
        if self.on_alarm:
            try:
                self.on_alarm(r)
            except Exception:
                pass
        started = time.time()
        vol = 0.35
        proc = None
        try:
            while True:
                cur = self.ringing()
                if not cur:
                    # stopped by voice or the Hub: work out how, then report once
                    now_row = get_row(r["id"]) or {}
                    how = "snoozed" if now_row.get("snoozes", 0) > r.get("snoozes", 0) else \
                        ("missed" if now_row.get("status") == "missed" else "dismissed")
                    if self.on_alarm_end:
                        self.on_alarm_end(r, how)
                    return
                if time.time() - started > config.ALARM_RING_MAX_SEC:
                    self._finish_alarm(cur, "missed")
                    return
                if proc is None or proc.poll() is not None:
                    if ALARM_SOUND.exists():
                        import audio_out
                        proc = subprocess.Popen(
                            audio_out.play_file_cmd(ALARM_SOUND, volume=min(1.0, vol)),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    vol += 0.08  # gently louder every repetition
                time.sleep(0.3)
        finally:
            if proc and proc.poll() is None:
                proc.terminate()


# ---------------------------------------------------------------------- legacy API
def parse_timer_command(text: str):
    """Return ('in', seconds, label) or ('at', (hour, minute), label) or None."""
    t = text.strip().lower()
    if not any(k in t for k in ("timer", "remind me")):
        return None
    w, rest = extract_when(text)
    if not w:
        return None
    import re
    label = re.sub(r"^(?:set (?:a |an )?)?(?:timer|remind me)(?:\s+(?:to|about|that))?\s*", "", rest, flags=re.I)
    label = label.strip(" .?!") or ("Timer finished" if "timer" in t else "Reminder")
    if w.duration:
        return ("in", w.duration, label)
    return ("at", (w.dt.hour, w.dt.minute), label)
