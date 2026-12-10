"""Delilah's local activity store (delilah.db): history of requests, events, calendar fallback.

Shared by the assistant (writer) and the Hub app (reader/editor). SQLite in WAL mode so
both processes can use it at once. Nothing here leaves the machine.
"""
import paths
import json
import sqlite3
import threading
import time
from contextlib import contextmanager

import config

DB_PATH = paths.data("delilah.db")
SCHEMA_STAMP = paths.data(".delilah_schema_v5")
paths.harden_permissions()
_lock = threading.Lock()
_tl = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    command TEXT NOT NULL,
    route TEXT DEFAULT '',          -- rule / cache / router / agent / timer / calendar ...
    actions TEXT DEFAULT '[]',      -- JSON list of {action,target}
    response TEXT DEFAULT '',
    ok INTEGER DEFAULT 1,
    duration_ms INTEGER DEFAULT 0,
    context TEXT DEFAULT ''         -- JSON snapshot (active window etc.) when it was asked
);
CREATE INDEX IF NOT EXISTS history_ts ON history(ts);
CREATE INDEX IF NOT EXISTS history_route_ts ON history(route, ts);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,             -- alarm_fired, reminder_fired, calendar_added, error ...
    detail TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS events_kind_ts ON events(kind, ts);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
CREATE TABLE IF NOT EXISTS local_events (   -- calendar fallback when GNOME Calendar isn't reachable
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    start REAL NOT NULL,
    end REAL NOT NULL,
    location TEXT DEFAULT '',
    synced INTEGER DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS memory (         -- facts Delilah was asked to remember
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS todos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    due REAL DEFAULT 0,
    priority TEXT DEFAULT 'normal',
    done INTEGER DEFAULT 0,
    source TEXT DEFAULT 'local',
    remote_id TEXT DEFAULT '',
    url TEXT DEFAULT '',
    created_at REAL NOT NULL,
    completed_at REAL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS todos_done_due ON todos(done, due);
CREATE INDEX IF NOT EXISTS todos_completed ON todos(done, completed_at);
CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    relationship TEXT DEFAULT '',
    birthday TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    profile_json TEXT DEFAULT '{}',
    interaction_count INTEGER DEFAULT 0,
    last_seen REAL DEFAULT 0,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS persona_traits (
    category TEXT NOT NULL,
    fact TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (category, fact)
);
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications_index (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    app TEXT NOT NULL,
    platform TEXT DEFAULT '',
    sender TEXT DEFAULT '',
    summary TEXT DEFAULT '',
    body TEXT DEFAULT '',
    urgency TEXT DEFAULT 'normal',
    dedup_hash TEXT DEFAULT '',
    read_state TEXT DEFAULT 'queued',
    draft_text TEXT DEFAULT '',
    draft_status TEXT DEFAULT 'none'
);
CREATE INDEX IF NOT EXISTS notif_idx_ts ON notifications_index(ts);
CREATE INDEX IF NOT EXISTS notif_idx_state ON notifications_index(read_state);
CREATE INDEX IF NOT EXISTS notif_idx_sender ON notifications_index(sender);
CREATE TABLE IF NOT EXISTS reading_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    fmt TEXT DEFAULT '',
    page_idx INTEGER DEFAULT 0,
    total_pages INTEGER DEFAULT 1,
    sent_idx INTEGER DEFAULT 0,
    last_read_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS reading_hist_ts ON reading_history(last_read_at);
"""


def _thread_conn() -> sqlite3.Connection:
    con = getattr(_tl, "con", None)
    if con is None:
        con = sqlite3.connect(DB_PATH, timeout=5, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode = WAL")
        con.execute("PRAGMA synchronous = NORMAL")
        con.execute("PRAGMA temp_store = MEMORY")
        con.execute("PRAGMA cache_size = -4000")
        con.execute("PRAGMA mmap_size = 67108864")
        _tl.con = con
    return con


@contextmanager
def db():
    con = _thread_conn()
    depth = getattr(_tl, "depth", 0)
    _tl.depth = depth + 1
    try:
        yield con
        if depth == 0 and con.in_transaction:
            con.commit()
    except Exception:
        if depth == 0 and con.in_transaction:
            try:
                con.rollback()
            except Exception:
                pass
        raise
    finally:
        _tl.depth = depth


_init_done = False


def init(force: bool = False):
    global _init_done
    if _init_done and not force:
        return
    if not force and SCHEMA_STAMP.exists() and DB_PATH.exists():
        _init_done = True
        return
    with _lock, db() as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)
        cols = {r[1] for r in con.execute("PRAGMA table_info(contacts)")}
        if "profile_json" not in cols:
            con.execute("ALTER TABLE contacts ADD COLUMN profile_json TEXT DEFAULT '{}'")
        # time-sensitive tasks: reminders fired so far, why it's due then, where it came from
        tcols = {r[1] for r in con.execute("PRAGMA table_info(todos)")}
        for col, decl in (("remind_count", "INTEGER DEFAULT 0"), ("reason", "TEXT DEFAULT ''"),
                          ("origin", "TEXT DEFAULT ''"), ("auto_due", "INTEGER DEFAULT 0"),
                          ("url", "TEXT DEFAULT ''")):
            if col not in tcols:
                con.execute(f"ALTER TABLE todos ADD COLUMN {col} {decl}")
        _backfill_todo_urls(con)
    try:                                   # tables other modules own but every page expects to find
        import activity
        activity.ensure_schema()
    except Exception as e:
        print(f"[store] activity tables: {e}", flush=True)
    try:
        SCHEMA_STAMP.write_text("v5\n", encoding="utf-8")
    except OSError:
        pass
    _init_done = True



def log_history(command: str, route: str, actions=None, response: str = "", ok: bool = True,
                duration_ms: int = 0, context: dict | None = None) -> int:
    try:
        with _lock, db() as con:
            cur = con.execute(
                "INSERT INTO history (ts, command, route, actions, response, ok, duration_ms, context)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (time.time(), command, route, json.dumps(actions or []), response[:2000],
                 int(ok), int(duration_ms), json.dumps(context or {})[:4000]))
            return cur.lastrowid
    except Exception:
        return 0


def log_event(kind: str, detail: str = ""):
    try:
        with _lock, db() as con:
            con.execute("INSERT INTO events (ts, kind, detail) VALUES (?,?,?)",
                        (time.time(), kind, detail[:2000]))
    except Exception:
        pass


def recent_history(limit: int = 6):
    with db() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM history ORDER BY id DESC LIMIT ?", (limit,))][::-1]


def remember(key: str, value: str):
    with _lock, db() as con:
        con.execute("INSERT OR REPLACE INTO memory (key, value, updated_at) VALUES (?,?,?)",
                    (key.strip().lower(), value.strip(), time.time()))


def recall_all() -> dict:
    with db() as con:
        return {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM memory ORDER BY key")}


def forget(key: str) -> bool:
    with _lock, db() as con:
        return con.execute("DELETE FROM memory WHERE key = ?", (key.strip().lower(),)).rowcount > 0


import re

_URL_EXTRACT_RE = re.compile(
    r"(?:https?://[^\s<>\"'\)\]]+|www\.[^\s<>\"'\)\]]+|"
    r"\b(?:bit\.ly|forms\.gle|tinyurl\.com|lnkd\.in|t\.co|docs\.google\.com|drive\.google\.com|"
    r"meet\.google\.com|zoom\.us|[a-z0-9-]+\.(?:edu|ac\.uk|ca|org|gov|io|co|com|ng|net))/[^\s<>\"'\)\]]+)",
    re.I,
)


def extract_url(text: str) -> str:
    """Extract first actionable URL from message or task text, normalized with https://."""
    if not text:
        return ""
    m = _URL_EXTRACT_RE.search(text)
    if not m:
        return ""
    u = m.group(0).rstrip(".,;:!?)>'\"")
    if not u.lower().startswith(("http://", "https://")):
        u = "https://" + u
    return u


def short_url_label(url: str) -> str:
    """Compact domain label for task link chips (e.g. 'dal.ca', 'forms.gle', 'linkedin.com')."""
    u = re.sub(r"^https?://(?:www\.)?", "", (url or "").strip(), flags=re.I)
    host = u.split("/", 1)[0].split("?", 1)[0].lower()
    if host == "mail.google.com":
        return "Open email"
    return host[:24] if host else "Open link"


def _backfill_todo_urls(con):
    """Populate missing `url` on existing open tasks from title/reason or same-moment notifications_index."""
    try:
        open_rows = [dict(r) for r in con.execute(
            "SELECT id, title, reason, origin, created_at FROM todos WHERE done=0 AND COALESCE(url, '')=''"
        )]
        if not open_rows:
            return
        notifs = []
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "notifications_index" in tables:
            notifs = [dict(r) for r in con.execute(
                "SELECT sender, summary, body, ts FROM notifications_index ORDER BY ts DESC LIMIT 300"
            )]
        for t in open_rows:
            found = extract_url(t.get("title", "")) or extract_url(t.get("reason", ""))
            t_ts = float(t.get("created_at") or 0.0)
            if not found and t.get("origin") and notifs and t_ts > 0:
                parts = [p.strip().lower() for p in t["origin"].split("·") if p.strip()]
                sender_q = parts[-1] if parts else ""
                if sender_q:
                    for n in notifs:
                        # Strict timestamp proximity (<= 5 min) so unrelated newer group-chat links never cross-match
                        if abs(float(n.get("ts") or 0.0) - t_ts) > 300.0:
                            continue
                        hay = f"{n.get('sender', '')} {n.get('summary', '')}".lower()
                        if sender_q in hay:
                            u = extract_url(f"{n.get('body', '')} {n.get('summary', '')}")
                            if u:
                                found = u
                                break
            if found:
                con.execute("UPDATE todos SET url=? WHERE id=?", (found, t["id"]))
    except Exception:
        pass


def add_todo(title: str, due: float = 0.0, priority: str = "normal",
             source: str = "local", remote_id: str = "", url: str = "") -> int:
    clean_url = (url or "").strip() or extract_url(title)
    with _lock, db() as con:
        cur = con.execute(
            "INSERT INTO todos (title, due, priority, done, source, remote_id, url, created_at)"
            " VALUES (?,?,?,0,?,?,?,?)",
            (title.strip(), float(due or 0.0), priority, source, remote_id, clean_url, time.time()))
        return cur.lastrowid


def list_todos(include_done: bool = False) -> list[dict]:
    where = "" if include_done else "WHERE done = 0 "
    with db() as con:
        return [dict(r) for r in con.execute(
            f"SELECT * FROM todos {where}"
            "ORDER BY done ASC, CASE WHEN due > 0 THEN 0 ELSE 1 END, due ASC, id DESC"
        )]


def complete_todo(todo_id: int | None = None, query: str = "") -> dict | None:
    now = time.time()
    with _lock, db() as con:
        if todo_id is not None:
            row = con.execute("SELECT * FROM todos WHERE id = ?", (int(todo_id),)).fetchone()
            if not row:
                return None
            con.execute("UPDATE todos SET done = 1, completed_at = ? WHERE id = ?", (now, row["id"]))
            d = dict(row)
            d["done"] = 1
            d["completed_at"] = now
            return d
        rows = [dict(r) for r in con.execute("SELECT * FROM todos WHERE done = 0")]
        if not rows or not query.strip():
            return None
        from rapidfuzz import fuzz
        ql = query.strip().lower()
        scored = sorted(
            ((max(fuzz.partial_ratio(ql, r["title"].lower()), fuzz.token_set_ratio(ql, r["title"].lower())), r)
             for r in rows),
            key=lambda x: -x[0],
        )
        if scored[0][0] < 70:
            return None
        best = scored[0][1]
        con.execute("UPDATE todos SET done = 1, completed_at = ? WHERE id = ?", (now, best["id"]))
        best["done"] = 1
        best["completed_at"] = now
        return best


def update_todo(todo_id: int, **fields) -> bool:
    """Change a task. A new due time restarts its reminders."""
    allowed = {"title", "due", "priority", "reason", "origin", "auto_due", "remind_count", "url"}
    fields = {k: v for k, v in fields.items() if k in allowed}
    if "due" in fields and "remind_count" not in fields:
        fields["remind_count"] = 0
    if not fields:
        return False
    with _lock, db() as con:
        sets = ", ".join(f"{k}=?" for k in fields)
        return con.execute(f"UPDATE todos SET {sets} WHERE id=?", list(fields.values()) + [int(todo_id)]).rowcount > 0


def delete_todo(todo_id: int) -> bool:
    with _lock, db() as con:
        return con.execute("DELETE FROM todos WHERE id = ?", (int(todo_id),)).rowcount > 0


def add_todo_unique(title: str, due: float = 0.0, priority: str = "normal",
                    source: str = "link", remote_id: str = "", url: str = "") -> int | None:
    """Add a todo only if an open todo with the same remote_id or title doesn't already exist."""
    key = (remote_id or title).strip()
    clean_url = (url or "").strip() or extract_url(title)
    with _lock, db() as con:
        if remote_id:
            row = con.execute(
                "SELECT id FROM todos WHERE done = 0 AND remote_id = ?", (key,)
            ).fetchone()
        else:
            row = con.execute(
                "SELECT id FROM todos WHERE done = 0 AND LOWER(title) = LOWER(?)", (title.strip(),)
            ).fetchone()
        if row:
            return None
        cur = con.execute(
            "INSERT INTO todos (title, due, priority, done, source, remote_id, url, created_at)"
            " VALUES (?,?,?,0,?,?,?,?)",
            (title.strip(), float(due or 0.0), priority, source, remote_id.strip(), clean_url, time.time()),
        )
        return cur.lastrowid


def upsert_contact(name: str, relationship: str = "", birthday: str = "", notes: str = ""):
    now = time.time()
    clean = name.strip()
    if not clean:
        return
    with _lock, db() as con:
        row = con.execute("SELECT * FROM contacts WHERE name = ? COLLATE NOCASE", (clean,)).fetchone()
        if row:
            rel = relationship.strip() or row["relationship"]
            bday = birthday.strip() or row["birthday"]
            merged_notes = row["notes"]
            if notes.strip() and notes.strip().lower() not in (merged_notes or "").lower():
                merged_notes = f"{merged_notes}; {notes.strip()}".strip("; ")
            con.execute(
                "UPDATE contacts SET relationship = ?, birthday = ?, notes = ?, updated_at = ? WHERE id = ?",
                (rel, bday, merged_notes, now, row["id"]),
            )
        else:
            con.execute(
                "INSERT INTO contacts (name, relationship, birthday, notes, interaction_count, last_seen, updated_at)"
                " VALUES (?,?,?,?,1,?,?)",
                (clean, relationship.strip(), birthday.strip(), notes.strip(), now, now),
            )


def bump_contact_interaction(name: str):
    clean = name.strip()
    if not clean:
        return
    with _lock, db() as con:
        con.execute(
            "UPDATE contacts SET interaction_count = interaction_count + 1, last_seen = ? WHERE name = ? COLLATE NOCASE",
            (time.time(), clean),
        )


def get_contact(name: str) -> dict | None:
    with db() as con:
        row = con.execute("SELECT * FROM contacts WHERE name = ? COLLATE NOCASE", (name.strip(),)).fetchone()
        if row:
            return dict(row)
        row = con.execute(
            "SELECT * FROM contacts WHERE name LIKE ? COLLATE NOCASE ORDER BY interaction_count DESC LIMIT 1",
            (f"%{name.strip()}%",),
        ).fetchone()
        return dict(row) if row else None


def list_contacts(limit: int = 30) -> list[dict]:
    with db() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM contacts ORDER BY interaction_count DESC, name ASC LIMIT ?", (limit,)
        )]


