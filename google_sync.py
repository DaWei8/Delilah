"""Direct OAuth2 sync for Google Calendar, Google Tasks, and Gmail, plus cross-platform helpers."""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
from pathlib import Path

import paths

CONFIG_DIR = paths.config_dir()
CREDS_PATH = CONFIG_DIR / "google_credentials.json"
TOKEN_PATH = CONFIG_DIR / "google_token.json"
META_PATH = CONFIG_DIR / "google_oauth_meta.json"
SCOPES = [
    "https://www.googleapis.com/auth/tasks",
    "https://www.googleapis.com/auth/calendar",
    "https://mail.google.com/",
    "https://www.googleapis.com/auth/userinfo.email",
    "openid",
]


def is_connected() -> bool:
    return TOKEN_PATH.is_file() and _load_creds() is not None


def _secure_write(p: Path, content: str):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    if os.name == "posix":
        try:
            p.chmod(0o600)
        except OSError:
            pass


def import_client_secrets(src_path: str | Path) -> tuple[bool, str]:
    """Validate and copy a downloaded Google OAuth Desktop client JSON to CREDS_PATH (0o600)."""
    p = Path(src_path).expanduser()
    if not p.is_file():
        return False, "Selected file does not exist."
    try:
        raw = p.read_text(encoding="utf-8")
        obj = json.loads(raw)
        if not isinstance(obj, dict) or not ("installed" in obj or "web" in obj):
            return False, "That JSON file isn't a Google OAuth client secret (expected 'installed' or 'web' key)."
        _secure_write(CREDS_PATH, raw)
        return True, f"Saved OAuth client JSON to {paths.tidy(CREDS_PATH)}."
    except Exception as e:
        return False, f"Invalid JSON file: {e}"


def _load_creds():
    if not TOKEN_PATH.is_file():
        return None
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials

        raw = json.loads(TOKEN_PATH.read_text(encoding="utf-8"))
        saved_scopes = raw.get("scopes") or SCOPES
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), saved_scopes)
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            _secure_write(TOKEN_PATH, creds.to_json())
        return creds if creds and creds.valid else None
    except Exception:
        return None


def fresh_access_token() -> str:
    creds = _load_creds()
    return str(creds.token or "") if creds else ""


def connected_email() -> str:
    if META_PATH.is_file():
        try:
            em = (json.loads(META_PATH.read_text(encoding="utf-8")).get("email") or "").strip()
            if em:
                return em
        except Exception:
            pass
    creds = _load_creds()
    if not creds:
        return ""
    try:
        from googleapiclient.discovery import build
        svc = build("calendar", "v3", credentials=creds, cache_discovery=False)
        cal = svc.calendars().get(calendarId="primary").execute()
        em = (cal.get("id") or "").strip()
        if "@" in em:
            _secure_write(META_PATH, json.dumps({"email": em}))
            return em
    except Exception:
        pass
    return ""


def oauth_mail_account() -> dict | None:
    if not TOKEN_PATH.is_file():
        return None
    try:
        raw = json.loads(TOKEN_PATH.read_text(encoding="utf-8"))
        scopes = raw.get("scopes") or []
        if scopes and "https://mail.google.com/" not in scopes:
            return None
    except Exception:
        return None
    creds = _load_creds()
    if not creds:
        return None
    em = connected_email()
    return {"kind": "oauth", "email": em} if em else None


def disconnect_oauth():
    for p in (TOKEN_PATH, META_PATH):
        try:
            if p.exists():
                p.unlink()
        except OSError:
            pass
    try:
        import google_account
        google_account.invalidate_cache()
    except Exception:
        pass
    try:
        import gcal
        gcal.invalidate_cache()
    except Exception:
        pass


def connect_interactive() -> tuple[bool, str]:
    """Run local OAuth2 browser consent flow using google_credentials.json."""
    if not CREDS_PATH.is_file():
        return (
            False,
            f"No OAuth client JSON found at {paths.tidy(CREDS_PATH)}. "
            "Use Gmail + App Password above for zero-setup access, or import an OAuth Desktop client JSON first.",
        )
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow

        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        flow = InstalledAppFlow.from_client_secrets_file(str(CREDS_PATH), SCOPES)
        creds = flow.run_local_server(port=0)
        _secure_write(TOKEN_PATH, creds.to_json())
        em = connected_email()
        try:
            import google_account
            google_account.invalidate_cache()
        except Exception:
            pass
        try:
            import gcal
            gcal.invalidate_cache()
        except Exception:
            pass
        who = f" ({em})" if em else ""
        return True, f"Connected to Google Calendar, Tasks & Gmail{who}."
    except Exception as e:
        return False, f"Google OAuth failed: {e}"


