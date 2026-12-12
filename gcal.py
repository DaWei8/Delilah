"""Cross-platform Calendar access for Delilah (macOS, Windows, and Linux).

Backends supported automatically:
  1. Direct Google Calendar OAuth2 API (`google_sync.py`) — full two-way sync on macOS, Windows, and Linux.
  2. Google Calendar Secret iCal (`.ics`) feed configured in `google_account.py` — zero-API-key read sync on
     macOS, Windows, and Linux, paired with Delilah's local SQLite calendar (`My Calendar`) for new events.
  3. GNOME Calendar / Evolution Data Server via `calendar_bridge.py` on Linux GNOME desktops.
  4. Built-in local SQLite calendar (`delilah.db` -> `local_events`) so adding, moving, and deleting events
     works 100% offline on every OS even before connecting a Google account.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import subprocess
import sys
import time

import config
import paths
import store

BRIDGE = config.BASE / "calendar_bridge.py"
CHOICE_FILE = config.USER_CONFIG.parent / "calendar.json"   # Hub's "new events go to" choice
LOCAL_CAL_NAME = "My Calendar"

_cache: dict = {"t": 0.0, "key": None, "val": None}
_status_cache: dict = {"t": 0.0, "val": None}
_ical_cache: dict[str, tuple[float, list[dict]]] = {}


def invalidate_cache():
    _cache.update(t=0.0, key=None, val=None)
    _status_cache.update(t=0.0, val=None)
    _ical_cache.clear()


def _has_linux_eds_bridge() -> bool:
    return sys.platform.startswith("linux") and os.path.exists("/usr/bin/python3")


import os  # noqa: E402


def write_calendar() -> str:
    """Calendar new events go to: the Hub choice, else config.CALENDAR_NAME, else '' (auto)."""
    try:
        name = json.loads(CHOICE_FILE.read_text(encoding="utf-8")).get("calendar", "")
        if name:
            return name
    except Exception:
        pass
    return config.CALENDAR_NAME


def set_write_calendar(name: str):
    CHOICE_FILE.parent.mkdir(parents=True, exist_ok=True)
    CHOICE_FILE.write_text(json.dumps({"calendar": name}), encoding="utf-8")
    _status_cache["t"] = 0


def _target_args() -> dict:
    return {"calendar": write_calendar(), "prefer": "google" if config.CALENDAR_PREFER_GOOGLE else ""}


# ---------------------------------------------------------------------------
# Lightweight stdlib iCal (.ics) reader for Google Calendar Secret iCal URLs
# ---------------------------------------------------------------------------
def _parse_ics_dt(val: str, tz_hint: str = "") -> tuple[float | None, bool]:
    v = (val or "").strip()
    if not v:
        return None, False
    if re.fullmatch(r"\d{8}", v):
        d = dt.date(int(v[0:4]), int(v[4:6]), int(v[6:8]))
        return dt.datetime.combine(d, dt.time()).timestamp(), True
    m = re.match(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})(Z?)$", v)
    if not m:
        return None, False
    y, mo, da, hh, mm, ss, z = m.groups()
    if z == "Z":
        return dt.datetime(int(y), int(mo), int(da), int(hh), int(mm), int(ss), tzinfo=dt.timezone.utc).timestamp(), False
    if tz_hint:
        try:
            from zoneinfo import ZoneInfo
            return dt.datetime(int(y), int(mo), int(da), int(hh), int(mm), int(ss), tzinfo=ZoneInfo(tz_hint)).timestamp(), False
        except Exception:
            pass
    return dt.datetime(int(y), int(mo), int(da), int(hh), int(mm), int(ss)).timestamp(), False


def _unescape_ics(s: str) -> str:
    return (
        (s or "")
        .replace("\\n", "\n")
        .replace("\\N", "\n")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\\\", "\\")
        .strip()
    )


def _fetch_ical_events(url: str, cal_label: str, start: float, end: float) -> list[dict]:
    now = time.time()
    cached = _ical_cache.get(url)
    if cached and (now - cached[0]) < 300:
        raw_events = cached[1]
    else:
        try:
            import urllib.request
            req = urllib.request.Request(url, headers={"User-Agent": "Delilah/1.0"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                text = resp.read().decode("utf-8", errors="replace")
        except Exception:
            raw_events = cached[1] if cached else []
        else:
            # Unfold RFC 5545 continuation lines
            unfolded: list[str] = []
            for line in text.splitlines():
                if line.startswith((" ", "\t")) and unfolded:
                    unfolded[-1] += line[1:]
                else:
                    unfolded.append(line)
            raw_events = []
            in_ev = False
            cur: dict[str, tuple[str, str]] = {}
            for line in unfolded:
                if line == "BEGIN:VEVENT":
                    in_ev = True
                    cur = {}
                    continue
                if line == "END:VEVENT":
                    in_ev = False
                    st_val, st_params = cur.get("DTSTART", ("", ""))
                    en_val, en_params = cur.get("DTEND", ("", ""))
                    tz_m = re.search(r"TZID=([^;:]+)", st_params)
                    s_ts, all_day = _parse_ics_dt(st_val, tz_m.group(1) if tz_m else "")
                    if s_ts is not None:
                        tz_e = re.search(r"TZID=([^;:]+)", en_params)
                        e_ts, _ = _parse_ics_dt(en_val, tz_e.group(1) if tz_e else "")
                        if e_ts is None:
                            e_ts = s_ts + (86400 if all_day else 3600)
                        uid = _unescape_ics(cur.get("UID", ("", ""))[0]) or f"ics-{int(s_ts)}"
                        summary = _unescape_ics(cur.get("SUMMARY", ("", ""))[0]) or "(Busy)"
                        loc = _unescape_ics(cur.get("LOCATION", ("", ""))[0])
                        desc = _unescape_ics(cur.get("DESCRIPTION", ("", ""))[0])
                        vid_m = re.search(r"https://(?:meet\.google\.com|[\w.-]*zoom\.us|teams\.microsoft\.com)/\S+",
                                          f"{loc} {desc}")
                        raw_events.append({
                            "uid": f"ical:{uid}",
                            "title": summary,
                            "start": s_ts,
                            "end": e_ts,
                            "location": loc,
                            "calendar": cal_label,
                            "all_day": all_day,
                            "video_url": vid_m.group(0).rstrip(">).,") if vid_m else "",
                        })
                    continue
                if in_ev and ":" in line:
                    kpart, val = line.split(":", 1)
                    base_k = kpart.split(";", 1)[0].upper()
                    params = kpart.split(";", 1)[1] if ";" in kpart else ""
                    if base_k in ("DTSTART", "DTEND", "SUMMARY", "LOCATION", "DESCRIPTION", "UID", "STATUS"):
                        cur[base_k] = (val, params)
            _ical_cache[url] = (now, raw_events)

    return [e for e in raw_events if e["start"] < end and e["end"] >= start]


def _local_ical_sources() -> list[dict]:
    try:
        import google_account
        return [r for r in google_account.local_accounts() if r.get("ical_url")]
    except Exception:
        return []


def status(max_age: float = 30) -> dict:
    """{"google": bool, "accounts": [...], "calendars": [...], "write_target": {...}} (cached)."""
    if _status_cache["val"] is not None and time.time() - _status_cache["t"] < max_age:
        return _status_cache["val"]

    accounts: list[str] = []
    calendars: list[dict] = []
    google_on = False
    eds_ok = False

    # 1. Linux Evolution Data Server / GNOME Calendar (when available)
    if _has_linux_eds_bridge():
        res = _call("accounts", _target_args())
        if res.get("ok"):
            eds_ok = True
            google_on = bool(res.get("google"))
            accounts.extend(res.get("accounts") or [])
            calendars.extend(res.get("calendars") or [])

    # 2. Cross-platform Google Calendar OAuth2 API
    try:
        import google_sync
        if google_sync.is_connected():
            oa_cals = google_sync.oauth_calendars()
            em = google_sync.connected_email()
            if em and em not in accounts:
                accounts.append(em)
            existing_names = {c.get("name") for c in calendars}
            for c in oa_cals:
                if c["name"] not in existing_names:
                    calendars.append(c)
                    existing_names.add(c["name"])
            if oa_cals or em:
                google_on = True
    except Exception:
        pass

    # 3. Cross-platform Google Calendar iCal feeds + connected Gmail accounts
    gmail_only_emails: list[str] = []
    try:
        import google_account
        for r in google_account.local_accounts():
            em = r["email"]
            if r.get("ical_url"):
                google_on = True
                if em not in accounts:
                    accounts.append(em)
                if not any(c.get("name") == em for c in calendars):
                    calendars.append({"name": em, "provider": "google", "readonly": True})
            elif em not in accounts and em not in gmail_only_emails:
                gmail_only_emails.append(em)
    except Exception:
        pass

    # 4. Always provide a working writable local calendar when no writable system calendar is active
    has_writable = any(not c.get("readonly") for c in calendars)
    if not has_writable:
        calendars.append({"name": LOCAL_CAL_NAME, "provider": "local", "writable": True})

    chosen = write_calendar()
    writable_cals = [c for c in calendars if not c.get("readonly")]
    write_tgt = next((c for c in writable_cals if chosen and c["name"] == chosen), None)
    if not write_tgt:
        write_tgt = next((c for c in writable_cals if c.get("provider") == "google"), None) or (
            writable_cals[0] if writable_cals else {"name": LOCAL_CAL_NAME, "provider": "local"}
        )

    st = {
        "ok": True,
        "google": google_on,
        "accounts": accounts,
        "gmail_only": gmail_only_emails,
        "calendars": calendars,
        "write_target": write_tgt,
        "eds": eds_ok,
    }
    _status_cache.update(t=time.time(), val=st)
    return st


def can_raise_windows() -> bool:
    """True once Delilah's GNOME extension with ActivateWindow is loaded (Linux GNOME only)."""
    if not sys.platform.startswith("linux") or not shutil.which("gdbus"):
        return False
    try:
        out = subprocess.run(
            ["gdbus", "introspect", "--session", "--dest", "org.delilah.Context", "--object-path", "/org/delilah/Context"],
            capture_output=True, text=True, timeout=2,
        ).stdout
        return "ActivateWindow" in out
    except Exception:
        return False


