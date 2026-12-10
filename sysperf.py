"""System performance history and advice.

Read-only about the system: it records what sysmon already measures (one sample a minute, kept a
week), remembers spikes, reads the crash records the system keeps, and turns all of it into plain
suggestions. Nothing here closes an app, frees memory or deletes a file.

  record(snap)            one sample from the background monitor (assistant process)
  record_incident(...)    a CPU / memory spike the monitor alerted on
  samples(since)          history for the charts
  incidents(days)         spikes, newest first
  crashes(days)           programs that crashed or were killed (crash reports + system log)
  advice(...)             what Delilah suggests, most serious first
  health_summary()        the spoken version
"""
from __future__ import annotations

import re
import subprocess
import threading
import time
from pathlib import Path

import store

KEEP_DAYS = 8
_lock = threading.Lock()
_ready = False
_SCHEMA = """
CREATE TABLE IF NOT EXISTS sys_samples(
    ts REAL PRIMARY KEY, cpu REAL, mem REAL, swap REAL,
    top_cpu TEXT, top_cpu_pct REAL, top_mem TEXT, top_mem_mb REAL,
    batt REAL, watts REAL, plugged INTEGER);
CREATE TABLE IF NOT EXISTS sys_incidents(
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, kind TEXT, app TEXT, value REAL, detail TEXT);
CREATE INDEX IF NOT EXISTS sys_incidents_ts ON sys_incidents(ts);
"""
BROWSERS = ("brave", "chrome", "chromium", "firefox", "edge", "opera", "vivaldi")


def _ensure():
    global _ready
    if _ready:
        return
    with _lock, store.db() as con:
        con.executescript(_SCHEMA)
    _ready = True


def nice(name: str) -> str:
    """'antigravity-ide' -> 'Antigravity Ide'."""
    n = re.sub(r"[-_.]+", " ", name or "").strip()
    return n.title() if n.islower() else n


# ------------------------------------------------------------------ live extras
def swap() -> tuple[float, float]:
    """(total GB, used GB)."""
    import sys as _sys
    if _sys.platform in ("win32", "darwin"):
        try:
            import psutil
            sm = psutil.swap_memory()
            return sm.total / (1 << 30), sm.used / (1 << 30)
        except Exception:
            return 0.0, 0.0
    total = free = 0
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("SwapTotal:"):
                total = int(line.split()[1])
            elif line.startswith("SwapFree:"):
                free = int(line.split()[1])
    except OSError:
        pass
    return total / 1048576, max(0, total - free) / 1048576


def uptime_days() -> float:
    import sys as _sys
    if _sys.platform in ("win32", "darwin"):
        try:
            import psutil
            return max(0.0, (time.time() - psutil.boot_time()) / 86400.0)
        except Exception:
            return 0.0
    try:
        return float(Path("/proc/uptime").read_text().split()[0]) / 86400
    except Exception:
        return 0.0


# ------------------------------------------------------------------ recording (assistant process)
_last_prune = [0.0]


def record(snap: dict):
    _ensure()
    tc = (snap.get("top_cpu") or [{}])[0]
    tm = (snap.get("top_mem") or [{}])[0]
    st, su = swap()
    batt = watts = plugged = None
    try:
        import power
        b = power.status()
        if b:
            batt, watts, plugged = b["percent"], b["watts"], int(bool(b["plugged"]))
    except Exception:
        pass
    now = time.time()
    with _lock, store.db() as con:
        con.execute("INSERT OR REPLACE INTO sys_samples VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (now, snap.get("cpu_pct"), snap.get("mem_pct"), round(100 * su / st, 1) if st else 0,
                     tc.get("name", ""), tc.get("cpu_pct", 0), tm.get("name", ""), tm.get("mem_mb", 0),
                     batt, watts, plugged))
        if now - _last_prune[0] > 3600:
            _last_prune[0] = now
            cut = now - KEEP_DAYS * 86400
            con.execute("DELETE FROM sys_samples WHERE ts<?", (cut,))
            con.execute("DELETE FROM sys_incidents WHERE ts<?", (now - 30 * 86400,))