# ---------------------------------------------------------------------------
# Google Calendar REST API v3 helpers (used automatically by gcal.py when OAuth is connected)
# ---------------------------------------------------------------------------
def oauth_calendars() -> list[dict]:
    creds = _load_creds()
    if not creds:
        return []
    try:
        from googleapiclient.discovery import build
        svc = build("calendar", "v3", credentials=creds, cache_discovery=False)
        res = svc.calendarList().list(maxResults=50).execute()
        out = []
        for it in res.get("items", []):
            role = it.get("accessRole", "")
            out.append({
                "id": it.get("id", "primary"),
                "name": it.get("summaryOverride") or it.get("summary") or it.get("id", "Google Calendar"),
                "provider": "google",
                "writable": role in ("owner", "writer"),
                "primary": bool(it.get("primary")),
            })
        return out
    except Exception:
        return []


def list_oauth_events(start: float, end: float) -> list[dict]:
    creds = _load_creds()
    if not creds:
        return []
    try:
        from googleapiclient.discovery import build
        svc = build("calendar", "v3", credentials=creds, cache_discovery=False)
        t_min = dt.datetime.fromtimestamp(start, dt.timezone.utc).isoformat()
        t_max = dt.datetime.fromtimestamp(end, dt.timezone.utc).isoformat()
        cals = oauth_calendars() or [{"id": "primary", "name": connected_email() or "Google Calendar"}]
        events: list[dict] = []
        for cal in cals[:8]:
            cid = cal["id"]
            cname = cal["name"]
            res = svc.events().list(
                calendarId=cid,
                timeMin=t_min,
                timeMax=t_max,
                singleEvents=True,
                orderBy="startTime",
                maxResults=250,
            ).execute()
            for ev in res.get("items", []):
                if ev.get("status") == "cancelled":
                    continue
                st_obj = ev.get("start") or {}
                en_obj = ev.get("end") or {}
                all_day = "date" in st_obj and "dateTime" not in st_obj
                try:
                    if all_day:
                        d0 = dt.date.fromisoformat(st_obj["date"])
                        d1 = dt.date.fromisoformat(en_obj.get("date") or st_obj["date"])
                        s_ts = dt.datetime.combine(d0, dt.time()).timestamp()
                        e_ts = dt.datetime.combine(d1, dt.time()).timestamp()
                    else:
                        s_ts = dt.datetime.fromisoformat(st_obj["dateTime"].replace("Z", "+00:00")).timestamp()
                        e_ts = dt.datetime.fromisoformat(
                            (en_obj.get("dateTime") or st_obj["dateTime"]).replace("Z", "+00:00")
                        ).timestamp()
                except Exception:
                    continue
                events.append({
                    "uid": f"gcal:{cid}:{ev.get('id', '')}",
                    "title": (ev.get("summary") or "(No title)").strip(),
                    "start": s_ts,
                    "end": max(e_ts, s_ts + 900),
                    "location": (ev.get("location") or "").strip(),
                    "calendar": cname,
                    "all_day": all_day,
                    "video_url": (ev.get("hangoutLink") or "").strip(),
                })
        return events
    except Exception:
        return []


