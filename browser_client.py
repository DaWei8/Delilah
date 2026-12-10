"""Thread-safe AF_UNIX IPC client for Delilah Hub (zero Qt dependencies)."""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request

import config

SOCKET_NAME = "delilah-hub"


def _normalize_url(query_or_url: str) -> str:
    s = query_or_url.strip()
    if not s:
        return "https://www.google.com"
    if s.startswith(("http://", "https://")):
        return s
    if "." in s and " " not in s:
        return "https://" + s
    return config.SEARCH_URL.format(urllib.parse.quote_plus(s))


def _sock_path() -> str:
    xdg = os.environ.get("XDG_RUNTIME_DIR", "")
    for base in (xdg, "/tmp"):
        if base:
            p = os.path.join(base, SOCKET_NAME)
            if os.path.exists(p):
                return p
    return os.path.join(xdg, SOCKET_NAME) if xdg else f"/tmp/{SOCKET_NAME}"


def _ipc_call(payload: dict, timeout_ms: int = 8500) -> dict | None:
    if not hasattr(socket, "AF_UNIX"):
        return None
    path = _sock_path()
    if not os.path.exists(path):
        return None
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(max(0.2, timeout_ms / 1000.0))
    try:
        s.connect(path)
        s.sendall(json.dumps(payload).encode("utf-8"))
        buf = bytearray()
        while True:
            chunk = s.recv(16384)
            if not chunk:
                break
            buf.extend(chunk)
            try:
                return json.loads(buf.decode("utf-8"))
            except ValueError:
                continue
        return json.loads(buf.decode("utf-8")) if buf else None
    except Exception:
        return None
    finally:
        try:
            s.close()
        except Exception:
            pass


def _probe_hub(timeout: float = 0.25) -> bool:
    if not hasattr(socket, "AF_UNIX"):
        return False
    path = _sock_path()
    if not os.path.exists(path):
        return False
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(path)
        return True
    except Exception:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


def ensure_hub_browser() -> bool:
    if _probe_hub():
        return True
    env = dict(os.environ)
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        env.pop(k, None)
    env.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox")
    subprocess.Popen(
        [sys.executable, str(config.BASE / "hub.py"), "--page=browser"],
        env=env, start_new_session=True,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if _probe_hub():
            return True
        time.sleep(0.2)
    return False


def _headless_fetch(url: str) -> dict:
    try:
        from bs4 import BeautifulSoup
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 Delilah/1.0"})
        with urllib.request.urlopen(req, timeout=6) as r:
            html = r.read().decode("utf-8", errors="ignore")
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        title = soup.title.get_text(strip=True) if soup.title else url
        text = " ".join(soup.get_text(" ", strip=True).split())
        return {"ok": True, "title": title, "url": url, "text": text[:6000]}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def open_url(query_or_url: str) -> dict:
    url = _normalize_url(query_or_url)
    if ensure_hub_browser():
        res = _ipc_call({"cmd": "browser_open", "url": url}, timeout_ms=12000)
        if res and res.get("ok"):
            return res
    return _headless_fetch(url)


def read_current_page() -> dict:
    if ensure_hub_browser():
        res = _ipc_call({"cmd": "browser_read"}, timeout_ms=5000)
        if res:
            return res
    return {"ok": False, "error": "Delilah Browser is not open."}


def click_in_browser(target_text: str) -> dict:
    if ensure_hub_browser():
        res = _ipc_call({"cmd": "browser_click", "target": target_text}, timeout_ms=4000)
        if res:
            return res
    return {"ok": False, "error": "Delilah Browser is not available."}


def scroll_browser(direction: str = "down") -> dict:
    if ensure_hub_browser():
        res = _ipc_call({"cmd": "browser_scroll", "direction": direction}, timeout_ms=3000)
        if res:
            return res
    return {"ok": False, "error": "Delilah Browser is not available."}


def eval_in_browser(js: str, timeout_ms: int = 5000) -> dict:
    if ensure_hub_browser():
        res = _ipc_call({"cmd": "browser_eval", "js": js}, timeout_ms=timeout_ms)
        if res:
            return res
    return {"ok": False, "error": "Delilah Browser is not available."}


# ------------------------------------------------------------------ Hub UI Command Bus
def _ipc_fire_and_forget(payload: dict) -> bool:
    """Send a UI update to an already-running Hub without blocking or spawning it."""
    if not hasattr(socket, "AF_UNIX"):
        return False
    path = _sock_path()
    if not os.path.exists(path):
        return False
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(0.2)
    try:
        s.connect(path)
        s.sendall(json.dumps(payload).encode("utf-8"))
        try:
            s.recv(1024)
        except Exception:
            pass
        return True
    except Exception:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


def hub_command(payload: dict, ensure_open: bool = False, timeout_ms: int = 2500) -> dict | None:
    """Send a structured UI control command to Delilah Hub."""
    if ensure_open and not ensure_hub_browser():
        return None
    return _ipc_call(payload, timeout_ms=timeout_ms)


def push_trace(state: str, title: str, detail: str = "", steps: list[str] | None = None) -> bool:
    """Stream Delilah's live activity/steps into the Hub's Live Action Trace bar."""
    return _ipc_fire_and_forget({
        "cmd": "ui_trace",
        "state": state,
        "title": title[:160],
        "detail": detail[:240],
        "steps": (steps or [])[:6],
    })


def push_voice_state(state: str, text: str = "") -> bool:
    """Sync live listening/speaking state to Delilah Hub's waveform & orb."""
    return _ipc_fire_and_forget({"cmd": "ui_voice", "state": state, "text": text[:160]})


def ui_navigate(page: str, raise_window: bool = True) -> dict | None:
    return hub_command({"cmd": "ui_navigate", "page": page, "raise": raise_window}, ensure_open=raise_window)


def ui_kb_search(query: str, raise_window: bool = True) -> dict | None:
    return hub_command({"cmd": "ui_kb_search", "query": query, "raise": raise_window}, ensure_open=raise_window)


def ui_filter(page: str, query: str = "", tab: str = "", raise_window: bool = True) -> dict | None:
    return hub_command(
        {"cmd": "ui_filter", "page": page, "query": query, "tab": tab, "raise": raise_window},
        ensure_open=raise_window,
    )


def ui_toast(message: str) -> bool:
    return _ipc_fire_and_forget({"cmd": "ui_toast", "text": message[:240]})


def ui_set_theme(theme: str) -> dict | None:
    return hub_command({"cmd": "ui_theme", "theme": theme, "persist": True}, ensure_open=False)


# ------------------------------------------------------------------ WhatsApp Web
def wa_draft(contact: str, message: str) -> dict:
    if ensure_hub_browser():
        res = _ipc_call({"cmd": "wa_draft", "contact": contact, "message": message}, timeout_ms=14000)
        if res:
            return res
    return {"ok": False, "error": "Delilah Browser is not available."}


def wa_send() -> dict:
    if ensure_hub_browser():
        res = _ipc_call({"cmd": "wa_send"}, timeout_ms=4000)
        if res:
            return res
    return {"ok": False, "error": "Delilah Browser is not available."}
