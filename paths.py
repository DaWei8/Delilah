"""Where Delilah keeps things. The program folder holds only the program; everything that belongs to the
person using her lives in that person's own folders, so the program can be copied, packaged or reinstalled
without carrying anyone's data with it.

    PROGRAM       code, sounds, artwork: read-only, the same for everyone
    data_dir()    what you have made and what she has learned: databases, meetings, routines
    config_dir()  your settings, profile, contacts, sign-ins
    cache_dir()   things she can rebuild: speech cache, scans, copies of browser history
    models_dir()  the AI models: large, the same for everyone, downloaded once

                  Linux                      macOS                                   Windows
    data          ~/.local/share/delilah     ~/Library/Application Support/Delilah   %APPDATA%\\Delilah
    config        ~/.config/delilah          ~/Library/Application Support/Delilah   %APPDATA%\\Delilah
    cache         ~/.cache/delilah           ~/Library/Caches/Delilah                %LOCALAPPDATA%\\Delilah\\Cache

Set DELILAH_HOME to keep all of it under one folder instead (data/, config/, cache/ inside it): a
portable install, a second profile, or a clean start for testing. DELILAH_MODELS moves the models.

This module imports nothing from Delilah, so anything can import it.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

PROGRAM = Path(__file__).resolve().parent
_made: set[str] = set()


def _mk(p: Path) -> Path:
    key = str(p)
    if key not in _made:
        try:
            p.mkdir(parents=True, exist_ok=True)
            if sys.platform != "win32" and os.name == "posix":
                p.chmod(0o700)                 # personal data: no one else on the computer reads it
        except OSError:
            pass
        _made.add(key)
    return p


def _home_override() -> Path | None:
    h = os.environ.get("DELILAH_HOME", "").strip()
    return Path(h).expanduser() if h else None


def _env_dir(name: str, fallback: Path) -> Path:
    v = os.environ.get(name, "").strip()
    return Path(v) if v and os.path.isabs(v) else fallback


def data_dir() -> Path:
    root = _home_override()
    if root:
        return _mk(root / "data")
    home = Path.home()
    if sys.platform == "darwin":
        return _mk(home / "Library" / "Application Support" / "Delilah")
    if sys.platform == "win32":
        return _mk(_env_dir("APPDATA", home / "AppData" / "Roaming") / "Delilah")
    return _mk(_env_dir("XDG_DATA_HOME", home / ".local" / "share") / "delilah")


def config_dir() -> Path:
    root = _home_override()
    if root:
        return _mk(root / "config")
    if sys.platform in ("darwin", "win32"):
        return data_dir()
    return _mk(_env_dir("XDG_CONFIG_HOME", Path.home() / ".config") / "delilah")


def cache_dir() -> Path:
    root = _home_override()
    if root:
        return _mk(root / "cache")
    home = Path.home()
    if sys.platform == "darwin":
        return _mk(home / "Library" / "Caches" / "Delilah")
    if sys.platform == "win32":
        return _mk(_env_dir("LOCALAPPDATA", home / "AppData" / "Local") / "Delilah" / "Cache")
    return _mk(_env_dir("XDG_CACHE_HOME", home / ".cache") / "delilah")


def models_dir() -> Path:
    """DELILAH_MODELS if set; the program's own models folder when it has one (a source checkout); otherwise
    a models folder beside the user's data, where a packaged Delilah downloads them."""
    v = os.environ.get("DELILAH_MODELS", "").strip()
    if v:
        return _mk(Path(v).expanduser())
    bundled = PROGRAM / "models"
    if bundled.is_dir():
        return bundled
    return _mk(data_dir() / "models")


def data(*parts: str) -> Path:
    return data_dir().joinpath(*parts)


def config(*parts: str) -> Path:
    return config_dir().joinpath(*parts)


def cache(*parts: str) -> Path:
    return cache_dir().joinpath(*parts)