def add_oauth_event(title: str, start: float, end: float, location: str = "",
                    all_day: bool = False, calendar_name: str = "") -> dict:
    creds = _load_creds()
    if not creds:
        return {"ok": False, "error": "OAuth not connected"}
    try:
        from googleapiclient.discovery import build
        svc = build("calendar", "v3", credentials=creds, cache_discovery=False)
        cals = [c for c in oauth_calendars() if c.get("writable")]
        pick = next((c for c in cals if calendar_name and c["name"] == calendar_name), None)
        if not pick:
            pick = next((c for c in cals if c.get("primary")), cals[0] if cals else {"id": "primary", "name": "Google Calendar"})
        if all_day:
            d0 = dt.datetime.fromtimestamp(start).date().isoformat()
            d1 = dt.datetime.fromtimestamp(max(end, start + 86400)).date().isoformat()
            body = {"summary": title, "start": {"date": d0}, "end": {"date": d1}}
        else:
            s_iso = dt.datetime.fromtimestamp(start, dt.timezone.utc).isoformat()
            e_iso = dt.datetime.fromtimestamp(max(end, start + 900), dt.timezone.utc).isoformat()
            body = {"summary": title, "start": {"dateTime": s_iso}, "end": {"dateTime": e_iso}}
        if location:
            body["location"] = location
        ev = svc.events().insert(calendarId=pick["id"], body=body).execute()
        return {"ok": True, "calendar": pick["name"], "uid": f"gcal:{pick['id']}:{ev.get('id', '')}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def delete_oauth_event(uid: str) -> bool:
    if not uid.startswith("gcal:"):
        return False
    creds = _load_creds()
    if not creds:
        return False
    try:
        _, cid, eid = uid.split(":", 2)
        from googleapiclient.discovery import build
        svc = build("calendar", "v3", credentials=creds, cache_discovery=False)
        svc.events().delete(calendarId=cid, eventId=eid).execute()
        return True
    except Exception:
        return False


def move_oauth_event(uid: str, start: float, end: float, all_day: bool = False) -> tuple[bool, str]:
    if not uid.startswith("gcal:"):
        return False, "not a google oauth event"
    creds = _load_creds()
    if not creds:
        return False, "Google OAuth disconnected"
    try:
        _, cid, eid = uid.split(":", 2)
        from googleapiclient.discovery import build
        svc = build("calendar", "v3", credentials=creds, cache_discovery=False)
        if all_day:
            d0 = dt.datetime.fromtimestamp(start).date().isoformat()
            d1 = dt.datetime.fromtimestamp(max(end, start + 86400)).date().isoformat()
            patch = {"start": {"date": d0}, "end": {"date": d1}}
        else:
            s_iso = dt.datetime.fromtimestamp(start, dt.timezone.utc).isoformat()
            e_iso = dt.datetime.fromtimestamp(max(end, start + 900), dt.timezone.utc).isoformat()
            patch = {"start": {"dateTime": s_iso}, "end": {"dateTime": e_iso}}
        svc.events().patch(calendarId=cid, eventId=eid, body=patch).execute()
        return True, ""
    except Exception as e:
        return False, str(e)


# ---------------------------------------------------------------------------
# Google Tasks
# ---------------------------------------------------------------------------
def fetch_google_tasks(limit: int = 25) -> list[dict]:
    """Fetch incomplete tasks from the user's @default Google Tasks list."""
    creds = _load_creds()
    if not creds:
        return []
    try:
        from googleapiclient.discovery import build
        svc = build("tasks", "v1", credentials=creds, cache_discovery=False)
        res = svc.tasks().list(tasklist="@default", showCompleted=False, maxResults=limit).execute()
        out = []
        for item in res.get("items", []):
            title = (item.get("title") or "").strip()
            if not title:
                continue
            due_ts = 0.0
            if item.get("due"):
                try:
                    due_ts = dt.datetime.fromisoformat(item["due"].replace("Z", "+00:00")).timestamp()
                except Exception:
                    pass
            out.append({
                "id": item.get("id", ""),
                "title": title,
                "due": due_ts,
                "source": "Google Tasks",
            })
        return out
    except Exception:
        return []


def push_google_task(title: str, due_ts: float = 0.0) -> str:
    """Create a task in Google Tasks @default list. Returns remote task ID or ''."""
    creds = _load_creds()
    if not creds:
        return ""
    try:
        from googleapiclient.discovery import build
        svc = build("tasks", "v1", credentials=creds, cache_discovery=False)
        body = {"title": title.strip()}
        if due_ts and due_ts > 0:
            body["due"] = dt.datetime.fromtimestamp(due_ts, dt.timezone.utc).strftime("%Y-%m-%dT00:00:00.000Z")
        res = svc.tasks().insert(tasklist="@default", body=body).execute()
        return res.get("id", "")
    except Exception:
        return ""


def complete_google_task(remote_id: str) -> bool:
    if not remote_id:
        return False
    creds = _load_creds()
    if not creds:
        return False
    try:
        from googleapiclient.discovery import build
        svc = build("tasks", "v1", credentials=creds, cache_discovery=False)
        svc.tasks().patch(tasklist="@default", task=remote_id, body={"status": "completed"}).execute()
        return True
    except Exception:
        return False


def open_gnome_online_accounts() -> bool:
    """Launch GNOME Online Accounts settings on Linux GNOME desktops; False elsewhere."""
    if not shutil.which("gnome-control-center"):
        return False
    try:
        subprocess.Popen(
            ["gnome-control-center", "online-accounts"],
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except OSError:
        return False
