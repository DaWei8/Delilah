"""Optional direct OAuth2 sync for Google Tasks and Google Calendar, plus GNOME Online Accounts helper."""
import paths
import datetime as dt
import os
import subprocess
from pathlib import Path

CONFIG_DIR = paths.config_dir()
CREDS_PATH = CONFIG_DIR / "google_credentials.json"
TOKEN_PATH = CONFIG_DIR / "google_token.json"
SCOPES = [
    "https://www.googleapis.com/auth/tasks",
    "https://www.googleapis.com/auth/calendar",
]


def is_connected() -> bool:
    return TOKEN_PATH.is_file()


def _load_creds():
    if not TOKEN_PATH.is_file():
        return None
    try:
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            TOKEN_PATH.write_text(creds.to_json())
        return creds if creds and creds.valid else None
    except Exception:
        return None


def connect_interactive() -> tuple[bool, str]:
    """Run local OAuth2 browser consent flow using google_credentials.json."""
    if not CREDS_PATH.is_file():
        return (
            False,
            f"Place your Google OAuth Desktop client JSON at {CREDS_PATH} "
            "(or click 'Connect Google Calendar (GNOME)' for 1-click Calendar sync).",
        )
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        flow = InstalledAppFlow.from_client_secrets_file(str(CREDS_PATH), SCOPES)
        creds = flow.run_local_server(port=0)
        TOKEN_PATH.write_text(creds.to_json())
        return True, "Connected to Google Calendar & Google Tasks."
    except Exception as e:
        return False, f"Google OAuth failed: {e}"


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


def open_gnome_online_accounts():
    """Launch GNOME Online Accounts settings so user can sign into Google natively."""
    subprocess.Popen(["gnome-control-center", "online-accounts"],
                     start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
