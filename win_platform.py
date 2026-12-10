"""Windows OS adapter layer for Delilah (pure stdlib + Win32 ctypes; zero Linux regressions).

Provides cross-platform primitives used when `sys.platform == "win32"`:
  - `open_target(target)`            os.startfile / xdg-open
  - `active_window()`                Win32 GetForegroundWindow (<0.1 ms, 0 subprocesses)
  - `mem_available_mb()`             Win32 GlobalMemoryStatusEx
  - `mem_stats_kb()`                 (total_kb, avail_kb)
  - `acquire_instance_lock(path)`    msvcrt.locking (Win) / fcntl.flock (Linux)
  - `bind_cmd_bus()` / `send_cmd_bus()`  localhost TCP + per-boot secret token on Windows
  - `list_windows_apps()`            Start Menu .lnk + built-in Windows apps
  - `focus_window_by_name(query)`    Win32 EnumWindows + SetForegroundWindow
  - `media_control(action)`          Win32 VK_MEDIA_* virtual keys
  - `power_action(kind)`             Win32 Lock / Sleep / Shutdown / Restart
"""
from __future__ import annotations

import ctypes
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

IS_WIN = sys.platform == "win32"


# ---------------------------------------------------------------------------
# Open URL / File / Folder
# ---------------------------------------------------------------------------
def open_target(target: str) -> bool:
    """Open a URL, file, or folder with the OS default handler."""
    t = str(target or "").strip()
    if not t:
        return False
    try:
        if IS_WIN:
            if t.startswith(("http://", "https://", "mailto:")):
                webbrowser.open(t)
            else:
                os.startfile(t)  # type: ignore[attr-defined]
            return True
        subprocess.Popen(
            ["xdg-open", t],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Single-Instance Process Lock
# ---------------------------------------------------------------------------
def acquire_instance_lock(lock_path: Path):
    """Acquire an exclusive non-blocking process lock; returns open file handle or None if busy."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    f = open(lock_path, "a+")
    try:
        if IS_WIN:
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        try:
            f.close()
        except Exception:
            pass
        return None


# ---------------------------------------------------------------------------
# Win32 Memory & Active Window Inspection (0 subprocesses)
# ---------------------------------------------------------------------------
def mem_stats_kb() -> tuple[int, int]:
    """Return `(total_kb, available_kb)` on Windows via GlobalMemoryStatusEx."""
    if not IS_WIN:
        return 0, 0
    try:
        class _MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        st = _MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return int(st.ullTotalPhys // 1024), int(st.ullAvailPhys // 1024)
    except Exception:
        pass
    return 0, 0


def mem_available_mb() -> int:
    _, avail_kb = mem_stats_kb()
    return avail_kb // 1024


def active_window() -> dict:
    """Return `{'title': str, 'app': str, 'source': 'win32'}` for the active foreground window."""
    if not IS_WIN:
        return {"title": "", "app": "", "source": "none"}
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return {"title": "", "app": "", "source": "win32"}
        ln = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if ln > 0:
            buf = ctypes.create_unicode_buffer(ln + 1)
            user32.GetWindowTextW(hwnd, buf, ln + 1)
            title = buf.value.strip()
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        app = ""
        if pid.value:
            # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            hproc = kernel32.OpenProcess(0x1000, False, pid.value)
            if hproc:
                try:
                    pbuf = ctypes.create_unicode_buffer(512)
                    sz = ctypes.c_ulong(512)
                    if kernel32.QueryFullProcessImageNameW(hproc, 0, pbuf, ctypes.byref(sz)):
                        app = Path(pbuf.value).stem
                finally:
                    kernel32.CloseHandle(hproc)
        return {"title": title, "app": app, "source": "win32"}
    except Exception:
        return {"title": "", "app": "", "source": "win32"}


def focus_window_by_name(query: str) -> bool:
    """Bring an already-open Windows application matching `query` to the foreground."""
    if not IS_WIN:
        return False
    q = (query or "").strip().lower()
    if not q:
        return False
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        found = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _enum(hwnd, _lp):
            if not user32.IsWindowVisible(hwnd):
                return True
            ln = user32.GetWindowTextLengthW(hwnd)
            title = ""
            if ln > 0:
                buf = ctypes.create_unicode_buffer(ln + 1)
                user32.GetWindowTextW(hwnd, buf, ln + 1)
                title = buf.value.strip()
            exe = ""
            pid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value:
                hproc = kernel32.OpenProcess(0x1000, False, pid.value)
                if hproc:
                    try:
                        pbuf = ctypes.create_unicode_buffer(512)
                        sz = ctypes.c_ulong(512)
                        if kernel32.QueryFullProcessImageNameW(hproc, 0, pbuf, ctypes.byref(sz)):
                            exe = Path(pbuf.value).stem.lower()
                    finally:
                        kernel32.CloseHandle(hproc)
            if q in title.lower() or (exe and q in exe):
                found.append(hwnd)
                return False
            return True

        user32.EnumWindows(_enum, 0)
        if not found:
            return False
        hwnd = found[0]
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Windows Start Menu App Indexing
# ---------------------------------------------------------------------------
def list_windows_apps() -> list[dict]:
    """Discover installed Windows apps from Start Menu shortcuts + built-in utilities."""
    if not IS_WIN:
        return []
    entries: dict[str, dict] = {}
    builtins = [
        ("Notepad", "notepad.exe", "notepad"),
        ("Calculator", "calc.exe", "calculator"),
        ("Settings", "ms-settings:", "settings"),
        ("File Explorer", "explorer.exe", "files"),
        ("Terminal", "wt.exe", "terminal"),
        ("Command Prompt", "cmd.exe", "cmd"),
        ("PowerShell", "powershell.exe", "powershell"),
        ("Task Manager", "taskmgr.exe", "taskmgr"),
    ]
    for name, exe, stem in builtins:
        entries[name.lower()] = {
            "name": name, "generic": "", "exec": exe, "desktop": f"win:{stem}",
            "keywords": [name.lower(), stem], "wm_class": stem,
        }
    roots = [
        Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
    ]
    for root in roots:
        if not root.is_dir():
            continue
        for lnk in root.rglob("*.lnk"):
            nm = lnk.stem.strip()
            if not nm or nm.lower().startswith(("uninstall ", "help ", "readme")):
                continue
            key = nm.lower()
            if key not in entries:
                entries[key] = {
                    "name": nm, "generic": "", "exec": str(lnk), "desktop": str(lnk),
                    "keywords": [key, lnk.parent.name.lower()], "wm_class": key,
                }
    return list(entries.values())


# ---------------------------------------------------------------------------
# Win32 Media & Power Controls
# ---------------------------------------------------------------------------
def media_control(action: str) -> bool:
    """Trigger global Windows media/volume virtual keys."""
    if not IS_WIN:
        return False
    vk_map = {
        "play_pause": 0xB3,  # VK_MEDIA_PLAY_PAUSE
        "play":       0xB3,
        "pause":      0xB3,
        "next":       0xB0,  # VK_MEDIA_NEXT_TRACK
        "previous":   0xB1,  # VK_MEDIA_PREV_TRACK
        "stop":       0xB2,  # VK_MEDIA_STOP
        "vol_up":     0xAF,  # VK_VOLUME_UP
        "vol_down":   0xAE,  # VK_VOLUME_DOWN
        "mute":       0xAD,  # VK_VOLUME_MUTE
    }
    vk = vk_map.get((action or "").strip().lower())
    if not vk:
        return False
    try:
        user32 = ctypes.windll.user32
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, 2, 0)  # KEYEVENTF_KEYUP
        return True
    except Exception:
        return False


def power_action(kind: str) -> tuple[bool, str]:
    """Execute Windows lock/sleep/restart/shutdown."""
    k = (kind or "").strip().lower()
    if not IS_WIN:
        return False, "Not Windows"
    try:
        if k == "lock":
            ctypes.windll.user32.LockWorkStation()
            return True, "Screen locked."
        if k == "sleep":
            subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
            return True, "Putting computer to sleep…"
        if k == "restart":
            subprocess.Popen(["shutdown", "/r", "/t", "5"])
            return True, "Restarting in 5 seconds…"
        if k == "shutdown":
            subprocess.Popen(["shutdown", "/s", "/t", "5"])
            return True, "Shutting down in 5 seconds…"
    except Exception as e:
        return False, f"Power action failed: {e}"
    return False, f"Unknown power action: {kind}"


# ---------------------------------------------------------------------------
# Localhost Authenticated TCP Command Bus (Windows replacement for AF_UNIX)
# ---------------------------------------------------------------------------
def _bus_info_path() -> Path:
    import paths
    return paths.cache("delilah-cmd.tcp.json")


def send_cmd_bus_tcp(payload: dict, timeout: float = 3.0) -> dict | None:
    """Send a JSON command to the running Delilah Windows daemon over 127.0.0.1."""
    p = _bus_info_path()
    if not p.is_file():
        return None
    try:
        meta = json.loads(p.read_text(encoding="utf-8"))
        port = int(meta["port"])
        token = str(meta["token"])
    except Exception:
        return None
    msg = dict(payload)
    msg["_token"] = token
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as s:
            s.settimeout(timeout)
            s.sendall((json.dumps(msg) + "\n").encode("utf-8"))
            s.shutdown(socket.SHUT_WR)
            chunks = []
            while True:
                b = s.recv(65536)
                if not b:
                    break
                chunks.append(b)
        raw = b"".join(chunks).decode("utf-8", errors="ignore").strip()
        return json.loads(raw) if raw else {}
    except Exception:
        return None


def start_cmd_bus_tcp(handler_fn) -> tuple[socket.socket, int] | None:
    """Bind a localhost-only authenticated TCP command server on an ephemeral port."""
    try:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        port = srv.getsockname()[1]
        srv.listen(8)
        token = secrets.token_hex(16)
        p = _bus_info_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"port": port, "token": token}), encoding="utf-8")

        def _loop():
            while True:
                try:
                    conn, _ = srv.accept()
                except OSError:
                    break
                threading.Thread(target=_handle, args=(conn,), daemon=True).start()

        def _handle(conn: socket.socket):
            with conn:
                conn.settimeout(30.0)
                buf = b""
                while b"\n" not in buf and len(buf) < 65536:
                    c = conn.recv(4096)
                    if not c:
                        break
                    buf += c
                try:
                    req = json.loads(buf.decode("utf-8", errors="ignore").strip() or "{}")
                except Exception:
                    return
                if req.pop("_token", None) != token:
                    return
                resp = handler_fn(req)
                try:
                    conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
                except Exception:
                    pass

        threading.Thread(target=_loop, daemon=True, name="delilah-win-bus").start()
        return srv, port
    except Exception as e:
        print(f"[win_platform] cmd bus bind failed: {e}", flush=True)
        return None