def connect_google() -> bool:
    """On GNOME Linux, open GNOME Online Accounts and return True; on macOS/Windows/other Linux return False
    so the Hub opens Delilah's built-in Google connection sheet instead."""
    _status_cache["t"] = 0
    import google_account
    if not google_account.has_gnome_online_accounts():
        return False
    try:
        subprocess.Popen(
            ["gnome-control-center", "online-accounts"],
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return False

    def _raise():
        import time as _t
        for _ in range(12):
            _t.sleep(0.5)
            try:
                out = subprocess.run(
                    ["gdbus", "call", "--session", "--dest", "org.delilah.Context", "--object-path",
                     "/org/delilah/Context", "--method", "org.delilah.Context.ActivateWindow",
                     "0", "org.gnome.settings", "Online Accounts"],
                    capture_output=True, text=True, timeout=2).stdout
            except Exception:
                return
            if not out or "('',)" not in out.replace(" ", ""):
                return
    import threading
    threading.Thread(target=_raise, daemon=True).start()
    return True


def free_slots(start: float, end: float, min_minutes: int = 30) -> list[tuple[float, float]]:
    """Gaps of at least `min_minutes` between timed events in [start, end)."""
    busy = sorted((max(start, e["start"]), min(end, e["end"] or e["start"] + 1800))
                  for e in list_events(start, end) if not e.get("all_day") and e.get("start") is not None)
    out, cur = [], start
    for b0, b1 in busy:
        if b0 - cur >= min_minutes * 60:
            out.append((cur, b0))
        cur = max(cur, b1)
    if end - cur >= min_minutes * 60:
        out.append((cur, end))
    return out


def _call(cmd: str, payload: dict | None = None, timeout: float = 15):
    if not _has_linux_eds_bridge():
        return {"ok": False, "error": f"Native calendar bridge is Linux-only ({paths.os_label()})"}
    try:
        out = subprocess.run(["/usr/bin/python3", str(BRIDGE), cmd, json.dumps(payload or {})],
                             capture_output=True, text=True, timeout=timeout)
        return json.loads(out.stdout.strip().splitlines()[-1])
    except Exception as e:
        return {"ok": False, "error": str(e)}


def add_event(title: str, start: float, end: float, location: str = "", alarm_min: int | None = None,
              all_day: bool = False) -> dict:
    alarm_min = config.CALENDAR_DEFAULT_ALERT_MIN if alarm_min is None else alarm_min
    chosen = write_calendar()

    # 1. Direct Google OAuth2 Calendar API (works on macOS, Windows, Linux)
    try:
        import google_sync
        if google_sync.is_connected() and chosen != LOCAL_CAL_NAME:
            oa = google_sync.add_oauth_event(title, start, end, location=location, all_day=all_day, calendar_name=chosen)
            if oa.get("ok"):
                store.log_event("calendar_added", f"{title} @ {time.ctime(start)} -> {oa.get('calendar')}")
                _cache["t"] = 0
                return oa
    except Exception:
        pass

    # 2. GNOME Calendar / Evolution Data Server on Linux
    if _has_linux_eds_bridge():
        res = _call("add", {"title": title, "start": start, "end": end, "location": location,
                            "alarm_min": alarm_min, "all_day": all_day, **_target_args()})
        if res.get("ok"):
            store.log_event("calendar_added", f"{title} @ {time.ctime(start)} -> {res.get('calendar')}")
            _cache["t"] = 0
            sync_pending()
            return res

    # 3. Local SQLite calendar (primary calendar on macOS/Windows when OAuth isn't used, offline fallback on Linux)
    with store.db() as con:
        con.execute("INSERT INTO local_events (title, start, end, location, created_at) VALUES (?,?,?,?,?)",
                    (title, start, end, location, time.time()))
    _cache["t"] = 0
    is_linux_offline = _has_linux_eds_bridge()
    store.log_event("calendar_local", f"{title} @ {time.ctime(start)}")
    return {"ok": True, "local": is_linux_offline, "calendar": LOCAL_CAL_NAME}


def list_events(start: float, end: float) -> list[dict]:
    key = (int(start // 60), int(end // 60))
    if _cache["key"] == key and time.time() - _cache["t"] < 60:
        return _cache["val"]

    events: list[dict] = []
    seen_keys: set[tuple[str, int]] = set()

    # 1. Linux EDS events
    if _has_linux_eds_bridge():
        res = _call("list", {"start": start, "end": end})
        for e in (res.get("events", []) if res.get("ok") else []):
            events.append(e)
            seen_keys.add(((e.get("title") or "").strip().lower(), int((e.get("start") or 0) // 60)))

    # 2. Google OAuth2 Calendar API events
    try:
        import google_sync
        if google_sync.is_connected():
            for e in google_sync.list_oauth_events(start, end):
                sig = ((e.get("title") or "").strip().lower(), int((e.get("start") or 0) // 60))
                if sig not in seen_keys:
                    events.append(e)
                    seen_keys.add(sig)
    except Exception:
        pass

    # 3. Google Calendar Secret iCal (.ics) feed events
    for src in _local_ical_sources():
        for e in _fetch_ical_events(src["ical_url"], src["email"], start, end):
            sig = ((e.get("title") or "").strip().lower(), int((e.get("start") or 0) // 60))
            if sig not in seen_keys:
                events.append(e)
                seen_keys.add(sig)

    # 4. Local SQLite calendar events
    with store.db() as con:
        for r in con.execute("SELECT * FROM local_events WHERE synced=0 AND start < ? AND end >= ?", (end, start)):
            events.append({
                "uid": f"local-{r['id']}",
                "title": r["title"],
                "start": r["start"],
                "end": r["end"],
                "location": r["location"],
                "calendar": LOCAL_CAL_NAME,
                "all_day": bool((r["end"] - r["start"]) >= 86400 and dt.datetime.fromtimestamp(r["start"]).time() == dt.time()),
            })

    events.sort(key=lambda e: e["start"])
    _cache.update(t=time.time(), key=key, val=events)
    return events


def delete_event(uid: str, calendar: str = "") -> bool:
    _cache["t"] = 0
    if uid.startswith("local-"):
        with store.db() as con:
            return con.execute("DELETE FROM local_events WHERE id=?", (int(uid[6:]),)).rowcount > 0
    if uid.startswith("gcal:"):
        import google_sync
        return google_sync.delete_oauth_event(uid)
    if uid.startswith("ical:"):
        return False
    return bool(_call("delete", {"uid": uid, "calendar": calendar}).get("ok"))


def move_event(uid: str, calendar: str, start: float, end: float, all_day: bool = False,
               rid: float | None = None) -> tuple[bool, str]:
    """New time for one event (dragged on the Planner). (ok, why_not)."""
    _cache["t"] = 0
    if uid.startswith("local-"):
        with store.db() as con:
            n = con.execute("UPDATE local_events SET start=?, end=? WHERE id=?", (start, end, int(uid[6:]))).rowcount
        return (n > 0, "" if n else "event not found")
    if uid.startswith("gcal:"):
        import google_sync
        return google_sync.move_oauth_event(uid, start, end, all_day=all_day)
    if uid.startswith("ical:"):
        return False, "readonly"
    res = _call("move", {"uid": uid, "calendar": calendar, "start": start, "end": end, "all_day": all_day,
                         **({"rid": rid} if rid is not None else {})})
    if res.get("ok"):
        store.log_event("calendar_moved", f"{uid} -> {time.ctime(start)}")
        return True, ""
    return False, str(res.get("error") or "")


def list_eds_tasks() -> list[dict]:
    if not _has_linux_eds_bridge():
        return []
    res = _call("tasks_list", {})
    return res.get("tasks", []) if res.get("ok") else []


def sync_pending():
    if not _has_linux_eds_bridge():
        return
    with store.db() as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM local_events WHERE synced=0")]
    for r in rows:
        res = _call("add", {"title": r["title"], "start": r["start"], "end": r["end"],
                            "location": r["location"], **_target_args()})
        if not res.get("ok"):
            return
        with store.db() as con:
            con.execute("UPDATE local_events SET synced=1 WHERE id=?", (r["id"],))
