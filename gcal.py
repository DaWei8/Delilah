"""Calendar access for Delilah (venv side). Talks to GNOME Calendar via calendar_bridge.py
(system Python + Evolution Data Server). If that fails, events are kept in delilah.db
and pushed to GNOME Calendar the next time it is reachable."""
import json
import subprocess
import time

import config
import store

BRIDGE = config.BASE / "calendar_bridge.py"
_cache = {"t": 0.0, "key": None, "val": None}


CHOICE_FILE = config.USER_CONFIG.parent / "calendar.json"   # Hub's "new events go to" choice
_status_cache = {"t": 0.0, "val": None}


def write_calendar() -> str:
    """Calendar new events go to: the Hub choice, else config.CALENDAR_NAME, else "" (auto)."""
    try:
        name = json.loads(CHOICE_FILE.read_text()).get("calendar", "")
        if name:
            return name
    except Exception:
        pass
    return config.CALENDAR_NAME


def set_write_calendar(name: str):
    CHOICE_FILE.parent.mkdir(parents=True, exist_ok=True)
    CHOICE_FILE.write_text(json.dumps({"calendar": name}))
    _status_cache["t"] = 0


def _target_args() -> dict:
    return {"calendar": write_calendar(), "prefer": "google" if config.CALENDAR_PREFER_GOOGLE else ""}


def status(max_age: float = 30) -> dict:
    """{"google": bool, "accounts": [...], "calendars": [...], "write_target": {...}} (cached)."""
    if _status_cache["val"] is not None and time.time() - _status_cache["t"] < max_age:
        return _status_cache["val"]
    res = _call("accounts", _target_args())
    if not res.get("ok"):
        res = {"ok": False, "google": False, "accounts": [], "calendars": [], "write_target": None,
               "error": res.get("error", "GNOME Calendar unreachable")}
    _status_cache.update(t=time.time(), val=res)
    return res


def can_raise_windows() -> bool:
    """True once Delilah's GNOME extension with ActivateWindow is loaded (after a re-login)."""
    try:
        out = subprocess.run(["gdbus", "introspect", "--session", "--dest", "org.delilah.Context",
                              "--object-path", "/org/delilah/Context"], capture_output=True, text=True, timeout=2).stdout
        return "ActivateWindow" in out
    except Exception:
        return False


def connect_google():
    """Open GNOME's Online Accounts (Settings) so the user can add Google. GNOME holds the login;
    its calendars then appear here through Evolution Data Server: no API keys or files needed.

    The direct "online-accounts add google" shortcut quits without showing anything on this
    system (GNOME 46 / Zorin), so open the panel itself and bring it to the front."""
    _status_cache["t"] = 0
    subprocess.Popen(["gnome-control-center", "online-accounts"], start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _raise():
        # GNOME won't let a background launch take focus; Delilah's shell extension can raise it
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
                return      # raised it, or the extension isn't loaded yet (then nothing to retry)
    import threading
    threading.Thread(target=_raise, daemon=True).start()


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
    try:
        out = subprocess.run(["/usr/bin/python3", str(BRIDGE), cmd, json.dumps(payload or {})],
                             capture_output=True, text=True, timeout=timeout)
        return json.loads(out.stdout.strip().splitlines()[-1])
    except Exception as e:
        return {"ok": False, "error": str(e)}


def add_event(title: str, start: float, end: float, location: str = "", alarm_min: int | None = None,
              all_day: bool = False) -> dict:
    alarm_min = config.CALENDAR_DEFAULT_ALERT_MIN if alarm_min is None else alarm_min
    res = _call("add", {"title": title, "start": start, "end": end, "location": location,
                        "alarm_min": alarm_min, "all_day": all_day, **_target_args()})
    if res.get("ok"):
        store.log_event("calendar_added", f"{title} @ {time.ctime(start)} -> {res.get('calendar')}")
        _cache["t"] = 0
        sync_pending()
        return res
    with store.db() as con:
        con.execute("INSERT INTO local_events (title, start, end, location, created_at) VALUES (?,?,?,?,?)",
                    (title, start, end, location, time.time()))
    store.log_event("calendar_local", f"{title}: GNOME Calendar unavailable ({res.get('error')})")
    return {"ok": True, "local": True, "calendar": "Delilah (offline)", "error": res.get("error")}


def list_events(start: float, end: float) -> list[dict]:
    key = (int(start // 60), int(end // 60))
    if _cache["key"] == key and time.time() - _cache["t"] < 60:
        return _cache["val"]
    res = _call("list", {"start": start, "end": end})
    events = res.get("events", []) if res.get("ok") else []
    with store.db() as con:
        for r in con.execute("SELECT * FROM local_events WHERE synced=0 AND start < ? AND end >= ?", (end, start)):
            events.append({"uid": f"local-{r['id']}", "title": r["title"], "start": r["start"], "end": r["end"],
                           "location": r["location"], "calendar": "Delilah (offline)", "all_day": False})
    events.sort(key=lambda e: e["start"])
    _cache.update(t=time.time(), key=key, val=events)
    return events


def delete_event(uid: str, calendar: str = "") -> bool:
    _cache["t"] = 0
    if uid.startswith("local-"):
        with store.db() as con:
            return con.execute("DELETE FROM local_events WHERE id=?", (int(uid[6:]),)).rowcount > 0
    return bool(_call("delete", {"uid": uid, "calendar": calendar}).get("ok"))


def move_event(uid: str, calendar: str, start: float, end: float, all_day: bool = False,
               rid: float | None = None) -> tuple[bool, str]:
    """New time for one event (dragged on the Planner). (ok, why_not): why_not is 'repeating', 'readonly',
    'event not found' or an error."""
    _cache["t"] = 0
    if uid.startswith("local-"):
        with store.db() as con:
            n = con.execute("UPDATE local_events SET start=?, end=? WHERE id=?", (start, end, int(uid[6:]))).rowcount
        return (n > 0, "" if n else "event not found")
    res = _call("move", {"uid": uid, "calendar": calendar, "start": start, "end": end, "all_day": all_day,
                         **({"rid": rid} if rid is not None else {})})
    if res.get("ok"):
        store.log_event("calendar_moved", f"{uid} -> {time.ctime(start)}")
        return True, ""
    return False, str(res.get("error") or "")


def list_eds_tasks() -> list[dict]:
    res = _call("tasks_list", {})
    return res.get("tasks", []) if res.get("ok") else []


def sync_pending():
    with store.db() as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM local_events WHERE synced=0")]
    for r in rows:
        res = _call("add", {"title": r["title"], "start": r["start"], "end": r["end"],
                            "location": r["location"], **_target_args()})
        if not res.get("ok"):
            return
        with store.db() as con:
            con.execute("UPDATE local_events SET synced=1 WHERE id=?", (r["id"],))
