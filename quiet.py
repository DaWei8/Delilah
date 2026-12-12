"""Do not disturb. While you are in a meeting or taking notes, Delilah keeps her own announcements to
herself: break reminders, check-ins, system notices, new mail, task reminders, the news.

    reason()   why she is holding back right now ("" when she isn't)
    active()   bool(reason())
    hold()     keep something to mention once you are free
    take()     what was kept, emptied

She counts you as busy when she is recording a meeting, another app is using the microphone (a call),
a voice memo is recording, or you are dictating: then everything waits. During a focus session (Focus 25m,
Deep 50m, Focus till meeting) only what isn't urgent waits, and other apps' pop-ups are switched off too.
Answers to things you ask her are never held.
"""
from __future__ import annotations

import threading
import time

import config

dictating_fn = lambda: False        # set by the assistant: True while dictation is on
pill_active_fn = lambda: False      # set by the GUI: True while Delilah's Pill is visible and not paused
_lock = threading.Lock()
_banner_lock = threading.Lock()
_held: list[tuple[str, str]] = []
_call = {"t": 0.0, "apps": []}


def _on_call() -> list[str]:
    """Other apps using the microphone. Asked at most every 10 seconds (it runs a system tool)."""
    now = time.time()
    if now - _call["t"] > 10:
        _call["t"] = now
        try:
            import meetings
            _call["apps"] = meetings.mic_apps()
        except Exception:
            _call["apps"] = []
    return _call["apps"]


_mode = {"t": 0.0, "on": False}


def focus_mode_on() -> bool:
    """The focus mode button on the pill: on until you turn it off. Read at most every 2 seconds."""
    now = time.time()
    if now - _mode["t"] > 2:
        _mode["t"] = now
        try:
            import store
            _mode["on"] = store.get_setting("focus_mode", "") == "1"
        except Exception:
            pass
    return _mode["on"]


def set_focus_mode(on: bool):
    import store
    store.set_setting("focus_mode", "1" if on else "")
    _mode.update(t=time.time(), on=bool(on))
    threading.Thread(target=sync_banners, daemon=True).start()     # other apps' pop-ups follow at once


def focusing() -> bool:
    """Focus mode is on, or a focus session is running (a timer whose name has "focus" in it, not paused)."""
    if not getattr(config, "QUIET_IN_FOCUS", True):
        return False
    if focus_mode_on():
        return True
    try:
        import sqlite3
        import timers
        con = sqlite3.connect(str(timers.DB_PATH), timeout=2)
        try:
            row = con.execute("SELECT 1 FROM timers WHERE kind='timer' AND status='pending' AND fire_at > ? "
                              "AND lower(label) LIKE '%focus%' LIMIT 1", (time.time(),)).fetchone()
        finally:
            con.close()
        return row is not None
    except Exception:
        return False


def reason(urgent: bool = False) -> str:
    """Why to hold something back now. Urgent things wait only for meetings and note-taking, not focus."""
    if not urgent and focusing():
        return "in a focus session"
    if not getattr(config, "QUIET_IN_MEETINGS", True):
        return ""
    try:
        import meetings
        if meetings.recording():
            return "taking meeting notes"
    except Exception:
        pass
    try:
        import memos
        if memos.recording():
            return "recording a memo"
    except Exception:
        pass
    try:
        if dictating_fn():
            return "dictating"
    except Exception:
        pass
    if _on_call():
        return "on a call"
    return ""


def active(urgent: bool = False) -> bool:
    return bool(reason(urgent))


# ---- other apps' pop-ups (GNOME Do Not Disturb), while Delilah's Pill handles notifications or Focus runs ----
_BANNERS = ["org.gnome.desktop.notifications", "show-banners"]


def pill_owns_banners() -> bool:
    """True when Delilah's Pill is actively displaying notifications and should suppress duplicate OS pop-ups."""
    if not getattr(config, "PILL_REPLACES_OS_BANNERS", True):
        return False
    try:
        if not pill_active_fn():
            return False
    except Exception:
        return False
    try:
        import notifications
        if notifications.get_notification_mode() == "ignore_all":
            return False
    except Exception:
        pass
    return True


def dismiss_active_banner():
    """Hide any active GNOME top-center banner (e.g. critical-urgency pop-up) while keeping it in the tray."""
    import shutil
    import subprocess
    if not shutil.which("gdbus"):
        return
    try:
        subprocess.Popen(
            [
                "gdbus", "call", "--session",
                "--dest", "org.delilah.Context",
                "--object-path", "/org/delilah/Context",
                "--method", "org.delilah.Context.DismissBanner",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


def sync_banners(force_release: bool = False):
    """Suppress duplicate desktop pop-up banners while Delilah's Pill is active (or during a Focus session)
    and restore them automatically when paused, switched to ignore_all, or stopped. Only undoes what Delilah
    switched off herself: if you already had Do Not Disturb on manually, it is left alone."""
    import shutil
    import subprocess
    if not shutil.which("gsettings"):
        return
    with _banner_lock:
        try:
            import store
            mine = store.get_setting("focus_dnd", "") == "1"
            want_suppress = (not force_release) and (
                pill_owns_banners()
                or (focusing() and getattr(config, "FOCUS_BLOCKS_APP_POPUPS", True))
            )
            if want_suppress:
                on = subprocess.run(
                    ["gsettings", "get", *_BANNERS], capture_output=True, text=True, timeout=3
                ).stdout.strip()
                if on == "true":
                    subprocess.run(["gsettings", "set", *_BANNERS, "false"], timeout=3)
                    store.set_setting("focus_dnd", "1")
            elif mine:
                subprocess.run(["gsettings", "set", *_BANNERS, "true"], timeout=3)
                store.set_setting("focus_dnd", "")
        except Exception as e:
            print(f"[quiet] pop-up switch failed: {e}", flush=True)


def release_banners():
    """Restore native desktop notification banners when Delilah pauses or exits."""
    sync_banners(force_release=True)


def hold(title: str, text: str):
    with _lock:
        if (title, text) not in _held:
            _held.append((title, text))
            del _held[:-8]                       # a long meeting shouldn't end in a wall of notices


def take() -> list[tuple[str, str]]:
    with _lock:
        out = list(_held)
        _held.clear()
    return out