def delete_contact(contact_id: int) -> bool:
    with _lock, db() as con:
        return con.execute("DELETE FROM contacts WHERE id = ?", (int(contact_id),)).rowcount > 0


def save_contact_profile(name: str, profile: dict, relationship: str = "",
                         birthday: str = "", notes: str = "") -> dict:
    """Upsert a contact with a full JSON knowledge-base profile and return the saved row."""
    now = time.time()
    clean = name.strip()
    rel = (relationship or profile.get("relationship") or "").strip()
    bday = (birthday or profile.get("birthday") or "").strip()
    nts = (notes or profile.get("notes") or "").strip()
    pjson = json.dumps(profile, ensure_ascii=False)
    with _lock, db() as con:
        row = con.execute("SELECT * FROM contacts WHERE name = ? COLLATE NOCASE", (clean,)).fetchone()
        if row:
            con.execute(
                "UPDATE contacts SET relationship=?, birthday=?, notes=?, profile_json=?, updated_at=? WHERE id=?",
                (rel or row["relationship"], bday or row["birthday"], nts or row["notes"], pjson, now, row["id"]),
            )
            cid = row["id"]
        else:
            cur = con.execute(
                "INSERT INTO contacts (name, relationship, birthday, notes, profile_json, interaction_count, last_seen, updated_at)"
                " VALUES (?,?,?,?,?,1,?,?)",
                (clean, rel, bday, nts, pjson, now, now),
            )
            cid = cur.lastrowid
        saved = dict(con.execute("SELECT * FROM contacts WHERE id = ?", (cid,)).fetchone())
    return saved


