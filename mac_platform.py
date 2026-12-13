"""macOS OS adapter layer for Delilah (pure stdlib + native macOS commands; zero Linux/Windows regressions).

Provides macOS primitives used when `sys.platform == "darwin"`:
  - `open_target(target)`        macOS `open` for URLs, files, folders, and .app bundles
  - `mem_stats_kb()`             `sysctl hw.memsize` + `vm_stat` (total_kb, available_kb)
  - `mem_available_mb()`         available RAM in MB
  - `active_window()`            frontmost app & window title via `osascript`
  - `list_macos_apps()`          scans /Applications, /System/Applications, ~/Applications
  - `focus_app(name)`            activates already-open app via AppleScript
  - `launch_app(name_or_path)`   opens app via `open -a` / `open`
  - `media_control(action)`      Spotify / Music / volume controls via AppleScript
  - `power_action(kind)`         Lock / Sleep / Restart / Shutdown via `pmset` / `osascript`
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

IS_MAC = sys.platform == "darwin"


def open_target(target: str) -> bool:
    """Open a URL, file, folder, or .app bundle using macOS `open`."""
    t = str(target or "").strip()
    if not t:
        return False
    try:
        subprocess.Popen(
            ["open", t],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Memory Stats (sysctl + vm_stat)
# ---------------------------------------------------------------------------
def mem_stats_kb() -> tuple[int, int]:
    """Return `(total_kb, available_kb)` on macOS."""
    if not IS_MAC:
        return 0, 0
    total_kb = 0
    avail_kb = 0
    try:
        out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=1.5).strip()
        total_kb = int(out) // 1024
    except Exception:
        pass
    try:
        vm = subprocess.check_output(["vm_stat"], text=True, timeout=1.5)
        m_ps = re.search(r"page size of (\d+) bytes", vm)
        page_sz = int(m_ps.group(1)) if m_ps else 4096
        pages = 0
        for key in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable"):
            m = re.search(rf"{re.escape(key)}:\s+(\d+)\.", vm)
            if m:
                pages += int(m.group(1))
        avail_kb = (pages * page_sz) // 1024
    except Exception:
        avail_kb = total_kb // 2
    return total_kb, min(total_kb, avail_kb) if total_kb else avail_kb


def mem_available_mb() -> int:
    _, avail_kb = mem_stats_kb()
    return avail_kb // 1024


# ---------------------------------------------------------------------------
# Active Window & App Discovery / Launch / Focus
# ---------------------------------------------------------------------------
def active_window() -> dict:
    """Return `{'title': str, 'app': str, 'source': 'macos'}` for the frontmost macOS window."""
    if not IS_MAC:
        return {"title": "", "app": "", "source": "none"}
    script = (
        'tell application "System Events"\n'
        '  set frontApp to first application process whose frontmost is true\n'
        '  set appName to name of frontApp\n'
        '  set winTitle to ""\n'
        '  try\n'
        '    set winTitle to name of front window of frontApp\n'
        '  end try\n'
        '  return appName & "|||" & winTitle\n'
        'end tell'
    )
    try:
        out = subprocess.check_output(
            ["osascript", "-e", script], text=True, stderr=subprocess.DEVNULL, timeout=1.0
        ).strip()
        if "|||" in out:
            app, title = out.split("|||", 1)
            return {"title": title.strip(), "app": app.strip(), "source": "macos"}
        if out:
            return {"title": "", "app": out, "source": "macos"}
    except Exception:
        pass
    return {"title": "", "app": "", "source": "macos"}


def list_macos_apps() -> list[dict]:
    """Discover installed macOS `.app` bundles."""
    if not IS_MAC:
        return []
    entries: dict[str, dict] = {}
    roots = [
        Path("/Applications"),
        Path("/System/Applications"),
        Path("/System/Applications/Utilities"),
        Path.home() / "Applications",
    ]
    for root in roots:
        if not root.is_dir():
            continue
        try:
            for p in root.iterdir():
                if p.suffix.lower() != ".app":
                    continue
                nm = p.stem.strip()
                if not nm:
                    continue
                key = nm.lower()
                if key not in entries:
                    entries[key] = {
                        "name": nm,
                        "generic": "",
                        "exec": str(p),
                        "desktop": f"mac:{key}",
                        "keywords": [key],
                        "wm_class": nm,
                    }
        except OSError:
            pass
    return list(entries.values())


def focus_app(name: str) -> bool:
    """Activate an already-running macOS application by name."""
    if not IS_MAC or not name:
        return False
    safe = name.replace('"', '\\"')
    script = (
        f'tell application "System Events" to set runningList to name of every application process\n'
        f'if runningList contains "{safe}" then\n'
        f'  tell application "{safe}" to activate\n'
        f'  return "OK"\n'
        f'end if\n'
        f'return ""'
    )
    try:
        out = subprocess.check_output(
            ["osascript", "-e", script], text=True, stderr=subprocess.DEVNULL, timeout=1.5
        ).strip()
        return out == "OK"
    except Exception:
        return False


def launch_app(name_or_path: str) -> bool:
    """Open a macOS app by `.app` path or application name."""
    if not IS_MAC or not name_or_path:
        return False
    try:
        cmd = ["open", name_or_path] if name_or_path.endswith(".app") else ["open", "-a", name_or_path]
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Media & Power Controls
# ---------------------------------------------------------------------------
def media_control(action: str) -> bool:
    """Control Spotify or Apple Music playback (or system volume) on macOS."""
    if not IS_MAC:
        return False
    act = (action or "").strip().lower()
    if act in ("vol_up", "vol_down", "mute"):
        scr = {
            "vol_up": "set volume output volume ((output volume of (get volume settings)) + 10)",
            "vol_down": "set volume output volume ((output volume of (get volume settings)) - 10)",
            "mute": "set volume output muted (not (output muted of (get volume settings)))",
        }[act]
        try:
            subprocess.run(["osascript", "-e", scr], check=True, timeout=1.5,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except Exception:
            return False

    as_cmd = {
        "play_pause": "playpause",
        "play": "play",
        "pause": "pause",
        "next": "next track",
        "previous": "previous track",
    }.get(act)
    if not as_cmd:
        return False

    for app_name in ("Spotify", "Music"):
        scr = (
            f'tell application "System Events" to set isRun to (name of processes) contains "{app_name}"\n'
            f'if isRun then\n'
            f'  tell application "{app_name}" to {as_cmd}\n'
            f'  return "OK"\n'
            f'end if'
        )
        try:
            out = subprocess.check_output(["osascript", "-e", scr], text=True, stderr=subprocess.DEVNULL, timeout=1.5).strip()
            if out == "OK":
                return True
        except Exception:
            pass
    return False


def power_action(kind: str) -> tuple[bool, str]:
    """Execute macOS lock/sleep/restart/shutdown."""
    if not IS_MAC:
        return False, "Not macOS"
    k = (kind or "").strip().lower()
    try:
        if k == "lock":
            subprocess.Popen(["pmset", "displaysleepnow"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True, "Display locked."
        if k == "sleep":
            subprocess.Popen(["pmset", "sleepnow"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True, "Putting Mac to sleep…"
        if k == "restart":
            subprocess.Popen(["osascript", "-e", 'tell app "System Events" to restart'])
            return True, "Restarting Mac…"
        if k == "shutdown":
            subprocess.Popen(["osascript", "-e", 'tell app "System Events" to shut down'])
            return True, "Shutting down Mac…"
    except Exception as e:
        return False, f"Power action failed: {e}"
    return False, f"Unknown power action: {kind}"


# ---------------------------------------------------------------------------
# Floating windows on every Space (pill + avatar), via the Objective-C runtime (no pyobjc needed)
# ---------------------------------------------------------------------------
_NS_CAN_JOIN_ALL_SPACES = 1 << 0
_NS_STATIONARY = 1 << 4
_NS_IGNORES_CYCLE = 1 << 6
_NS_FULL_SCREEN_AUXILIARY = 1 << 8
_NS_STATUS_WINDOW_LEVEL = 25          # above normal and floating windows, below menus and alerts
_NS_ACTIVATION_ACCESSORY = 1          # no Dock icon or menu bar, like a menu-bar utility
_objc = None


def _objc_lib():
    global _objc
    if _objc is None:
        import ctypes
        import ctypes.util
        lib = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc") or "/usr/lib/libobjc.A.dylib")
        lib.objc_getClass.restype = ctypes.c_void_p
        lib.objc_getClass.argtypes = [ctypes.c_char_p]
        lib.sel_registerName.restype = ctypes.c_void_p
        lib.sel_registerName.argtypes = [ctypes.c_char_p]
        ctypes.cdll.LoadLibrary("/System/Library/Frameworks/AppKit.framework/AppKit")
        _objc = lib
    return _objc


def _send(obj, selector: str, *args, restype=None, argtypes=()):
    """objc_msgSend with an exact prototype (required on Apple Silicon, where it is not variadic)."""
    import ctypes
    lib = _objc_lib()
    proto = ctypes.CFUNCTYPE(restype or ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, *argtypes)
    fn = proto(ctypes.cast(lib.objc_msgSend, ctypes.c_void_p).value)
    return fn(obj, lib.sel_registerName(selector.encode()), *args)


def _is_cocoa_qpa() -> bool:
    """True only when Qt is actually running on the native macOS Cocoa platform plugin.
    Under headless CI (`QT_QPA_PLATFORM=offscreen` / `minimal`), Qt's `winId()` is a small synthetic integer
    (e.g. `1`), NOT an Objective-C `NSView*` pointer — passing it to `objc_msgSend` would segfault."""
    if not IS_MAC:
        return False
    env_qpa = os.environ.get("QT_QPA_PLATFORM", "").strip().lower()
    if env_qpa and env_qpa.split(":", 1)[0] != "cocoa":
        return False
    try:
        from PyQt6.QtGui import QGuiApplication
        inst = QGuiApplication.instance()
        if inst is not None and (QGuiApplication.platformName() or "").strip().lower() != "cocoa":
            return False
    except Exception:
        pass
    return True


def make_accessory_app() -> bool:
    """Run this process as an accessory app: no Dock icon, and its windows may float over full-screen apps."""
    if not _is_cocoa_qpa():
        return False
    try:
        import ctypes
        app = _send(_objc_lib().objc_getClass(b"NSApplication"), "sharedApplication")
        if not app:
            return False
        return bool(_send(app, "setActivationPolicy:", ctypes.c_long(_NS_ACTIVATION_ACCESSORY),
                          restype=ctypes.c_bool, argtypes=(ctypes.c_long,)))
    except Exception:
        return False


def pin_window_all_spaces(win_id: int) -> bool:
    """Keep a Qt window (its winId() is an NSView* under Cocoa) on every Space and over full-screen apps,
    floating above normal windows and never hiding when another app becomes active."""
    if not _is_cocoa_qpa() or not win_id:
        return False
    try:
        wid = int(win_id)
        if wid <= 0x100000:  # synthetic non-pointer ID (e.g. QOffscreenWindow sequential ID 1, 2, ...)
            return False
        import ctypes
        view_ptr = ctypes.c_void_p(wid)
        lib = _objc_lib()
        win_sel = lib.sel_registerName(b"window")
        if not _send(view_ptr, "respondsToSelector:", ctypes.c_void_p(win_sel),
                     restype=ctypes.c_bool, argtypes=(ctypes.c_void_p,)):
            return False
        window = _send(view_ptr, "window")
        if not window:
            return False
        behavior = _NS_CAN_JOIN_ALL_SPACES | _NS_STATIONARY | _NS_IGNORES_CYCLE | _NS_FULL_SCREEN_AUXILIARY
        _send(window, "setCollectionBehavior:", ctypes.c_ulong(behavior), restype=ctypes.c_void_p,
              argtypes=(ctypes.c_ulong,))
        _send(window, "setLevel:", ctypes.c_long(_NS_STATUS_WINDOW_LEVEL), restype=ctypes.c_void_p,
              argtypes=(ctypes.c_long,))
        _send(window, "setHidesOnDeactivate:", ctypes.c_bool(False), restype=ctypes.c_void_p,
              argtypes=(ctypes.c_bool,))
        _send(window, "setCanHide:", ctypes.c_bool(False), restype=ctypes.c_void_p, argtypes=(ctypes.c_bool,))
        return True
    except Exception:
        return False
