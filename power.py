"""Power management: battery state and health, power modes, and the on-battery watcher.

Read-only except for two reversible things: switching the system power mode (power-profiles-daemon)
and Delilah's own settings. Everything comes from /sys/class/power_supply and `powerprofilesctl`.

  status()            everything known about the battery right now
  set_profile(name)   "power-saver" | "balanced" | "performance"
  defer_heavy()       True while on battery: background jobs check this before heavy work
  PowerMonitor        switches to power saver when unplugged, back when plugged in, warns when low
"""
from __future__ import annotations

import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import store

SUPPLY = Path("/sys/class/power_supply")
PROFILES = ("power-saver", "balanced", "performance")
PROFILE_NAMES = {"power-saver": "Power saver", "balanced": "Balanced", "performance": "Performance"}

# settings (store.app_settings), all on by default
AUTO = "power_auto"            # switch power mode by itself when unplugged / plugged in
DEFER = "power_defer"          # hold Delilah's own heavy background work while on battery
WARN_MIN = "power_warn_min"    # speak up when this many minutes are left


def _on(key: str, default: bool = True) -> bool:
    return store.get_setting(key, "1" if default else "0") == "1"


def setting(key: str) -> bool:
    return _on(key)


def set_setting(key: str, on: bool):
    store.set_setting(key, "1" if on else "0")


def warn_minutes() -> int:
    try:
        return max(5, min(90, int(store.get_setting(WARN_MIN, "20"))))
    except ValueError:
        return 20


# ------------------------------------------------------------------ reading the battery
def _read(p: Path) -> str:
    try:
        return p.read_text().strip()
    except OSError:
        return ""


def _num(p: Path) -> float | None:
    try:
        return float(_read(p))
    except ValueError:
        return None


def _battery_dir() -> Path | None:
    for b in sorted(SUPPLY.glob("BAT*")):
        if _read(b / "present") in ("", "1"):
            return b
    return None


def _ac_online() -> bool | None:
    seen = None
    for d in SUPPLY.iterdir() if SUPPLY.exists() else ():
        if _read(d / "type") in ("Mains", "USB"):
            v = _read(d / "online")
            if v == "1":
                return True
            if v == "0":
                seen = False
    return seen


_smooth = {"w": 0.0, "t": 0.0}


