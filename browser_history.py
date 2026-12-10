"""Which website a browser window is showing, from the browser's own history (read-only, local).

Window titles don't carry the address ("He Lent His Magic to the Hero… - Brave"), but the
browser's history file maps every page title it has shown to its URL. A private copy of that file
is read (never the live one, never written), at most every few minutes."""
import paths
import glob
import os
import re
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import config

_HOME = Path.home()
_CHROMIUM = ["~/.config/BraveSoftware/Brave-Browser/*/History", "~/.config/google-chrome/*/History",
             "~/.config/chromium/*/History", "~/.var/app/com.brave.Browser/config/BraveSoftware/Brave-Browser/*/History"]
_GECKO = ["~/.var/app/app.zen_browser.zen/.zen/*/places.sqlite", "~/.zen/*/places.sqlite",
          "~/.mozilla/firefox/*/places.sqlite", "~/snap/firefox/common/.mozilla/firefox/*/places.sqlite"]
_CACHE = paths.cache("history")
_REFRESH = 240.0

_lock = threading.Lock()
_index: dict[str, str] = {}          # normalised title -> url
_stamp: dict[str, float] = {}        # source file -> mtime when indexed
_last_check = 0.0

_PREFIX = re.compile(r"^\(\d+\)\s*")
_SUFFIX = re.compile(r"\s+[—–-]\s+(?:brave|google chrome|chromium|mozilla firefox|zen browser|zen)$", re.I)


def norm(title: str) -> str:
    t = _PREFIX.sub("", (title or "").strip())
    t = _SUFFIX.sub("", t)
    t = t.replace("…", "").strip().lower()
    return re.sub(r"\s+", " ", t)


def _files() -> list[tuple[str, str]]:
    out = []
    for pat in _CHROMIUM:
        out += [(f, "chromium") for f in glob.glob(os.path.expanduser(pat))]
    for pat in _GECKO:
        out += [(f, "gecko") for f in glob.glob(os.path.expanduser(pat))]
    return out


def _load(src: str, kind: str):
    _CACHE.mkdir(parents=True, exist_ok=True)
    os.chmod(_CACHE, 0o700)
    dst = _CACHE / (re.sub(r"\W+", "_", src)[-80:] + ".db")
    shutil.copyfile(src, dst)
    for ext in ("-wal",):
        if os.path.exists(src + ext):
            shutil.copyfile(src + ext, str(dst) + ext)
    con = sqlite3.connect(f"file:{dst}?mode=ro", uri=True, timeout=2)
    try:
        q = ("SELECT title, url FROM urls WHERE title != '' ORDER BY last_visit_time DESC LIMIT 40000"
             if kind == "chromium" else
             "SELECT title, url FROM moz_places WHERE title IS NOT NULL AND title != '' "
             "ORDER BY last_visit_date DESC LIMIT 40000")
        rows = con.execute(q).fetchall()
    finally:
        con.close()
    for title, url in reversed(rows):        # newest wins
        _index[norm(title)] = url


def _refresh(force=False):
    global _last_check
    now = time.time()
    if not force and now - _last_check < _REFRESH:
        return
    _last_check = now
    for src, kind in _files():
        try:
            m = os.path.getmtime(src)
            if _stamp.get(src) == m:
                continue
            _load(src, kind)
            _stamp[src] = m
        except Exception as e:
            print(f"[history] {src}: {e}", flush=True)


def lookup(title: str) -> str | None:
    """URL of the page with this window title, or None."""
    key = norm(title)
    if len(key) < 3:
        return None
    with _lock:
        url = _index.get(key)
        if url is None:
            _refresh()
            url = _index.get(key)
        if url is None and len(key) >= 8:
            # labels are often shortened ("He Lent His Magic to the Hero Who Betrayed…") or lost the
            # site ("korean movie from 2010" for "... - Google Search")
            pre = [u for t, u in _index.items() if t.startswith(key)]
            url = pre[-1] if pre else None
    return url


def describe(url: str) -> str:
    """'youtube.com watch' / 'google.com search: <query>' — a short context string for the classifier."""
    try:
        u = urlparse(url)
    except Exception:
        return ""
    host = (u.hostname or "").removeprefix("www.").removeprefix("m.")
    bits = [host]
    path = u.path.strip("/").split("/")[0] if u.path else ""
    if path:
        bits.append(path[:24])
    q = parse_qs(u.query).get("q") or parse_qs(u.query).get("search_query")
    if q:
        bits.append("search")
    return " ".join(bits)
