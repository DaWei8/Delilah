"""What Delilah knows about "right now": focused window, clipboard / selection, weather,
battery, media, upcoming alarms & events, recent conversation and remembered facts.

snapshot() is cheap (~20-60 ms; weather is cached) and is attached to history rows and
fed to the local agent so "this", "that error" or "here" can be resolved.
Everything stays on this machine; weather only sends your saved GNOME Weather
coordinates to open-meteo.com.
"""
import datetime as dt
import json
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import config

_weather = {"t": 0.0, "val": None}
_wlock = threading.Lock()

WMO = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "foggy", 48: "foggy",
       51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain",
       65: "heavy rain", 66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snow",
       75: "heavy snow", 80: "rain showers", 81: "rain showers", 82: "violent rain showers",
       95: "thunderstorms", 96: "thunderstorms with hail", 99: "thunderstorms with hail"}


def _run(cmd, timeout=1.5) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except Exception:
        return ""


# ------------------------------------------------------------------ focused window
def focused_window(fast_only: bool = False) -> dict:
    if sys.platform == "win32":
        try:
            import win_platform
            w = win_platform.active_window()
            if w and (w.get("title") or w.get("app")):
                return w
        except Exception:
            pass
        return {}
    if sys.platform == "darwin":
        try:
            import mac_platform
            w = mac_platform.active_window()
            if w and (w.get("title") or w.get("app")):
                return w
        except Exception:
            pass
        return {}
    try:
        import mem_governor
        cls, title = mem_governor.x11_active_window()
        if title or cls:
            return {"title": title, "wm_class": cls, "app": _app_name({"wm_class": cls}) or _guess_app(title), "source": "x11-ctypes"}
    except Exception:
        pass
    if fast_only:
        return {}
    out = _run(["gdbus", "call", "--session", "--dest", "org.delilah.Context",
                "--object-path", "/org/delilah/Context", "--method", "org.delilah.Context.FocusedWindow"], 0.6)
    m = re.match(r"^\('(.*)',\)$", out, re.S)
    if m:
        try:
            w = json.loads(m.group(1).replace("\\'", "'"))
            if w:
                w["app"] = _app_name(w)
                w["source"] = "gnome-extension"
                return w
        except Exception:
            pass
    # Fallback: only sees XWayland windows
    title = _run(["xdotool", "getactivewindow", "getwindowname"], 0.5)
    if title:
        return {"title": title, "app": _guess_app(title), "source": "xdotool"}
    return {}


def _app_name(w: dict) -> str:
    for key in ("app_id", "wm_class"):
        v = (w.get(key) or "").split(".")[-1]
        if v:
            return {"Code": "VS Code", "code": "VS Code", "Terminal": "Terminal", "Nautilus": "Files",
                    "firefox": "Firefox", "google-chrome": "Chrome"}.get(v, v.replace("-", " ").title())
    return ""


def _guess_app(title: str) -> str:
    for sep in (" — ", " - ", " – "):
        if sep in title:
            return title.rsplit(sep, 1)[-1].strip()
    return ""


# ------------------------------------------------------------------ text the user is looking at
def clipboard() -> str:
    from clipboard import read_clipboard
    return read_clipboard(max_chars=1500)


def selection() -> str:
    """Currently highlighted text (primary selection)."""
    for cmd in (["wl-paste", "--primary", "--no-newline"], ["xclip", "-o", "-selection", "primary"]):
        out = _run(cmd, 1.0)
        if out:
            return out[:1500]
    return ""


# ------------------------------------------------------------------ utilities
def battery() -> dict:
    for bat in sorted(Path("/sys/class/power_supply").glob("BAT*")):
        try:
            return {"percent": int((bat / "capacity").read_text().strip()),
                    "status": (bat / "status").read_text().strip().lower()}
        except Exception:
            continue
    return {}