def status() -> dict:
    """Battery, charger and power mode. {} on a machine with no battery.

    percent, state ("charging" | "discharging" | "full" | "idle"), plugged, watts, minutes (to empty
    when discharging, to full when charging; None when unknown), now_wh, full_wh, design_wh,
    health (full / design, %), cycles (None when the battery doesn't report them), limit_start,
    limit_end (charge limits, None when unsupported), profile, vendor, model, technology."""
    import sys as _sys
    b = None if _sys.platform in ("win32", "darwin") else _battery_dir()
    if b is None:
        try:
            import psutil
            sb = psutil.sensors_battery()
        except Exception:
            sb = None
        if sb is None:
            return {}
        pct = max(0, min(100, int(round(sb.percent))))
        plugged = bool(sb.power_plugged)
        state = ("full" if pct >= 99 else "charging") if plugged else "discharging"
        mins = (int(sb.secsleft) // 60) if (sb.secsleft and sb.secsleft > 0) else None
        return {
            "has_battery": True,
            "percent": pct,
            "state": state,
            "plugged": plugged,
            "watts": None,
            "minutes": mins,
            "now_wh": None,
            "full_wh": None,
            "design_wh": None,
            "health": None,
            "cycles": None,
            "limit_start": None,
            "limit_end": None,
            "profile": profile() or "balanced",
            "vendor": "",
            "model": "",
            "technology": "",
        }
    st = _read(b / "status").lower()
    state = {"not charging": "idle", "unknown": "idle"}.get(st, st or "idle")
    # some batteries report energy (µWh), some charge (µAh): turn charge into energy with the design voltage
    volts = (_num(b / "voltage_min_design") or _num(b / "voltage_now") or 0) / 1e6
    def wh(kind: str) -> float | None:
        e = _num(b / f"energy_{kind}")
        if e is not None:
            return e / 1e6
        c = _num(b / f"charge_{kind}")
        return c / 1e6 * volts if c is not None and volts else None
    now_wh, full_wh, design_wh = wh("now"), wh("full"), wh("full_design")
    watts = _num(b / "power_now")
    if watts is not None:
        watts = abs(watts) / 1e6
    else:
        cur, vnow = _num(b / "current_now"), _num(b / "voltage_now")
        watts = abs(cur) / 1e6 * vnow / 1e6 if cur is not None and vnow else None
    # the draw jumps about second to second: average it so "time left" doesn't
    if watts:
        t = time.time()
        _smooth["w"] = watts if t - _smooth["t"] > 120 or not _smooth["w"] else 0.7 * _smooth["w"] + 0.3 * watts
        _smooth["t"] = t
    avg = _smooth["w"] or watts
    minutes = None
    if avg and avg > 0.3 and now_wh is not None:
        if state == "discharging":
            minutes = now_wh / avg * 60
        elif state == "charging" and full_wh:
            end = _num(b / "charge_control_end_threshold")
            target = full_wh * (end / 100 if end else 1.0)
            minutes = max(0.0, target - now_wh) / avg * 60
    pct = _num(b / "capacity")
    cycles = _num(b / "cycle_count")
    ac = _ac_online()
    return {
        "percent": int(pct) if pct is not None else None,
        "state": state,
        "plugged": ac if ac is not None else state != "discharging",
        "watts": round(watts, 1) if watts else None,
        "minutes": round(minutes) if minutes is not None else None,
        "now_wh": round(now_wh, 1) if now_wh is not None else None,
        "full_wh": round(full_wh, 1) if full_wh is not None else None,
        "design_wh": round(design_wh, 1) if design_wh is not None else None,
        "health": round(100 * full_wh / design_wh) if full_wh and design_wh else None,
        "cycles": int(cycles) if cycles else None,           # 0 means "not reported"
        "limit_start": (lambda v: int(v) if v is not None else None)(_num(b / "charge_control_start_threshold")),
        "limit_end": (lambda v: int(v) if v is not None else None)(_num(b / "charge_control_end_threshold")),
        "profile": profile(),
        "vendor": _read(b / "manufacturer"), "model": _read(b / "model_name"),
        "technology": _read(b / "technology"),
    }


def on_battery() -> bool:
    b = _battery_dir()
    if b is None:
        return False
    ac = _ac_online()
    return (not ac) if ac is not None else _read(b / "status").lower() == "discharging"


_defer_cache = {"t": 0.0, "v": False}


def defer_heavy() -> bool:
    """True when Delilah should hold her own heavy background work: on battery, and the setting is on.
    Cheap enough to call from any loop (answer cached for 15 s)."""
    now = time.time()
    if now - _defer_cache["t"] > 15:
        _defer_cache.update(t=now, v=_on(DEFER) and on_battery())
    return _defer_cache["v"]


# ------------------------------------------------------------------ power modes
# macOS: Low Power Mode / High Power Mode through `pmset` (changing them needs an admin password).
# Windows: the built-in power plans through `powercfg`. Linux: power-profiles-daemon (`powerprofilesctl`).
_WIN_SCHEMES = {
    "power-saver": "a1841308-3541-4fab-bc81-f71556f20b4a",
    "balanced": "381b4222-f694-41f0-9685-ff5bb260df2e",
    "performance": "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c",
}


def _mac_pmset() -> dict:
    """{'lowpowermode': '0'|'1', 'powermode': '0'|'1'|'2'} for the active power source (keys the Mac lacks are absent)."""
    try:
        out = subprocess.run(["pmset", "-g"], capture_output=True, text=True, timeout=3).stdout or ""
    except Exception:
        return {}
    return dict(re.findall(r"^\s*(lowpowermode|powermode)\s+(\d+)", out, re.M))


def _win_powercfg(*args: str) -> str:
    try:
        return subprocess.run(["powercfg", *args], capture_output=True, text=True, timeout=5,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout or ""
    except Exception:
        return ""


def profile() -> str:
    import sys as _sys
    if _sys.platform == "darwin":
        v = _mac_pmset()
        if not v:
            return ""
        if v.get("lowpowermode") == "1" or v.get("powermode") == "1":
            return "power-saver"
        return "performance" if v.get("powermode") == "2" else "balanced"
    if _sys.platform == "win32":
        out = _win_powercfg("/getactivescheme").lower()
        return next((k for k, g in _WIN_SCHEMES.items() if g in out), "balanced" if out else "")
    if not shutil.which("powerprofilesctl"):
        return ""
    try:
        return subprocess.run(["powerprofilesctl", "get"], capture_output=True, text=True, timeout=3).stdout.strip()
    except Exception:
        return ""


def profiles() -> list[str]:
    """Power modes this machine offers, saver first."""
    import sys as _sys
    if _sys.platform == "darwin":
        v = _mac_pmset()
        have = (["power-saver", "balanced"] if "lowpowermode" in v else []) + \
               (["performance"] if "powermode" in v else [])
        return [p for p in PROFILES if p in have]
    if _sys.platform == "win32":
        out = _win_powercfg("/list").lower()
        return [p for p in PROFILES if _WIN_SCHEMES[p] in out]
    if not shutil.which("powerprofilesctl"):
        return []
    try:
        out = subprocess.run(["powerprofilesctl", "list"], capture_output=True, text=True, timeout=3).stdout
    except Exception:
        return []
    have = set(re.findall(r"^\*?\s*([a-z-]+):\s*$", out, re.M))
    return [p for p in PROFILES if p in have]


def _set_profile_mac(name: str) -> str:
    has_pm = "powermode" in _mac_pmset()
    cmd = {
        "power-saver": "pmset -a lowpowermode 1",
        "balanced": "pmset -a lowpowermode 0" + ("; pmset -a powermode 0" if has_pm else ""),
        "performance": "pmset -a lowpowermode 0; pmset -a powermode 2",
    }[name]
    script = (f'do shell script "{cmd}" with administrator privileges '
              f'with prompt "Delilah wants to switch your Mac to {PROFILE_NAMES[name].lower()} mode."')
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=120)
    except Exception as e:
        return str(e)
    if r.returncode != 0:
        err = r.stderr or ""
        return "Power mode not changed." if "cancel" in err.lower() else (err.strip() or "macOS refused the change.")
    if profile() != name:
        return f"This Mac doesn't offer {PROFILE_NAMES[name].lower()} mode."
    return ""


def set_profile(name: str) -> str:
    """Switch the system power mode. Returns "" on success, else why not."""
    import sys as _sys
    if name not in PROFILES:
        return "I don't know that power mode."
    if name not in profiles():
        return f"This computer doesn't offer {PROFILE_NAMES[name].lower()} mode."
    if _sys.platform == "darwin":
        return _set_profile_mac(name)
    if _sys.platform == "win32":
        try:
            r = subprocess.run(["powercfg", "/setactive", _WIN_SCHEMES[name]], capture_output=True, text=True,
                               timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception as e:
            return str(e)
        return "" if r.returncode == 0 else (r.stderr.strip() or r.stdout.strip() or "Windows refused the change.")
    try:
        r = subprocess.run(["powerprofilesctl", "set", name], capture_output=True, text=True, timeout=5)
    except Exception as e:
        return str(e)
    return "" if r.returncode == 0 else (r.stderr.strip() or "The system refused the change.")


# ------------------------------------------------------------------ words
def span(minutes: float | None) -> str:
    if minutes is None:
        return ""
    m = int(round(minutes))
    if m < 60:
        return f"{m} minute{'s' if m != 1 else ''}"
    h, r = divmod(m, 60)
    r = round(r / 5) * 5
    if r == 60:
        h, r = h + 1, 0
    return f"{h} hour{'s' if h != 1 else ''}" + (f" {r} minutes" if r else "")


def health_word(h: int | None) -> str:
    if h is None:
        return "Unknown"
    return "Good" if h >= 80 else "Fair" if h >= 60 else "Worn" if h >= 40 else "Badly worn"


def describe(kind: str = "status") -> str:
    """What Delilah says. kind: status | health | mode."""
    s = status()
    if not s:
        return "This computer has no battery."
    if kind == "mode":
        return f"You're in {PROFILE_NAMES.get(s['profile'], s['profile'] or 'an unknown').lower()} mode."
    if kind == "health":
        if s["health"] is None:
            return "The battery doesn't report its health."
        bits = [f"Battery health is {s['health']} percent: it holds {s['full_wh']:g} watt hours of the "
                f"{s['design_wh']:g} it was built for."]
        if s["health"] < 40:
            bits.append("That's badly worn, so expect short battery life. It is worth replacing.")
        elif s["health"] < 60:
            bits.append("That's worn, so it won't last as long as it used to.")
        if s["limit_end"] and s["limit_end"] < 100:
            bits.append(f"Charging stops at {s['limit_end']} percent to protect it.")
        return " ".join(bits)
    pct = s["percent"]
    if s["state"] == "discharging":
        left = f", about {span(s['minutes'])} left" if s["minutes"] is not None else ""
        return f"Battery is at {pct} percent{left}, in {PROFILE_NAMES.get(s['profile'], 'balanced').lower()} mode."
    if s["state"] == "charging":
        to = f", about {span(s['minutes'])} until it's charged" if s["minutes"] else ""
        return f"Battery is at {pct} percent and charging{to}."
    return f"Battery is at {pct} percent and plugged in."


def drainers(n: int = 3) -> str:
    """What is using the most processor time right now: the best available stand-in for power draw."""
    import sysmon
    snap = sysmon.snapshot(0.5)
    top = [a for a in snap["top_cpu"] if a["cpu_pct"] >= 2.0][:n]
    s = status()
    draw = f"The laptop is drawing {s['watts']:g} watts. " if s.get("watts") and s.get("state") == "discharging" else ""
    if not top:
        return draw + "Nothing is working hard right now; the screen is likely the biggest draw."
    names = ", ".join(f"{a['name']} at {int(round(a['cpu_pct']))} percent" for a in top)
    return draw + f"Working the processor hardest: {names}."


# ------------------------------------------------------------------ the watcher
class PowerMonitor:
    """Polls the battery. On unplug: power saver (if the setting is on) and a note of the time left.
    On plug-in: back to the mode you were in. Warns once when time left drops below the warning level,
    and again at half of it."""

    def __init__(self, on_event, interval: float = 20.0):
        self.on_event = on_event          # on_event(kind, text): kind = unplugged | plugged | low | critical
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._plugged: bool | None = None
        self._warned = 0                  # 0 none, 1 low, 2 critical (reset on plug-in)
        self._since = 0.0                 # when the charger state last changed

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="power")
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while True:
            try:
                self.poll()
            except Exception as e:
                print(f"[power] {e}", flush=True)
            if self._stop.wait(self.interval):
                return

    def poll(self):
        s = status()
        if not s:
            return
        plugged = bool(s["plugged"])
        now = time.time()
        if self._plugged is None:                       # first look: adopt the state quietly
            self._plugged, self._since = plugged, now
            if not plugged and _on(AUTO) and s["profile"] == "balanced" and not set_profile("power-saver"):
                store.set_setting("power_prev", "balanced")
                print("[power] on battery at start: power saver", flush=True)
            return
        if plugged != self._plugged:
            self._plugged, self._since, self._warned = plugged, now, 0
            _defer_cache["t"] = 0
            if not plugged:
                switched = False
                if _on(AUTO) and s["profile"] != "power-saver" and "power-saver" in profiles():
                    store.set_setting("power_prev", s["profile"] or "balanced")
                    switched = not set_profile("power-saver")
                msg = "On battery" + (", switched to power saver." if switched else ".")
                print(f"[power] unplugged ({s['percent']}%){' -> power saver' if switched else ''}", flush=True)
                self.on_event("unplugged", msg)
            else:
                prev = store.get_setting("power_prev", "")
                if _on(AUTO) and prev and s["profile"] == "power-saver":
                    set_profile(prev)
                store.set_setting("power_prev", "")
                print(f"[power] plugged in ({s['percent']}%)", flush=True)
                self.on_event("plugged", "Plugged in.")
            return
        if plugged or s["minutes"] is None or now - self._since < 90:     # let the estimate settle first
            return
        warn = warn_minutes()
        level = 2 if s["minutes"] <= warn / 2 else 1 if s["minutes"] <= warn else 0
        if level > self._warned:
            self._warned = level
            text = (f"Battery is nearly out: about {span(s['minutes'])} left. Plug in now or save your work."
                    if level == 2 else f"About {span(s['minutes'])} of battery left. Time to plug in.")
            print(f"[power] warning {level}: {s['minutes']} min, {s['percent']}%", flush=True)
            self.on_event("critical" if level == 2 else "low", text)


if __name__ == "__main__":
    import json
    print(json.dumps(status(), indent=1))
    for k in ("status", "health", "mode"):
        print(describe(k))
    print(drainers())