def delete_contact(contact_id: int) -> bool:
    with _lock, db() as con:
        return con.execute("DELETE FROM contacts WHERE id = ?", (int(contact_id),)).rowcount > 0


def save_contact_profile(name: str, profile: dict, relationship: str = "",
                         birthday: str = "", notes: str = "") -> dict:
    """Upsert a contact with a full JSON knowledge-base profile and return the saved row."""
    now = time.time()
    clean = name.strip()
    rel = (relationship or profile.get("relationship") or "").strip()
    bday = (birthday or profile.get("birthday") or "").strip()
    nts = (notes or profile.get("notes") or "").strip()
    pjson = json.dumps(profile, ensure_ascii=False)
    with _lock, db() as con:
        row = con.execute("SELECT * FROM contacts WHERE name = ? COLLATE NOCASE", (clean,)).fetchone()
        if row:
            con.execute(
                "UPDATE contacts SET relationship=?, birthday=?, notes=?, profile_json=?, updated_at=? WHERE id=?",
                (rel or row["relationship"], bday or row["birthday"], nts or row["notes"], pjson, now, row["id"]),
            )
            cid = row["id"]
        else:
            cur = con.execute(
                "INSERT INTO contacts (name, relationship, birthday, notes, profile_json, interaction_count, last_seen, updated_at)"
                " VALUES (?,?,?,?,?,1,?,?)",
                (clean, rel, bday, nts, pjson, now, now),
            )
            cid = cur.lastrowid
        saved = dict(con.execute("SELECT * FROM contacts WHERE id = ?", (cid,)).fetchone())
    return saved


