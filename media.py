"""D-Bus MPRIS media control & platform search-and-play (Spotify, YouTube, YouTube Music)."""
import paths
import re
from pathlib import Path
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request


def _list_players() -> list[str]:
    if sys.platform in ("win32", "darwin"):
        return []
    try:
        out = subprocess.check_output(
            ["gdbus", "call", "--session",
             "--dest", "org.freedesktop.DBus",
             "--object-path", "/org/freedesktop/DBus",
             "--method", "org.freedesktop.DBus.ListNames"],
            text=True, timeout=2, stderr=subprocess.DEVNULL,
        )
        return re.findall(r"org\.mpris\.MediaPlayer2\.[A-Za-z0-9_.-]+", out)
    except Exception:
        return []


def _call(dest: str, method: str) -> bool:
    try:
        subprocess.run(
            ["gdbus", "call", "--session",
             "--dest", dest,
             "--object-path", "/org/mpris/MediaPlayer2",
             "--method", f"org.mpris.MediaPlayer2.Player.{method}"],
            check=True, timeout=2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return True
    except Exception:
        return False


def _get_prop(dest: str, prop: str) -> str:
    try:
        return subprocess.check_output(
            ["gdbus", "call", "--session",
             "--dest", dest,
             "--object-path", "/org/mpris/MediaPlayer2",
             "--method", "org.freedesktop.DBus.Properties.Get",
             "org.mpris.MediaPlayer2.Player", prop],
            text=True, timeout=2, stderr=subprocess.DEVNULL,
        )
    except Exception:
        return ""


def _pick_player() -> str | None:
    players = _list_players()
    if not players:
        return None
    for p in players:
        if "Playing" in _get_prop(p, "PlaybackStatus"):
            return p
    return players[0]


def pause_all_playing() -> list[str]:
    """Pause every MPRIS player that is playing; returns the ones paused (to resume later)."""
    paused = []
    for p in _list_players():
        if "Playing" in _get_prop(p, "PlaybackStatus") and _call(p, "Pause"):
            paused.append(p)
    return paused


def resume(players: list[str]) -> int:
    """Resume players we paused, unless the user has since stopped or changed them."""
    n = 0
    for p in players:
        if "Paused" in _get_prop(p, "PlaybackStatus") and _call(p, "Play"):
            n += 1
    return n


def control(cmd: str) -> tuple[bool, str]:
    """cmd in {'play_pause', 'pause', 'play', 'next', 'previous', 'now_playing'}."""
    if sys.platform == "win32":
        import win_platform
        msgs = {
            "play_pause": "Toggled playback.",
            "pause": "Paused media.",
            "play": "Resumed media.",
            "next": "Skipped to next track.",
            "previous": "Back to previous track.",
        }
        if cmd in msgs:
            ok = win_platform.media_control(cmd)
            return ok, msgs[cmd] if ok else "Media key failed."
        return False, "Now-playing metadata requires a media session."
    if sys.platform == "darwin":
        import mac_platform
        msgs = {
            "play_pause": "Toggled playback.",
            "pause": "Paused media.",
            "play": "Resumed media.",
            "next": "Skipped to next track.",
            "previous": "Back to previous track.",
        }
        if cmd in msgs:
            ok = mac_platform.media_control(cmd)
            return ok, msgs[cmd] if ok else "No active Spotify or Music player."
        return False, "Now-playing metadata requires an active media player."
    p = _pick_player()
    if not p:
        return False, "No active media player found."
    if cmd == "play_pause":
        return _call(p, "PlayPause"), "Toggled playback."
    if cmd == "pause":
        return _call(p, "Pause"), "Paused media."
    if cmd == "play":
        return _call(p, "Play"), "Resumed media."
    if cmd == "next":
        return _call(p, "Next"), "Skipped to next track."
    if cmd == "previous":
        return _call(p, "Previous"), "Back to previous track."
    if cmd == "now_playing":
        meta = _get_prop(p, "Metadata")
        title = re.search(r"'xesam:title':\s*<'([^']+)'>", meta)
        artist = re.search(r"'xesam:artist':\s*<\['([^']+)'", meta)
        if title and artist:
            return True, f"Now playing {title.group(1)} by {artist.group(1)}."
        if title:
            return True, f"Now playing {title.group(1)}."
        return True, f"Media active on {p.split('.')[-1]}."
    return False, "Unknown media command."


_IDENTITY: dict[str, str] = {}
_KIND_CACHE: dict[str, str] = {}
_ART_DIR = paths.cache("art")
MUSIC_APPS = re.compile(r"spotify|rhythmbox|lollypop|amberol|audacious|clementine|strawberry|cmus|mpd|elisa|tauon|"
                        r"quodlibet|deadbeef|gnome.?music|shortwave|tidal|deezer|soundcloud|youtube.?music|podcasts?", re.I)
VIDEO_APPS = re.compile(r"\bvlc\b|\bmpv\b|celluloid|totem|\bvideos\b|kodi|smplayer|haruna|netflix|showtime|plex", re.I)
BROWSERS = re.compile(r"chrom|brave|firefox|edge|vivaldi|opera|epiphany|instance", re.I)
AUDIO_EXT = (".mp3", ".flac", ".ogg", ".opus", ".m4a", ".wav", ".aac", ".wma")
VIDEO_EXT = (".mp4", ".mkv", ".webm", ".avi", ".mov", ".m4v", ".wmv", ".ts")


def _identity(dest: str) -> str:
    if dest not in _IDENTITY:
        try:
            out = subprocess.check_output(
                ["gdbus", "call", "--session", "--dest", dest, "--object-path", "/org/mpris/MediaPlayer2",
                 "--method", "org.freedesktop.DBus.Properties.Get", "org.mpris.MediaPlayer2", "Identity"],
                text=True, timeout=2, stderr=subprocess.DEVNULL)
            m = re.search(r"<'([^']+)'>", out)
            _IDENTITY[dest] = m.group(1) if m else ""
        except Exception:
            _IDENTITY[dest] = ""
    return _IDENTITY[dest] or dest.split(".")[-1].split("instance")[0].capitalize() or "Media"


def _local_art(art_url: str) -> str:
    """Local file for the artwork: file:// as-is, http(s) downloaded once into a small cache."""
    if not art_url:
        return ""
    if art_url.startswith("file://"):
        return urllib.parse.unquote(art_url[7:])
    if art_url.startswith(("http://", "https://")):
        import hashlib
        _ART_DIR.mkdir(parents=True, exist_ok=True)
        f = _ART_DIR / (hashlib.sha1(art_url.encode()).hexdigest()[:16] + ".img")
        if not f.exists():
            try:
                req = urllib.request.Request(art_url, headers={"User-Agent": "Mozilla/5.0 Delilah/1.0"})
                with urllib.request.urlopen(req, timeout=3) as r:
                    f.write_bytes(r.read(2_000_000))
                old = sorted(_ART_DIR.glob("*.img"), key=lambda x: x.stat().st_mtime)
                for x in old[:-40]:          # keep the cache tiny
                    x.unlink(missing_ok=True)
            except Exception:
                return ""
        return str(f)
    return ""


def _kind(dest: str, ident: str, url: str, art_path: str) -> str:
    """'music' or 'video', cheaply: the app, then the file type, then the artwork's shape
    (YouTube-style thumbnails are wide; album covers are square)."""
    who = f"{dest} {ident}"
    if MUSIC_APPS.search(who):
        return "music"
    low = url.lower().split("?")[0]
    if low.endswith(AUDIO_EXT):
        return "music"
    if low.endswith(VIDEO_EXT) or VIDEO_APPS.search(who) and not low:
        return "video"
    if art_path:
        if art_path in _KIND_CACHE:
            return _KIND_CACHE[art_path]
        try:
            from PIL import Image
            with Image.open(art_path) as im:
                w, h = im.size
            k = "video" if w / max(1, h) >= 1.25 else "music"
            _KIND_CACHE[art_path] = k
            if len(_KIND_CACHE) > 64:
                _KIND_CACHE.pop(next(iter(_KIND_CACHE)))
            return k
        except Exception:
            pass
    return "video" if BROWSERS.search(who) or VIDEO_APPS.search(who) else "music"


def get_now_playing() -> dict | None:
    """{'player', 'title', 'artist', 'status', 'kind', 'art', 'length', 'position', 't'} or None.
    length/position are seconds; position was sampled at time.monotonic() == t."""
    if sys.platform == "darwin":
        import mac_platform
        msgs = {
            "play_pause": "Toggled playback.",
            "pause": "Paused media.",
            "play": "Resumed media.",
            "next": "Skipped to next track.",
            "previous": "Back to previous track.",
        }
        if cmd in msgs:
            ok = mac_platform.media_control(cmd)
            return ok, msgs[cmd] if ok else "No active Spotify or Music player."
        return False, "Now-playing metadata requires an active media player."
    p = _pick_player()
    if not p:
        return None
    status_raw = _get_prop(p, "PlaybackStatus")
    status = "Playing" if "Playing" in status_raw else ("Paused" if "Paused" in status_raw else "Stopped")
    meta = _get_prop(p, "Metadata")
    title_m = re.search(r"'xesam:title':\s*<'((?:[^'\\]|\\.)*)'>", meta) or re.search(r"'xesam:title':\s*<\"([^\"]*)\">", meta)
    artist_m = re.search(r"'xesam:artist':\s*<\['((?:[^'\\]|\\.)*)'", meta)
    art_m = re.search(r"'mpris:artUrl':\s*<'([^']*)'>", meta)
    url_m = re.search(r"'xesam:url':\s*<'([^']*)'>", meta)
    len_m = re.search(r"'mpris:length':\s*<(?:int64|uint64)?\s*(\d+)>", meta)
    title = title_m.group(1).strip() if title_m else ""
    artist = artist_m.group(1).strip() if artist_m else ""
    if not title and status == "Stopped":
        return None
    ident = _identity(p)
    art = _local_art(art_m.group(1) if art_m else "")
    pos_m = re.search(r"(?:int64\s+|<)(\d+)>", _get_prop(p, "Position") or "")
    length = int(len_m.group(1)) / 1e6 if len_m else 0.0
    return {
        "player": ident,
        "dest": p,
        "title": title or f"{ident} media",
        "artist": artist,
        "status": status,
        "kind": _kind(p, ident, url_m.group(1) if url_m else "", art),
        "art": art,
        "length": round(length, 1),
        "position": round(int(pos_m.group(1)) / 1e6, 1) if pos_m and length else 0.0,
        "t": round(time.monotonic(), 1),
    }


def _dbus(dest: str, path: str, method: str, *args: str, timeout: float = 2) -> str:
    try:
        return subprocess.check_output(
            ["gdbus", "call", "--session", "--dest", dest, "--object-path", path, "--method", method, *args],
            text=True, timeout=timeout, stderr=subprocess.DEVNULL)
    except Exception:
        return ""


def focus_browser_tab(browser_pid: int, title: str) -> dict:
    """Ask the "Delilah Tabs" browser extension (browser-extension/, via browser_tabs_host.py)
    to switch to the tab named `title` (or any tab making sound). {} if it isn't installed."""
    import json, os, socket
    if not hasattr(os, "getuid") or not hasattr(socket, "AF_UNIX"):
        return {}
    run = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/delilah-{os.getuid()}"
    path = os.path.join(run, f"delilah-tabs-{browser_pid}.sock")
    if not os.path.exists(path):
        return {}
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(3)
            s.connect(path)
            s.sendall((json.dumps({"cmd": "focus", "title": title}) + "\n").encode())
            return json.loads(s.makefile().readline() or "{}")
    except Exception:
        return {}


def raise_player(dest: str | None = None, title: str = "") -> tuple[bool, str]:
    """Bring the app (or browser window) that is playing to the front.

    1. the player's own MPRIS Raise, when it supports it (Spotify, VLC, most music apps);
    2. Delilah's GNOME Shell extension, which focuses the player's window, preferring the one whose
       title matches what's playing (browsers name the window after the active tab);
    3. reopening the app from its desktop entry (not for browsers: that would open a new window).
    """
    dest = dest or _pick_player()
    if not dest:
        return False, "Nothing is playing."
    ident = _identity(dest)
    root = "/org/mpris/MediaPlayer2"
    if "true" in _dbus(dest, root, "org.freedesktop.DBus.Properties.Get", "org.mpris.MediaPlayer2", "CanRaise"):
        if _dbus(dest, root, "org.mpris.MediaPlayer2.Raise") != "":
            return True, f"Opened {ident}."
    pid_m = re.search(r"uint32\s+(\d+)", _dbus("org.freedesktop.DBus", "/org/freedesktop/DBus",
                                               "org.freedesktop.DBus.GetConnectionUnixProcessID", dest))
    pid = pid_m.group(1) if pid_m else "0"
    app = dest.split("MediaPlayer2.", 1)[-1].split(".instance")[0].split(".")[0]
    tab = focus_browser_tab(int(pid), title)       # browsers: switch to the playing tab first
    if tab.get("ok") and tab.get("title"):
        title = tab["title"]                        # the window is now named after that tab
    out = _dbus("org.delilah.Context", "/org/delilah/Context", "org.delilah.Context.ActivateWindow",
                pid, app, title[:40])
    got = re.search(r"\('((?:[^'\\]|\\.)*)',\)", out)
    if got and got.group(1):
        return True, f"Opened {ident}."
    entry = re.search(r"<'([^']+)'>", _dbus(dest, root, "org.freedesktop.DBus.Properties.Get",
                                            "org.mpris.MediaPlayer2", "DesktopEntry"))
    browsers = ("brave", "chrom", "firefox", "edge", "opera", "vivaldi")
    if entry and not any(b in entry.group(1).lower() for b in browsers) and shutil.which("gtk-launch"):
        subprocess.Popen(["gtk-launch", entry.group(1)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True, f"Opened {ident}."
    if not out:
        return False, "I need you to log out and back in once so I can bring windows forward."
    return False, f"I couldn't find {ident}'s window."


def _youtube_first_video_id(query: str) -> str:
    """Fetch the top YouTube watch?v= ID for a search query, or '' on failure."""
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        m = re.search(r'"videoId":"([A-Za-z0-9_-]{11})"', html)
        return m.group(1) if m else ""
    except Exception:
        return ""


def play_on_platform(query: str, platform: str = "") -> tuple[bool, str]:
    """Open a music platform (Spotify, YouTube, YouTube Music), search, and start playback."""
    q = (query or "").strip()
    if not q:
        return False, "What song or artist should I play?"

    plat = (platform or "").strip().lower()
    if not plat:
        plat = "spotify" if shutil.which("spotify") else "youtube"

    if "youtube music" in plat or "yt music" in plat:
        vid = _youtube_first_video_id(q)
        target = f"https://music.youtube.com/watch?v={vid}" if vid else f"https://music.youtube.com/search?q={urllib.parse.quote_plus(q)}"
        subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True, f"Playing {q} on YouTube Music." if vid else f"Opened YouTube Music search for {q}."

    if "youtube" in plat or "yt" == plat:
        vid = _youtube_first_video_id(q)
        target = f"https://www.youtube.com/watch?v={vid}&autoplay=1" if vid else f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(q)}"
        subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True, f"Playing {q} on YouTube." if vid else f"Opened YouTube search for {q}."

    if "spotify" in plat:
        was_running = any("spotify" in p.lower() for p in _list_players())
        uri = "spotify:search:" + urllib.parse.quote(q)
        subprocess.Popen(["xdg-open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(2.2 if was_running else 4.2)
        clicked = False
        try:
            import screen_control
            pos = screen_control.find_on_screen("Songs", allow_portal=False)
            if pos:
                screen_control.click_at(pos[0] + 40, pos[1] + 48, double=True)
                clicked = True
            else:
                # Use Spotify XWayland window geometry + ydotool to double-click the 1st song row
                wids = subprocess.check_output(["xdotool", "search", "--class", "spotify"], text=True, timeout=2).split()
                for w in wids:
                    g = subprocess.check_output(["xdotool", "getwindowgeometry", "--shell", w], text=True, timeout=2)
                    kv = dict(re.findall(r"(\w+)=(\S+)", g))
                    ww, wh = int(kv.get("WIDTH", 0)), int(kv.get("HEIGHT", 0))
                    if ww > 400 and wh > 300:
                        wx, wy = int(kv.get("X", 0)), int(kv.get("Y", 0))
                        subprocess.run(["xdotool", "windowactivate", "--sync", w],
                                       timeout=2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        time.sleep(0.25)
                        screen_control.click_at(wx + int(ww * 0.55), wy + 195, double=True)
                        clicked = True
                        break
        except Exception:
            pass
        if not clicked:
            control("play")
        return True, f"Playing {q} on Spotify." if clicked else f"Opened Spotify search for {q}."

    # Generic fallback: search on YouTube
    vid = _youtube_first_video_id(q)
    target = f"https://www.youtube.com/watch?v={vid}&autoplay=1" if vid else f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(q)}"
    subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True, f"Playing {q}."