def weather_location():
    """Location from config, GNOME Weather (Linux), or cached HTTPS IP geolocation (macOS / Windows / non-GNOME)."""
    if config.WEATHER_LAT is not None and config.WEATHER_LON is not None:
        return config.WEATHER_LAT, config.WEATHER_LON, config.WEATHER_PLACE or "your location"
    if sys.platform.startswith("linux"):
        for schema in ("org.gnome.Weather", "org.gnome.shell.weather"):
            out = _run(["gsettings", "get", schema, "locations"])
            m = re.search(r"\('([^']+)',\s*'[^']*',\s*\w+,\s*\[\(([-\d.e]+),\s*([-\d.e]+)\)\]", out)
            if m:
                import math
                return math.degrees(float(m.group(2))), math.degrees(float(m.group(3))), m.group(1)
    # Cross-platform cached IP geolocation fallback (macOS, Windows, and non-GNOME Linux)
    import paths
    cache_p = paths.cache("weather_loc.json")
    try:
        if cache_p.is_file() and (time.time() - cache_p.stat().st_mtime) < 12 * 3600:
            obj = json.loads(cache_p.read_text(encoding="utf-8"))
            if obj.get("lat") is not None and obj.get("lon") is not None:
                return float(obj["lat"]), float(obj["lon"]), str(obj.get("city") or "your location")
    except Exception:
        pass
    import net_env
    net_env.configure_network_env()
    for url, lat_k, lon_k, city_k in (
        ("https://ipwho.is/", "latitude", "longitude", "city"),
        ("https://get.geojs.io/v1/ip/geo.json", "latitude", "longitude", "city"),
    ):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Delilah/1.0"})
            with urllib.request.urlopen(req, timeout=3.0) as r:
                d = json.loads(r.read().decode("utf-8", errors="ignore"))
            if d.get(lat_k) is not None and d.get(lon_k) is not None:
                lat, lon = float(d[lat_k]), float(d[lon_k])
                city = str(d.get(city_k) or "your location").strip()
                try:
                    cache_p.write_text(json.dumps({"lat": lat, "lon": lon, "city": city}), encoding="utf-8")
                except OSError:
                    pass
                return lat, lon, city
        except Exception:
            continue
    return None


def weather(force: bool = False) -> dict:
    with _wlock:
        if not force and _weather["val"] and time.time() - _weather["t"] < config.WEATHER_CACHE_MIN * 60:
            return _weather["val"]
        loc = weather_location()
        if not loc:
            return {}
        lat, lon, place = loc
        url = ("https://api.open-meteo.com/v1/forecast?"
               f"latitude={lat:.3f}&longitude={lon:.3f}"
               "&current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m"
               "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code"
               "&timezone=auto&forecast_days=3")
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Delilah/1.0"}),
                                        timeout=4) as r:
                d = json.loads(r.read())
        except Exception:
            return _weather["val"] or {}
        cur, daily = d.get("current", {}), d.get("daily", {})
        days = []
        for i, date in enumerate(daily.get("time", [])):
            days.append({"date": date, "max": daily["temperature_2m_max"][i], "min": daily["temperature_2m_min"][i],
                         "rain": daily["precipitation_probability_max"][i],
                         "sky": WMO.get(daily["weather_code"][i], "")})
        val = {"place": place, "temp": cur.get("temperature_2m"), "feels": cur.get("apparent_temperature"),
               "humidity": cur.get("relative_humidity_2m"), "wind": cur.get("wind_speed_10m"),
               "sky": WMO.get(cur.get("weather_code"), ""), "days": days}
        _weather.update(t=time.time(), val=val)
        return val


def weather_sentence(day_offset: int = 0) -> str:
    w = weather()
    if not w:
        return "I couldn't get the weather right now."
    if day_offset == 0:
        today = w["days"][0] if w.get("days") else {}
        s = f"It's {round(w['temp'])} degrees and {w['sky']} in {w['place']}"
        if w.get("feels") is not None and abs(w["feels"] - w["temp"]) >= 2:
            s += f", feels like {round(w['feels'])}"
        if today:
            s += f". High of {round(today['max'])}"
            if today.get("rain", 0) >= 30:
                s += f", {today['rain']} percent chance of rain"
        return s + "."
    if len(w.get("days", [])) > day_offset:
        d = w["days"][day_offset]
        name = "Tomorrow" if day_offset == 1 else dt.date.fromisoformat(d["date"]).strftime("%A")
        s = f"{name} in {w['place']}: {d['sky']}, {round(d['min'])} to {round(d['max'])} degrees"
        if d.get("rain", 0) >= 30:
            s += f", {d['rain']} percent chance of rain"
        return s + "."
    return "I only have a three day forecast."