def add_trait(category: str, fact: str):
    cat = category.strip().lower()
    val = fact.strip()
    if not cat or not val:
        return
    with _lock, db() as con:
        con.execute(
            "INSERT INTO persona_traits (category, fact, updated_at) VALUES (?,?,?)"
            " ON CONFLICT(category, fact) DO UPDATE SET updated_at = excluded.updated_at",
            (cat, val, time.time()),
        )


def list_traits(limit: int = 40) -> list[dict]:
    with db() as con:
        return [dict(r) for r in con.execute(
            "SELECT category, fact FROM persona_traits ORDER BY updated_at DESC LIMIT ?", (limit,)
        )]


_settings_cache: dict[str, str | None] = {}
_settings_dv: int | None = None


def get_setting(key: str, default: str = "") -> str:
    global _settings_dv
    try:
        with db() as con:
            dv = con.execute("PRAGMA data_version").fetchone()[0]
            if dv != _settings_dv:
                _settings_cache.clear()
                _settings_dv = dv
            if key in _settings_cache:
                val = _settings_cache[key]
                return val if val is not None else default
            row = con.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
            val = row["value"] if row else None
            _settings_cache[key] = val
            return val if val is not None else default
    except Exception:
        return default


def set_setting(key: str, value: str):
    ks, vs = str(key), str(value)
    with _lock, db() as con:
        con.execute(
            "INSERT INTO app_settings (key, value, updated_at) VALUES (?,?,?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (ks, vs, time.time()),
        )
        _settings_cache[ks] = vs