def log_file() -> Path:
    return cache("delilah.log")


def tidy(p) -> str:
    """A path as people write it: ~ for the home folder."""
    s = str(p)
    home = str(Path.home())
    return "~" + s[len(home):] if s.startswith(home) else s


def os_label() -> str:
    """Human-readable operating system name ('macOS', 'Windows', or 'Linux')."""
    if sys.platform == "darwin":
        return "macOS"
    if sys.platform == "win32":
        return "Windows"
    return "Linux"


def open_url_or_path(target) -> bool:
    """Open a URL, URI, file, or folder in the user's default browser / file manager across all 3 OSes.
    Never raises, so it is always safe to call directly from PyQt6 signal slots."""
    t = str(target or "").strip()
    if not t:
        return False
    try:
        import subprocess
        import webbrowser
        if t.startswith("~"):
            t = os.path.expanduser(t)
        if sys.platform == "darwin":
            subprocess.Popen(
                ["open", t],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
        if sys.platform == "win32":
            if t.startswith(("http://", "https://", "mailto:", "spotify:")):
                return bool(webbrowser.open(t))
            if hasattr(os, "startfile"):
                os.startfile(t)  # type: ignore[attr-defined]
                return True
            return bool(webbrowser.open(t))
        try:
            subprocess.Popen(
                ["xdg-open", t],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
        except OSError:
            return bool(webbrowser.open(t))
    except Exception:
        return False


def is_fresh() -> bool:
    """True when nobody has used Delilah here yet (no database), which is when first-run setup belongs."""
    return not data("delilah.db").exists()


def runtime_dir() -> Path:
    """Owner-only (0o700) ephemeral runtime directory ($XDG_RUNTIME_DIR/delilah or ~/.cache/delilah/run)."""
    xdg = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if xdg and os.path.isabs(xdg) and os.path.isdir(xdg):
        return _mk(Path(xdg) / "delilah")
    return _mk(cache_dir() / "run")


def is_inside_program(p: Path) -> bool:
    """True if path `p` sits inside the tracked repository/program tree."""
    try:
        p.resolve().relative_to(PROGRAM.resolve())
        return True
    except ValueError:
        return False


_HARDEN_DONE = False


def harden_permissions(force: bool = False):
    """Lock personal data, config, and cache directories to 0o700 and sensitive files to 0o600."""
    global _HARDEN_DONE
    if os.name != "posix":
        return
    if _HARDEN_DONE and not force:
        return
    roots = (data_dir(), config_dir(), cache_dir())
    stamp = cache_dir() / ".perms_hardened_v2"
    if not force and stamp.exists():
        try:
            import time as _t
            if (_t.time() - stamp.stat().st_mtime) < 3600 and all((r.stat().st_mode & 0o777) == 0o700 for r in roots):
                _HARDEN_DONE = True
                return
        except OSError:
            pass
    private_exts = {
        ".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3",
        ".json", ".toml", ".md", ".txt", ".log", ".png", ".jpg", ".wav", ".pem", ".key",
    }
    for root in roots:
        try:
            root.chmod(0o700)
        except OSError:
            pass
        for dirpath, dirnames, filenames in os.walk(root):
            # Skip large shared AI model weights and high-churn icon/browser caches
            dirnames[:] = [d for d in dirnames if d not in ("models", "icons", "GPUCache", "ScriptCache", "Cache_Data")]
            dp = Path(dirpath)
            try:
                dp.chmod(0o700)
            except OSError:
                pass
            for fn in filenames:
                fp = dp / fn
                if fp.is_symlink():
                    continue
                if fp.suffix.lower() in private_exts or fn in ("phone_key", "Cookies", "Login Data"):
                    try:
                        fp.chmod(0o600)
                    except OSError:
                        pass
    try:
        stamp.write_text("ok\n", encoding="utf-8")
        stamp.chmod(0o600)
    except OSError:
        pass
    _HARDEN_DONE = True
