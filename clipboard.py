"""Cross-platform clipboard reader, dictation typing/editing, and window control."""
import subprocess
import sys


def read_clipboard(max_chars: int = 2000) -> str:
    """Read current clipboard text on Windows (Win32), macOS (pbpaste), or Linux (wl-paste/xclip)."""
    if sys.platform == "win32":
        try:
            import ctypes
            u32 = ctypes.windll.user32
            k32 = ctypes.windll.kernel32
            if u32.OpenClipboard(0):
                try:
                    h = u32.GetClipboardData(13)  # CF_UNICODETEXT
                    if h:
                        k32.GlobalLock.restype = ctypes.c_wchar_p
                        ptr = k32.GlobalLock(h)
                        if ptr:
                            txt = str(ptr)
                            k32.GlobalUnlock(h)
                            return txt.strip()[:max_chars]
                finally:
                    u32.CloseClipboard()
        except Exception:
            pass
        return ""
    if sys.platform == "darwin":
        try:
            out = subprocess.check_output(["pbpaste"], text=True, timeout=1.5, stderr=subprocess.DEVNULL)
            return (out or "").strip()[:max_chars]
        except Exception:
            return ""
    for cmd in (["wl-paste", "--no-newline"], ["xclip", "-o", "-selection", "clipboard"]):
        try:
            out = subprocess.check_output(cmd, text=True, timeout=2, stderr=subprocess.DEVNULL)
            if out.strip():
                return out.strip()[:max_chars]
        except Exception:
            continue
    return ""


def type_text(text: str) -> bool:
    """Type dictated text into the currently focused window (GNOME Wayland via ydotool)."""
    t = text.strip()
    if not t:
        return False
    for cmd in (
        ["ydotool", "type", "--delay", "40", "--key-delay", "6", t],
        ["xdotool", "type", "--clearmodifiers", "--delay", "8", t],
    ):
        try:
            subprocess.run(cmd, check=True, timeout=15,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except Exception:
            continue
    return False


def ydotool_keys(key_args: list[str], xdo_fallback: list[str] | None = None) -> bool:
    """Send key chords via xdotool (X11/XWayland) first, falling back to ydotool."""
    import os
    if xdo_fallback:
        try:
            env = dict(os.environ)
            env.setdefault("DISPLAY", ":0")
            subprocess.run(["xdotool", "key", "--clearmodifiers", *xdo_fallback],
                           env=env, check=True, timeout=5,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except Exception:
            pass
    if key_args:
        try:
            subprocess.run(["ydotool", "key", *key_args], check=True, timeout=5,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except Exception:
            pass
    return False


def send_backspaces(count: int) -> bool:
    """Erase `count` characters in chunks of up to 25 BackSpace events."""
    n = max(0, int(count))
    if not n:
        return True
    ok = True
    while n > 0:
        chunk = min(25, n)
        ok = ok and ydotool_keys(["14:1", "14:0"] * chunk, ["BackSpace"] * chunk)
        n -= chunk
    return ok


def dictation_key_action(kind: str) -> bool:
    """Execute inline editing / navigation chords while dictating."""
    mapping = {
        "delete_word": (["29:1", "14:1", "14:0", "29:0"], ["ctrl+BackSpace"]),
        "enter":       (["28:1", "28:0"], ["Return"]),
        "paragraph":   (["28:1", "28:0", "28:1", "28:0"], ["Return", "Return"]),
        "tab":         (["15:1", "15:0"], ["Tab"]),
        "select_all":  (["29:1", "30:1", "30:0", "29:0"], ["ctrl+a"]),
    }
    pair = mapping.get(kind)
    return ydotool_keys(pair[0], pair[1]) if pair else False


_WINDOW_ACTIONS = {
    "snap_left":           (["125:1", "105:1", "105:0", "125:0"], "Snapped window left."),
    "snap_right":          (["125:1", "106:1", "106:0", "125:0"], "Snapped window right."),
    "maximize":            (["125:1", "103:1", "103:0", "125:0"], "Maximized window."),
    "restore":             (["125:1", "108:1", "108:0", "125:0"], "Restored window."),
    "minimize":            (["125:1", "35:1", "35:0", "125:0"], "Minimized window."),
    "show_desktop":        (["125:1", "32:1", "32:0", "125:0"], "Showing desktop."),
    "next_workspace":      (["29:1", "56:1", "106:1", "106:0", "56:0", "29:0"], "Switched to next workspace."),
    "prev_workspace":      (["29:1", "56:1", "105:1", "105:0", "56:0", "29:0"], "Switched to previous workspace."),
    "move_next_workspace": (["29:1", "42:1", "56:1", "106:1", "106:0", "56:0", "42:0", "29:0"], "Moved window to next workspace."),
    "move_prev_workspace": (["29:1", "42:1", "56:1", "105:1", "105:0", "56:0", "42:0", "29:0"], "Moved window to previous workspace."),
    "close_window":        (["56:1", "62:1", "62:0", "56:0"], "Closed window."),
}
_WINDOW_SYNONYMS = {
    "left": "snap_left",
    "right": "snap_right",
    "unmaximize": "restore",
    "desktop": "show_desktop",
    "close": "close_window",
}


def window_action(action: str) -> tuple[bool, str]:
    """Perform a GNOME Wayland window or workspace action via Super/Ctrl+Alt chords."""
    k = (action or "").strip().lower().replace(" ", "_")
    k = _WINDOW_SYNONYMS.get(k, k)
    spec = _WINDOW_ACTIONS.get(k)
    if not spec:
        return False, f"Unknown window action: {action}"
    keys, label = spec
    return (True, label) if ydotool_keys(keys) else (False, "Couldn't control window.")