def index_notification(app: str, platform: str, sender: str, summary: str, body: str,
                       urgency: str = "normal", read_state: str = "queued", dedup_hash: str = "") -> int:
    prune_notifications()
    try:
        with _lock, db() as con:
            cur = con.execute(
                "INSERT INTO notifications_index"
                " (ts, app, platform, sender, summary, body, urgency, dedup_hash, read_state)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    time.time(),
                    (app or "")[:120],
                    (platform or "")[:80],
                    (sender or "")[:160],
                    (summary or "")[:300],
                    (body or "")[:2000],
                    (urgency or "normal")[:24],
                    (dedup_hash or "")[:64],
                    (read_state or "queued")[:24],
                ),
            )
            return int(cur.lastrowid or 0)
    except Exception:
        return 0


def update_notification_index(notif_id: int, *, read_state: str | None = None, urgency: str | None = None,
                              draft_text: str | None = None, draft_status: str | None = None):
    if not notif_id:
        return
    sets, params = [], []
    for col, val in (("read_state", read_state), ("urgency", urgency),
                     ("draft_text", draft_text), ("draft_status", draft_status)):
        if val is not None:
            sets.append(f"{col} = ?")
            params.append(val[:2000] if col == "draft_text" else val)
    if not sets:
        return
    params.append(int(notif_id))
    try:
        with _lock, db() as con:
            con.execute(f"UPDATE notifications_index SET {', '.join(sets)} WHERE id = ?", params)
    except Exception:
        pass


