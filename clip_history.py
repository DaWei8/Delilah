"""Clipboard history shared by the laptop and your iPhone.

One list in Delilah's database: what you copy on the laptop (the clipboard watcher in assistant.py), what you send
from the phone (the Delilah app or a Shortcut), newest first. The pill shows the latest few, the Hub has the full
list (Clipboard page), and the phone app's Shared tab shows the same list. Everything stays on this laptop.

Kept: 300 items or 30 days, whichever comes first; pinned items are kept until you unpin them. Text that a
password manager marks as secret is never saved (see assistant.py)."""
from __future__ import annotations

import hashlib
import re
import threading
import time

import store

LIMIT = 300
MAX_AGE = 30 * 86400
MAX_CHARS = 25000
_lock = threading.Lock()
_ready = False

_SCHEMA = """
CREATE TABLE IF NOT EXISTS clip_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    digest TEXT NOT NULL UNIQUE,
    kind TEXT DEFAULT 'text',
    hint TEXT DEFAULT '',
    source TEXT DEFAULT 'laptop',
    device TEXT DEFAULT '',
    pinned INTEGER DEFAULT 0,
    at REAL NOT NULL,
    first_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS clip_history_at ON clip_history(at);
"""


def _init():
    global _ready
    if _ready:
        return
    with store.db() as con:
        con.executescript(_SCHEMA)
    _ready = True


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()


def _classify(text: str) -> tuple[str, str]:
    try:
        from smart_widgets import classify_clipboard
        return classify_clipboard(text)
    except Exception:
        return ("url", "") if re.match(r"^https?://\S+$", text) else ("text", "")


def _row(r) -> dict:
    d = dict(r)
    d.pop("digest", None)
    d["pinned"] = bool(d.get("pinned"))
    prev = " ".join(d["text"].split())
    d["preview"] = prev if len(prev) <= 140 else prev[:139] + "…"
    return d


def add(text: str, source: str = "laptop", device: str = "") -> dict | None:
    """Save a copy (newest first). Copying the same text again moves it to the top."""
    t = (text or "").strip()
    if len(t) < 1 or len(t) > MAX_CHARS:
        return None
    _init()
    now = time.time()
    dg = _digest(t)
    kind, hint = _classify(t)
    with _lock, store.db() as con:
        old = con.execute("SELECT id, source, at FROM clip_history WHERE digest=?", (dg,)).fetchone()
        if old:
            # The phone's copy lands on the laptop clipboard a moment later: keep saying it came from the phone.
            src = old["source"] if (now - old["at"] < 10 and source == "laptop") else source
            con.execute("UPDATE clip_history SET at=?, source=?, device=CASE WHEN ?='' THEN device ELSE ? END "
                        "WHERE id=?", (now, src, device, device, old["id"]))
            rid = old["id"]
        else:
            rid = con.execute("INSERT INTO clip_history (text, digest, kind, hint, source, device, at, first_at) "
                              "VALUES (?,?,?,?,?,?,?,?)", (t, dg, kind, hint, source, device, now, now)).lastrowid
        _trim(con, now)
        r = con.execute("SELECT * FROM clip_history WHERE id=?", (rid,)).fetchone()
    return _row(r) if r else None


def _trim(con, now: float):
    con.execute("DELETE FROM clip_history WHERE pinned=0 AND at < ?", (now - MAX_AGE,))
    con.execute("DELETE FROM clip_history WHERE pinned=0 AND id NOT IN "
                "(SELECT id FROM clip_history WHERE pinned=0 ORDER BY at DESC LIMIT ?)", (LIMIT,))


def items(limit: int = 100, q: str = "", kind: str = "", source: str = "") -> list[dict]:
    """Newest first; pinned ones first when listing everything."""
    _init()
    sql, args = "SELECT * FROM clip_history WHERE 1=1", []
    if q:
        sql += " AND text LIKE ?"
        args.append(f"%{q}%")
    if kind == "pinned":
        sql += " AND pinned=1"
    elif kind:
        sql += " AND kind=?"
        args.append(kind)
    if source:
        sql += " AND source=?"
        args.append(source)
    sql += " ORDER BY pinned DESC, at DESC LIMIT ?"
    args.append(int(limit))
    with store.db() as con:
        return [_row(r) for r in con.execute(sql, args)]


def recent(n: int = 6) -> list[dict]:
    """The latest copies by time (what the pill shows)."""
    _init()
    with store.db() as con:
        return [_row(r) for r in con.execute("SELECT * FROM clip_history ORDER BY at DESC LIMIT ?", (n,))]


def get(cid: int) -> dict | None:
    _init()
    with store.db() as con:
        r = con.execute("SELECT * FROM clip_history WHERE id=?", (int(cid),)).fetchone()
    return _row(r) if r else None


def version() -> str:
    """Changes whenever the list does: lets the pill, Hub and phone skip redrawing when nothing's new."""
    _init()
    with store.db() as con:
        r = con.execute("SELECT COUNT(*), COALESCE(MAX(at),0), COALESCE(SUM(pinned),0), COALESCE(MAX(id),0) "
                        "FROM clip_history").fetchone()
    return f"{r[0]}-{r[1]:.3f}-{r[2]}-{r[3]}"


def pin(cid: int, on: bool = True) -> bool:
    _init()
    with _lock, store.db() as con:
        return con.execute("UPDATE clip_history SET pinned=? WHERE id=?", (1 if on else 0, int(cid))).rowcount > 0


def remove(cid: int) -> bool:
    _init()
    with _lock, store.db() as con:
        return con.execute("DELETE FROM clip_history WHERE id=?", (int(cid),)).rowcount > 0


def clear(keep_pinned: bool = True) -> int:
    _init()
    with _lock, store.db() as con:
        return con.execute("DELETE FROM clip_history" + (" WHERE pinned=0" if keep_pinned else "")).rowcount


def stats() -> dict:
    _init()
    day = time.time() - 86400
    with store.db() as con:
        r = con.execute("SELECT COUNT(*) n, COALESCE(SUM(pinned),0) p, "
                        "COALESCE(SUM(CASE WHEN source='iphone' THEN 1 ELSE 0 END),0) ph, "
                        "COALESCE(SUM(CASE WHEN at>=? THEN 1 ELSE 0 END),0) d FROM clip_history", (day,)).fetchone()
    return {"total": r["n"], "pinned": r["p"], "from_phone": r["ph"], "today": r["d"]}


def ring_snapshot(n: int = 6) -> dict:
    """The pill's Clipboard widget: same shape as smart_widgets.ClipboardRing.snapshot()."""
    out = []
    for it in recent(n):
        prev = " ".join(it["text"].split())
        out.append({"id": it["id"], "text": it["text"], "preview": prev if len(prev) <= 54 else prev[:53] + "…",
                    "kind": it["kind"], "hint": "From iPhone" if it["source"] == "iphone" else it["hint"],
                    "ts": it["at"], "source": it["source"]})
    return {"count": stats()["total"], "items": out, "latest": out[0] if out else None}