def now_playing() -> str:
    try:
        from media import control
        ok, msg = control("now_playing")
        return msg if ok else ""
    except Exception:
        return ""


def fast_snapshot() -> dict:
    """Zero-subprocess (<0.08 ms) snapshot for history logging & non-deictic commands."""
    now = dt.datetime.now()
    from when import clock
    snap = {"now": f"{now:%A} {now.day} {now:%B %Y}, " + clock(now)}
    if "window" in config.CONTEXT_SOURCES:
        w = focused_window(fast_only=True)
        if w:
            snap["window"] = {"app": w.get("app", ""), "title": w.get("title", "")[:160]}
    if "system" in config.CONTEXT_SOURCES:
        b = battery()
        if b:
            snap["battery"] = f"{b['percent']}% ({b['status']})"
    if "weather" in config.CONTEXT_SOURCES and _weather["val"]:
        w = _weather["val"]
        snap["weather"] = f"{round(w['temp'])}°C {w['sky']} in {w['place']}"
    return snap


# ------------------------------------------------------------------ snapshot
def snapshot(include_text: bool = True, include_weather: bool = True) -> dict:
    now = dt.datetime.now()
    from when import clock
    snap = {"now": f"{now:%A} {now.day} {now:%B %Y}, " + clock(now)}
    if "window" in config.CONTEXT_SOURCES:
        w = focused_window()
        if w:
            snap["window"] = {"app": w.get("app", ""), "title": w.get("title", "")[:160]}
    if include_text and "selection" in config.CONTEXT_SOURCES:
        sel = selection()
        if sel:
            snap["selection"] = sel[:600]
    if include_text and "clipboard" in config.CONTEXT_SOURCES:
        clip = clipboard()
        if clip and clip[:600] != snap.get("selection"):
            snap["clipboard"] = clip[:600]
    if "system" in config.CONTEXT_SOURCES:
        b = battery()
        if b:
            snap["battery"] = f"{b['percent']}% ({b['status']})"
        np_ = now_playing()
        if np_:
            snap["playing"] = np_
    if include_weather and "weather" in config.CONTEXT_SOURCES:
        w = _weather["val"] if _weather["val"] else None  # never block on network here
        if w:
            snap["weather"] = f"{round(w['temp'])}°C {w['sky']} in {w['place']}"
        else:
            threading.Thread(target=weather, daemon=True).start()
    return snap


def render(snap: dict, history=None, upcoming=None, memory=None, kb_hits=None, todos=None) -> str:
    """Compact text block for the LLM prompt."""
    lines = [f"Now: {snap.get('now')}"]
    if snap.get("window"):
        lines.append(f"Focused window: {snap['window']['app']} — {snap['window']['title']}")
    if snap.get("selection"):
        lines.append(f"Selected text: \"{snap['selection'][:400]}\"")
    if snap.get("clipboard"):
        lines.append(f"Clipboard: \"{snap['clipboard'][:400]}\"")
    for k, label in (("battery", "Battery"), ("playing", "Playing"), ("weather", "Weather")):
        if snap.get(k):
            lines.append(f"{label}: {snap[k]}")
    if upcoming:
        lines.append("Upcoming: " + "; ".join(upcoming[:5]))
    if todos:
        lines.append("Open to-dos: " + "; ".join(todos[:5]))
    if memory:
        lines.append("Known facts: " + "; ".join(f"{k} = {v}" for k, v in list(memory.items())[:12]))
    if kb_hits:
        lines.append("Relevant Knowledge Base notes:")
        for h in kb_hits[:2]:
            lines.append(f"  [{h['title']}]: {h['snippet'][:280]}")
    if history:
        lines.append("Recent conversation:")
        for h in history[-8:]:
            lines.append(f"  user: {h['command']}")
            if h.get("response"):
                lines.append(f"  delilah: {h['response'][:180]}")
    return "\n".join(lines)


if __name__ == "__main__":
    weather()
    s = snapshot()
    print(json.dumps(s, indent=2))
    print(weather_sentence(0))
    print(weather_sentence(1))