def record_incident(kind: str, app: str, value: float, detail: str):
    """kind: cpu | mem | pressure."""
    _ensure()
    with _lock, store.db() as con:
        con.execute("INSERT INTO sys_incidents(ts, kind, app, value, detail) VALUES(?,?,?,?,?)",
                    (time.time(), kind, app, value, detail))


# ------------------------------------------------------------------ reading
def samples(since: float) -> list[dict]:
    _ensure()
    with store.db() as con:
        return [dict(r) for r in con.execute("SELECT * FROM sys_samples WHERE ts>=? ORDER BY ts", (since,))]


def incidents(days: float = 7) -> list[dict]:
    _ensure()
    with store.db() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM sys_incidents WHERE ts>=? ORDER BY ts DESC", (time.time() - days * 86400,))]


_crash_cache = {"t": 0.0, "days": 0.0, "rows": []}


def _journal(args: list[str], pattern: str, days: float) -> list[tuple[float, str]]:
    try:
        out = subprocess.run(["journalctl", *args, "--since", f"-{int(days * 24)} hours", "--no-pager", "-o", "short-unix",
                              "-g", pattern], capture_output=True, text=True, timeout=12).stdout
    except Exception:
        return []
    rows = []
    for line in out.splitlines():
        m = re.match(r"^(\d+(?:\.\d+)?) \S+ [^:]+: (.*)$", line)
        if m:
            rows.append((float(m.group(1)), m.group(2)))
    return rows


def _unit_name(u: str) -> str:
    u = re.sub(r"\\x([0-9a-f]{2})", lambda m: chr(int(m.group(1), 16)), u)
    u = re.sub(r"\.(service|scope)$", "", u)
    u = re.sub(r"^app-(?:gnome-|flatpak-|snap\.)?", "", u)
    u = re.sub(r"-\d+$|@.*$", "", u)
    return nice(u.split(".")[-1] if u.count(".") >= 2 else u)


def crashes(days: float = 7, max_age: float = 300) -> list[dict]:
    """Programs that crashed, were killed for memory, or stopped on a signal. Newest first.
    Each: ts, app, kind ("crash" | "memory" | "stopped"), detail."""
    now = time.time()
    if now - _crash_cache["t"] < max_age and _crash_cache["days"] == days:
        return _crash_cache["rows"]
    rows: list[dict] = []
    cut = now - days * 86400
    try:                                                   # crash reports the system saved
        for f in Path("/var/crash").glob("*.crash"):
            ts = f.stat().st_mtime
            if ts >= cut:
                exe = f.name.split(".")[0].split("_")[-1]
                rows.append({"ts": ts, "app": nice(exe), "kind": "crash", "detail": "The system saved a crash report."})
    except OSError:
        pass
    for ts, msg in _journal(["--user", "-t", "systemd"], r"Failed with result '(signal|core-dump|oom-kill)'", days):
        m = re.match(r"(\S+): Failed with result '([\w-]+)'", msg)
        if not m:
            continue
        kind = {"oom-kill": "memory", "core-dump": "crash"}.get(m.group(2), "stopped")
        rows.append({"ts": ts, "app": _unit_name(m.group(1)), "kind": kind,
                     "detail": {"memory": "Stopped by the system because memory ran out.",
                                "crash": "Crashed."}.get(kind, "Stopped unexpectedly.")})
    for ts, msg in _journal(["-k"], r"Out of memory: Killed process|segfault at", days):
        m = re.search(r"Killed process \d+ \(([^)]+)\)", msg)
        if m:
            rows.append({"ts": ts, "app": nice(m.group(1)), "kind": "memory",
                         "detail": "Stopped by the system because memory ran out."})
            continue
        m = re.match(r"(\S+?)\[\d+\]: segfault", msg)
        if m:
            rows.append({"ts": ts, "app": nice(m.group(1)), "kind": "crash", "detail": "Crashed (memory fault)."})
    rows.sort(key=lambda r: -r["ts"])
    _crash_cache.update(t=now, days=days, rows=rows)
    return rows