def find_cached_draft(platform: str, sender: str, dedup_hash: str, max_age_sec: float = 1800.0) -> str:
    if not dedup_hash:
        return ""
    cutoff = time.time() - max_age_sec
    try:
        with db() as con:
            row = con.execute(
                "SELECT draft_text FROM notifications_index"
                " WHERE platform = ? AND sender = ? COLLATE NOCASE AND dedup_hash = ?"
                " AND draft_status = 'cached' AND draft_text != '' AND ts >= ?"
                " ORDER BY id DESC LIMIT 1",
                (platform or "", sender or "", dedup_hash, cutoff),
            ).fetchone()
            return (row["draft_text"] or "").strip() if row else ""
    except Exception:
        return ""


_last_notif_prune = 0.0


def prune_notifications(max_age_hours: float | None = None, force: bool = False) -> int:
    """Delete indexed notifications older than NOTIFICATION_KEEP_HOURS (default 24). Runs at most
    every 5 minutes unless forced. Returns how many were deleted."""
    global _last_notif_prune
    now = time.time()
    if not force and now - _last_notif_prune < 300:
        return 0
    _last_notif_prune = now
    hours = float(max_age_hours if max_age_hours is not None else getattr(config, "NOTIFICATION_KEEP_HOURS", 24))
    if hours <= 0:
        return 0
    try:
        with _lock, db() as con:
            cur = con.execute("DELETE FROM notifications_index WHERE ts < ?", (now - hours * 3600,))
            return int(cur.rowcount or 0)
    except Exception:
        return 0


def list_notifications_index(limit: int = 50, read_state: str = "") -> list[dict]:
    prune_notifications()
    try:
        with db() as con:
            if read_state:
                rows = con.execute(
                    "SELECT * FROM notifications_index WHERE read_state = ? ORDER BY id DESC LIMIT ?",
                    (read_state, int(limit)),
                ).fetchall()
            else:
                rows = con.execute(
                    "SELECT * FROM notifications_index ORDER BY id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            return [dict(r) for r in rows]
    except Exception:
        return []


def clear_notifications_index() -> int:
    try:
        with _lock, db() as con:
            n = con.execute("SELECT COUNT(*) FROM notifications_index").fetchone()[0]
            con.execute("DELETE FROM notifications_index")
            return int(n or 0)
    except Exception:
        return 0


def save_reading_progress(path: str, title: str, fmt: str, page_idx: int, total_pages: int, sent_idx: int = 0):
    try:
        with _lock, db() as con:
            con.execute(
                "INSERT INTO reading_history (path, title, fmt, page_idx, total_pages, sent_idx, last_read_at)"
                " VALUES (?,?,?,?,?,?,?)"
                " ON CONFLICT(path) DO UPDATE SET"
                " title=excluded.title, fmt=excluded.fmt, page_idx=excluded.page_idx,"
                " total_pages=excluded.total_pages, sent_idx=excluded.sent_idx, last_read_at=excluded.last_read_at",
                (str(path), str(title)[:200], str(fmt)[:16], int(page_idx), max(1, int(total_pages)), int(sent_idx), time.time()),
            )
    except Exception:
        pass


def get_reading_progress(path: str) -> dict | None:
    try:
        with db() as con:
            r = con.execute("SELECT * FROM reading_history WHERE path = ? LIMIT 1", (str(path),)).fetchone()
            return dict(r) if r else None
    except Exception:
        return None


def list_reading_history(limit: int = 30) -> list[dict]:
    try:
        with db() as con:
            return [dict(r) for r in con.execute(
                "SELECT * FROM reading_history ORDER BY last_read_at DESC LIMIT ?", (int(limit),)
            )]
    except Exception:
        return []


init()