def offenders(rows: list[dict]) -> list[tuple[str, int]]:
    """Apps by how often they appear, most first."""
    n: dict[str, int] = {}
    for r in rows:
        if r.get("app"):
            n[r["app"]] = n.get(r["app"], 0) + 1
    return sorted(n.items(), key=lambda kv: -kv[1])


# ------------------------------------------------------------------ apps left open and unused
IDLE_APP_HOURS = 3.0          # suggest closing an app nobody has had in front for this long
_SESSION = {"systemd", "gnome-shell", "dbus-daemon", "dbus-broker", "gnome-session-b", "gnome-session-binary",
            "xdg-desktop-portal", "xdg-desktop-por", "gdm-wayland-ses", "gdm-x-session", "kworker", "kthreadd",
            "snapd", "init", "Xwayland", "mutter-x11-fram", "sh", "bash", "zsh", "fish"}
_NOT_APPS = re.compile(r"^(python\d*(\.\d+)?|delilah.*|gnome-shell|gjs|ibus.*|evolution.*|gsd-.*|tracker.*|pipewire.*|"
                       r"wireplumber|pulseaudio|gvfs.*|at-spi.*|xdg-.*|snap|snapd.*|update-notifier|touchegg|"
                       r"gnome-terminal.*|kgx|ptyxis.*|konsole|tilix|terminator|alacritty|kitty|wezterm.*|xterm|"
                       r"ollama|llama.*|ssh.*|systemd.*|dbus.*|bash|sh|zsh|node|npm|java)$", re.I)
_idle_cache = {"t": 0.0, "rows": []}
_FRIENDLY = {"gnomecontrolcenter": "Settings", "orggnomenautilus": "Files", "nautilus": "Files", "eog": "Image Viewer",
             "evince": "Document Viewer", "orggnometexteditor": "Text Editor", "gnometexteditor": "Text Editor",
             "firefoxfirefox": "Firefox", "orggnomesoftware": "Software", "gnomesoftware": "Software"}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _proc_table() -> dict[int, dict]:
    """Every readable process: ppid, comm, its app name guess, memory and swap (kB), start time."""
    import os
    import sys as _sys
    if _sys.platform in ("win32", "darwin"):
        out_p: dict[int, dict] = {}
        try:
            import psutil
            for p in psutil.process_iter(["pid", "ppid", "name", "memory_info", "create_time"]):
                try:
                    inf = p.info
                    nm = str(inf.get("name") or "")
                    rss_kb = int((inf["memory_info"].rss if inf.get("memory_info") else 0) // 1024)
                    out_p[int(inf["pid"])] = {
                        "ppid": int(inf.get("ppid") or 0),
                        "comm": nm,
                        "name": re.sub(r"\.(?:exe|app)$", "", nm, flags=re.I),
                        "kb": rss_kb,
                        "swap": 0,
                        "start": float(inf.get("create_time") or 0.0),
                    }
                except Exception:
                    pass
        except Exception:
            pass
        return out_p
    btime = 0.0
    try:
        for ln in Path("/proc/stat").read_text().splitlines():
            if ln.startswith("btime "):
                btime = float(ln.split()[1])
    except OSError:
        pass
    tck = os.sysconf("SC_CLK_TCK")
    me = os.getuid()
    out: dict[int, dict] = {}
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            if d.stat().st_uid != me:
                continue
            st = (d / "stat").read_text()
            l, r = st.index("("), st.rindex(")")
            comm = st[l + 1:r]
            f = st[r + 2:].split()
            ppid, start = int(f[1]), btime + int(f[19]) / tck
            rss = swp = 0
            for ln in (d / "status").read_text().splitlines():
                if ln.startswith("VmRSS:"):
                    rss = int(ln.split()[1])
                elif ln.startswith("VmSwap:"):
                    swp = int(ln.split()[1])
            argv = (d / "cmdline").read_bytes().split(b"\0")
        except (OSError, ValueError, IndexError):
            continue
        a0 = argv[0].decode(errors="replace") if argv and argv[0] else comm
        if re.search(r"/(ba|z|da)?sh$|/python\d*(\.\d+)?$", a0) and len(argv) > 1 and argv[1] and not argv[1].startswith(b"-"):
            a0 = argv[1].decode(errors="replace")              # a launcher script: name it after the script
        m = re.match(r"/snap/([^/]+)/", a0)
        name = m.group(1) if m else a0.rsplit("/", 1)[-1]
        name = re.sub(r"-(stable|beta|nightly|bin|launcher)$", "", name)
        out[int(d.name)] = {"ppid": ppid, "comm": comm, "name": name, "kb": rss + swp, "swap": swp, "start": start}
    return out


def _app_groups(procs: dict[int, dict]) -> dict[int, list[int]]:
    """Each app's top process (the one a session process started) -> all the processes under it."""
    root_of: dict[int, int] = {}

    def root(pid: int) -> int:
        seen = []
        while pid in procs and pid not in root_of:
            seen.append(pid)
            par = procs[pid]["ppid"]
            if par <= 1 or par not in procs or procs[par]["comm"] in _SESSION or procs[par]["name"] in _SESSION:
                break
            pid = par
        top = root_of.get(pid, pid)
        for p in seen:
            root_of[p] = top
        return top

    groups: dict[int, list[int]] = {}
    for pid in procs:
        groups.setdefault(root(pid), []).append(pid)
    return groups


def _busy_pids() -> set[int]:
    """Processes playing sound or using a microphone right now: never 'unused'."""
    pids: set[int] = set()
    for what in ("sink-inputs", "source-outputs"):
        try:
            out = subprocess.run(["pactl", "list", what], capture_output=True, text=True, timeout=3).stdout
        except Exception:
            continue
        for block in out.split("#")[1:]:
            if "Corked: yes" in block:
                continue
            m = re.search(r'application\.process\.id = "(\d+)"', block)
            if m:
                pids.add(int(m.group(1)))
    return pids


def idle_apps(min_hours: float | None = None, min_mb: float = 200, max_age: float = 60) -> list[dict]:
    """Apps still open that you haven't had in front for a while, biggest first. Each: name, idle_h,
    mb (memory + swap), swap_mb, since ("used" | "opened"). Delilah only suggests; she never closes apps.
    'Last used' comes from the work tracker (the app in front, sampled through the day); an app opened
    after that and never brought forward counts from when it was opened."""
    import os
    hours = IDLE_APP_HOURS if min_hours is None else min_hours
    now = time.time()
    if now - _idle_cache["t"] < max_age and _idle_cache.get("h") == (hours, min_mb):
        return _idle_cache["rows"]
    last: dict[str, tuple[str, float]] = {}
    try:
        with store.db() as con:
            for app, t in con.execute("SELECT app, MAX(updated_at) FROM work_log GROUP BY app"):
                if app and t:
                    last[_norm(app)] = (app, float(t))
    except Exception:
        pass
    procs = _proc_table()
    groups = _app_groups(procs)
    busy = _busy_pids()
    mine = {os.getpid(), os.getppid()}
    by_name: dict[str, list[int]] = {}
    for top, pids in groups.items():                  # one app can have several top processes (relaunches, portals)
        by_name.setdefault(procs[top]["name"], []).extend(pids)
    rows = []
    for name, pids in by_name.items():
        if _NOT_APPS.match(name) or mine & set(pids) or busy & set(pids):
            continue
        key = _norm(name)
        head = _norm(re.split(r"[-_. ]", name)[0])
        seen = [v for k, v in last.items() if key and (k == key or k.startswith(key) or key.startswith(k) or
                                                      (len(head) >= 4 and k.startswith(head)))]
        if not seen:
            continue                                   # never in front: a background helper, not an app you use
        used = max(t for _a, t in seen)
        opened = min(procs[p]["start"] for p in pids)
        since, ref = ("opened", opened) if opened > used else ("used", used)
        idle_h = (now - ref) / 3600
        kb = sum(procs[p]["kb"] for p in pids)
        if idle_h < hours or kb / 1024 < min_mb:
            continue
        label = max(seen, key=lambda v: v[1])[0]
        label = _FRIENDLY.get(_norm(label), label)
        rows.append({"name": label if len(label) <= 28 else nice(name), "idle_h": idle_h, "mb": kb / 1024,
                     "swap_mb": sum(procs[p]["swap"] for p in pids) / 1024, "since": since})
    rows.sort(key=lambda r: -r["mb"])
    _idle_cache.update(t=now, rows=rows, h=(hours, min_mb))
    return rows


def _hrs(h: float) -> str:
    return f"{h:.0f} hours" if h < 48 else f"{h / 24:.0f} days"


# ------------------------------------------------------------------ advice
def _gb(mb: float) -> str:
    return f"{mb / 1024:.1f} GB" if mb >= 1024 else f"{int(mb)} MB"


def advice(snap: dict | None = None, batt: dict | None = None, disk: dict | None = None,
           scan: dict | None = None, incs: list | None = None, crash: list | None = None) -> list[dict]:
    """What to do about the state of this computer. Each: level ("bad" | "warn" | "info"), area
    ("memory" | "cpu" | "battery" | "storage" | "crashes" | "system"), title, detail. Most serious first.
    Anything not passed in is measured here."""
    import disk_usage
    import power
    import sysmon
    snap = snap or sysmon.snapshot(0.3)
    batt = power.status() if batt is None else batt
    disk = disk or disk_usage.usage("/")
    scan = scan if scan is not None else disk_usage.last_scan()
    incs = incidents(7) if incs is None else incs
    crash = crashes(7) if crash is None else crash
    out: list[dict] = []

    def add(level, area, title, detail):
        out.append({"level": level, "area": area, "title": title, "detail": detail})

    # memory
    mem = float(snap.get("mem_pct") or 0)
    total_mb = float(snap.get("mem_total_gb") or 0) * 1024
    top = (snap.get("top_mem") or [{}])[0]
    tname, tmb = nice(top.get("name", "")), float(top.get("mem_mb") or 0)
    is_browser = any(b in top.get("name", "").lower() for b in BROWSERS)
    fix = "Closing tabs you aren't using frees most of it." if is_browser else "Restarting it usually gives the memory back."
    if mem >= 85:
        add("bad", "memory", f"Memory is nearly full ({mem:.0f}%)",
            f"When memory runs out the system starts closing apps by itself. {tname} is the biggest user at {_gb(tmb)}. {fix}")
    elif total_mb and tmb / total_mb >= 0.25:
        add("warn", "memory", f"{tname} is using {_gb(tmb)} of memory",
            f"That is {100 * tmb / total_mb:.0f}% of what this computer has. {fix}")
    st, su = swap()
    if st and su >= 2 and su / st >= 0.25:
        add("warn", "memory", f"{su:.1f} GB has been pushed out to swap",
            "When memory fills up, the system parks parts of apps on the disk, which makes switching between them slow. "
            "Closing apps you aren't using, or restarting the computer, brings it back.")
    try:
        idle = idle_apps()
    except Exception:
        idle = []
    if idle:
        tot = sum(r["mb"] for r in idle)
        pressed = mem >= 75 or (st and su / st >= 0.25)
        fix = " and pulls work back out of swap." if pressed else "."
        if len(idle) == 1:
            r = idle[0]
            title = f"{r['name']} hasn't been used in {_hrs(r['idle_h'])}"
            detail = (f"It is still open and holding {_gb(r['mb'])}" +
                      (f", {_gb(r['swap_mb'])} of it in swap" if r["swap_mb"] >= 100 else "") +
                      f". Closing it gives that memory back{fix}")
        else:
            title = f"{len(idle)} apps you haven't used in {IDLE_APP_HOURS:.0f}+ hours are holding {_gb(tot)}"
            detail = "; ".join(f"{r['name']}: {'opened' if r['since'] == 'opened' else 'last used'} "
                               f"{_hrs(r['idle_h'])} ago, {_gb(r['mb'])}" for r in idle[:5]) + \
                (f"; and {len(idle) - 5} more" if len(idle) > 5 else "") + \
                f". Closing the ones you no longer need gives the memory back{fix}"
        add("warn" if pressed or tot >= 1024 else "info", "memory", title, detail)
    # processor
    cpu = float(snap.get("cpu_pct") or 0)
    tc = (snap.get("top_cpu") or [{}])[0]
    if cpu >= 85 and tc.get("name"):
        add("warn", "cpu", f"The processor is working flat out ({cpu:.0f}%)",
            f"{nice(tc['name'])} is using the most. If you didn't ask it to do something heavy, restarting it usually settles it.")
    spikes = offenders([i for i in incs if i["kind"] in ("cpu", "mem")])
    if spikes and spikes[0][1] >= 3:
        app, n = spikes[0]
        add("warn", "cpu", f"{app} spiked {n} times this week",
            "It keeps jumping in processor or memory use. Check it for a runaway tab, extension or task, or update it.")
    # storage
    pct, free = disk.get("pct", 0), disk.get("free", 0)
    if pct >= 80:
        cats = []
        try:
            cats = sorted(disk_usage.categories(scan) if scan else [], key=lambda c: -c["size"])[:3]
        except Exception:
            pass
        clear = ("The biggest things you could clear: " + ", ".join(f"{c['name']} ({disk_usage.fmt(c['size'])})" for c in cats) + "."
                 if cats else "Scan the disk to see what could be cleared.")
        add("bad" if pct >= 92 else "warn", "storage", f"The disk is {pct}% full, {disk_usage.fmt(free)} free",
            "Delilah never deletes anything; she shows you where it is. " + clear)
    # battery
    if batt:
        h = batt.get("health")
        if h is not None and h < 60:
            add("bad" if h < 40 else "warn", "battery", f"The battery holds {h}% of what it was built for",
                f"{batt['full_wh']:g} Wh of {batt['design_wh']:g} Wh. " +
                ("A replacement battery is the only real fix; until then, power saver and a dimmer screen stretch it."
                 if h < 40 else "It will keep shortening. Keeping the charge limit on slows the wear."))
        if batt.get("state") == "discharging" and (batt.get("watts") or 0) >= 18:
            add("warn", "battery", f"Drawing {batt['watts']:g} W on battery",
                f"That is high. {nice(tc.get('name', '')) or 'Something'} is the busiest app; power saver mode and a dimmer screen bring it down.")
    # crashes
    if crash:
        top_c = offenders(crash)
        app, n = top_c[0]
        mem_kills = sum(1 for c in crash if c["kind"] == "memory")
        if mem_kills:
            add("bad", "crashes", f"{mem_kills} app{'s were' if mem_kills != 1 else ' was'} closed because memory ran out",
                "The system does this to stay responsive. Keeping fewer heavy apps open at once prevents it.")
        if n >= 2:
            add("warn", "crashes", f"{app} stopped unexpectedly {n} times this week",
                "If it keeps happening, update or reinstall it.")
        elif not mem_kills:
            add("info", "crashes", f"{len(crash)} unexpected stop{'s' if len(crash) != 1 else ''} this week",
                f"Most recent: {crash[0]['app']}. One-offs are normal; repeated ones are worth looking at.")
    up = uptime_days()
    if up >= 10:
        add("info", "system", f"This computer has been on for {up:.0f} days",
            "A restart clears swap and memory that apps never gave back.")
    order = {"bad": 0, "warn": 1, "info": 2}
    out.sort(key=lambda a: order[a["level"]])
    return out


# ------------------------------------------------------------------ score and analytics
def score_word(v: float) -> str:
    return "Good" if v >= 85 else "Fair" if v >= 65 else "Needs attention" if v >= 45 else "Poor"


def _ramp(x: float, good: float, bad: float, low: float) -> float:
    """100 up to `good`, falling in a straight line to `low` at `bad`."""
    if x <= good:
        return 100.0
    if x >= bad:
        return low
    return 100.0 - (100.0 - low) * (x - good) / (bad - good)


def scores(snap: dict, batt: dict | None, disk: dict, incs: list, crash: list, avg_cpu: float | None = None) -> dict:
    """A 0–100 score for each area and overall, with a line saying why. Fixed rules, no model:
    processor from how busy it has been and how often something spiked; memory from how full it is
    and how much sits in swap; battery is its health; storage from how full the disk is; stability
    from crashes and spikes this week."""
    areas = []
    cpu = float(avg_cpu if avg_cpu is not None else snap.get("cpu_pct") or 0)
    n_cpu = sum(1 for i in incs if i["kind"] == "cpu")
    areas.append({"key": "cpu", "name": "Processor", "tab": "usage",
                  "score": max(0.0, _ramp(cpu, 50, 100, 40) - min(30, 10 * n_cpu)),
                  "why": f"{cpu:.0f}% busy on average" + (f", {n_cpu} spike{'s' if n_cpu != 1 else ''}" if n_cpu else "")})
    mem = float(snap.get("mem_pct") or 0)
    st, su = swap()
    pen = min(25.0, 50.0 * su / st) if st and su >= 1 else 0.0
    areas.append({"key": "mem", "name": "Memory", "tab": "usage", "score": max(0.0, _ramp(mem, 60, 95, 30) - pen),
                  "why": f"{mem:.0f}% used" + (f", {su:.1f} GB in swap" if su >= 1 else "")})
    if batt and batt.get("health") is not None:
        areas.append({"key": "batt", "name": "Battery", "tab": "battery", "score": float(batt["health"]),
                      "why": f"holds {batt['health']}% of its original capacity"})
    pct = float(disk.get("pct") or 0)
    import disk_usage
    areas.append({"key": "disk", "name": "Storage", "tab": "storage", "score": _ramp(pct, 70, 98, 20),
                  "why": f"{pct:.0f}% full, {disk_usage.fmt(disk.get('free', 0))} free"})
    kills = sum(1 for c in crash if c["kind"] == "memory")
    other = len(crash) - kills
    n_sp = sum(1 for i in incs if i["kind"] in ("mem", "pressure"))
    events = len(crash) + len(incs)
    areas.append({"key": "stab", "name": "Stability", "tab": "health",
                  "score": max(0.0, 100.0 - 25 * kills - 15 * other - 5 * n_sp),
                  "why": "nothing crashed or spiked this week" if not events else
                  f"{len(crash)} stop{'s' if len(crash) != 1 else ''}, {len(incs)} spike{'s' if len(incs) != 1 else ''} this week"})
    overall = sum(a["score"] for a in areas) / len(areas)
    worst = min(areas, key=lambda a: a["score"])
    return {"overall": round(overall), "word": score_word(overall), "areas": areas, "worst": worst}


def analytics(since: float) -> dict:
    """Figures for a period, from the one-a-minute samples. Empty dict when there are none yet."""
    rows = samples(since)
    if not rows:
        return {}
    n = len(rows)
    cpu = [r["cpu"] or 0 for r in rows]
    mem = [r["mem"] or 0 for r in rows]
    pk_c = max(rows, key=lambda r: r["cpu"] or 0)
    pk_m = max(rows, key=lambda r: r["mem"] or 0)
    on_batt = [r for r in rows if r.get("plugged") == 0]
    watts = [r["watts"] for r in on_batt if r.get("watts")]
    # how fast the charge fell while unplugged: summed over each unbroken stretch on battery
    drop = mins = 0.0
    prev = None
    for r in rows:
        if r.get("plugged") == 0 and r.get("batt") is not None:
            if prev is not None and r["ts"] - prev["ts"] < 180 and r["batt"] <= prev["batt"]:
                drop += prev["batt"] - r["batt"]
                mins += (r["ts"] - prev["ts"]) / 60
            prev = r
        else:
            prev = None
    def rank(name_key, val_key, floor):
        agg: dict[str, list] = {}
        for r in rows:
            nm = r.get(name_key)
            if nm and (r.get(val_key) or 0) >= floor:
                a = agg.setdefault(nm, [0, 0.0, 0.0])
                a[0] += 1
                a[1] += r[val_key]
                a[2] = max(a[2], r[val_key])
        out = [{"app": nice(k), "minutes": v[0], "share": v[0] / n, "avg": v[1] / v[0], "peak": v[2]} for k, v in agg.items()]
        return sorted(out, key=lambda a: -a["minutes"])[:6]
    hours: dict[int, list] = {}
    for r in rows:
        h = time.localtime(r["ts"]).tm_hour
        b = hours.setdefault(h, [0, 0.0, 0.0])
        b[0] += 1
        b[1] += r["cpu"] or 0
        b[2] += r["mem"] or 0
    return {
        "n": n, "hours": n / 60, "first": rows[0]["ts"],
        "cpu_avg": sum(cpu) / n, "cpu_peak": pk_c["cpu"], "cpu_peak_ts": pk_c["ts"], "cpu_peak_app": nice(pk_c.get("top_cpu") or ""),
        "cpu_busy_min": sum(1 for v in cpu if v >= 80),
        "mem_avg": sum(mem) / n, "mem_peak": pk_m["mem"], "mem_peak_ts": pk_m["ts"], "mem_peak_app": nice(pk_m.get("top_mem") or ""),
        "mem_tight_min": sum(1 for v in mem if v >= 85),
        "batt_min": len(on_batt), "watts_avg": sum(watts) / len(watts) if watts else None,
        "drain_per_hour": drop / mins * 60 if mins >= 10 else None,
        "top_cpu": rank("top_cpu", "top_cpu_pct", 5.0), "top_mem": rank("top_mem", "top_mem_mb", 200.0),
        "by_hour": [{"hour": h, "cpu": v[1] / v[0], "mem": v[2] / v[0], "n": v[0]} for h, v in sorted(hours.items())],
    }


def per_day(incs: list, crash: list, days: int = 7) -> list[dict]:
    """Spikes and crashes counted for each of the last `days` days, oldest first."""
    import datetime as _dt
    today = _dt.date.today()
    out = []
    for i in range(days - 1, -1, -1):
        d = today - _dt.timedelta(days=i)
        a, b = time.mktime(d.timetuple()), time.mktime((d + _dt.timedelta(days=1)).timetuple())
        out.append({"day": d, "spikes": sum(1 for x in incs if a <= x["ts"] < b),
                    "crashes": sum(1 for x in crash if a <= x["ts"] < b)})
    return out


def health_summary() -> str:
    """Spoken: the state in a sentence, then the top suggestions."""
    import sysmon
    snap = sysmon.snapshot(0.3)
    tips = advice(snap=snap)
    import disk_usage
    import power
    sc = scores(snap, power.status(), disk_usage.usage("/"), incidents(7), crashes(7))
    head = (f"System health is {sc['overall']} out of 100, {sc['word'].lower()}. "
            f"Processor is at {snap['cpu_pct']:.0f} percent and memory at {snap['mem_pct']:.0f} percent.")
    serious = [t for t in tips if t["level"] in ("bad", "warn")]
    if not serious:
        return head + " Everything looks healthy."
    lines = [head, f"{len(serious)} thing{'s' if len(serious) != 1 else ''} to look at."]
    for t in serious[:3]:
        lines.append(f"{t['title']}. {t['detail'].split('. ')[-1].rstrip('.')}.")      # the last sentence is the fix
    return " ".join(lines)


if __name__ == "__main__":
    for a in advice():
        print(f"[{a['level']:4}] {a['area']:8} {a['title']}\n        {a['detail']}")
    print("\ncrashes:", [(time.strftime('%d %b %H:%M', time.localtime(c['ts'])), c['app'], c['kind']) for c in crashes()])
    print("\n" + health_summary())
