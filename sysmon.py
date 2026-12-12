"""Read-only Linux task manager inspection & background anomaly monitor (/proc).

Provides:
- On-demand snapshots of CPU, RAM, load average, and top processes by CPU/memory.
- A lightweight background SystemMonitor that alerts when an app shows sustained
  unusual CPU or memory activity (with hysteresis + per-app cooldowns).
"""
import os
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path

_CLK_TCK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
_PAGE_SIZE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096
_NCPU = os.cpu_count() or 1


def _read_text(path: Path) -> str:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


def _system_mem_kb() -> tuple[int, int]:
    """Return (total_kb, available_kb) on Linux, Windows, or macOS."""
    if sys.platform == "win32":
        try:
            import win_platform
            return win_platform.mem_stats_kb()
        except Exception:
            return 0, 0
    if sys.platform == "darwin":
        try:
            import mac_platform
            return mac_platform.mem_stats_kb()
        except Exception:
            return 0, 0
    total = avail = 0
    for line in _read_text(Path("/proc/meminfo")).splitlines():
        if line.startswith("MemTotal:"):
            total = int(line.split()[1])
        elif line.startswith("MemAvailable:"):
            avail = int(line.split()[1])
        if total and avail:
            break
    return total, avail


def _total_cpu_jiffies() -> tuple[int, int]:
    """Return (total_jiffies, idle_jiffies) from /proc/stat (Linux) or GetSystemTimes (Windows)."""
    if sys.platform == "win32":
        try:
            import ctypes
            class _FILETIME(ctypes.Structure):
                _fields_ = [("dwLowDateTime", ctypes.c_ulong), ("dwHighDateTime", ctypes.c_ulong)]
            idle, kernel, user = _FILETIME(), _FILETIME(), _FILETIME()
            if ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                def _u64(ft): return (ft.dwHighDateTime << 32) | ft.dwLowDateTime
                i, k, u = _u64(idle), _u64(kernel), _u64(user)
                return (k + u) // 10000, i // 10000
        except Exception:
            pass
        return 1, 1
    if sys.platform == "darwin":
        try:
            import psutil
            ct = psutil.cpu_times()
            total = int((ct.user + ct.nice + ct.system + ct.idle) * 100)
            idle = int(ct.idle * 100)
            return max(1, total), max(0, idle)
        except Exception:
            return 1, 1
    first = _read_text(Path("/proc/stat")).splitlines()[0]
    parts = [int(x) for x in first.split()[1:9]]
    total = sum(parts)
    idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
    return total, idle


def _read_proc_samples() -> dict[int, tuple[str, int, int]]:
    """Return {pid: (comm, cpu_jiffies, rss_kb)} for all readable /proc/<pid> entries."""
    if sys.platform in ("win32", "darwin"):
        try:
            import psutil
            out_w: dict[int, tuple[str, int, int]] = {}
            for p in psutil.process_iter(["pid", "name", "cpu_times", "memory_info"]):
                try:
                    info = p.info
                    ct = info.get("cpu_times")
                    mi = info.get("memory_info")
                    j = int(((ct.user + ct.system) if ct else 0.0) * 100)
                    rss_kb = int((mi.rss if mi else 0) // 1024)
                    out_w[int(info["pid"])] = (str(info.get("name") or ""), j, rss_kb)
                except Exception:
                    pass
            return out_w
        except Exception:
            return {}
    out: dict[int, tuple[str, int, int]] = {}
    page_kb = _PAGE_SIZE
    with os.scandir("/proc") as it:
        for entry in it:
            name = entry.name
            if not (name[0].isdigit() and name.isdigit()):
                continue
            try:
                with open(f"/proc/{name}/stat", "rb") as f:
                    stat = f.read(320)
            except OSError:
                continue
            if not stat:
                continue
            rparen = stat.rfind(b")")
            lparen = stat.find(b"(")
            if lparen < 0 or rparen < 0:
                continue
            comm = stat[lparen + 1:rparen].decode("utf-8", "replace")
            fields = stat[rparen + 2:].split()
            if len(fields) < 22:
                continue
            try:
                utime = int(fields[11])
                stime = int(fields[12])
                rss_pages = int(fields[21])
            except ValueError:
                continue
            out[int(name)] = (comm, utime + stime, (rss_pages * page_kb) >> 10)
    return out


def snapshot(sample_interval: float = 0.25) -> dict:
    """Take a quick two-point /proc snapshot and return system + top-process metrics."""
    t0, idle0 = _total_cpu_jiffies()
    p0 = _read_proc_samples()
    time.sleep(max(0.05, sample_interval))
    t1, idle1 = _total_cpu_jiffies()
    p1 = _read_proc_samples()
    return _compute_snapshot(t0, idle0, p0, t1, idle1, p1)


def _compute_snapshot(t0, idle0, p0, t1, idle1, p1, exclude_pids: set[int] | None = None) -> dict:
    dt_total = max(1, t1 - t0)
    dt_idle = max(0, idle1 - idle0)
    sys_cpu_pct = round(100.0 * (dt_total - dt_idle) / dt_total, 1)

    total_kb, avail_kb = _system_mem_kb()
    used_kb = max(0, total_kb - avail_kb)
    mem_pct = round(100.0 * used_kb / max(1, total_kb), 1)

    try:
        load_1m = float(_read_text(Path("/proc/loadavg")).split()[0])
    except Exception:
        load_1m = 0.0

    # Aggregate by process name so multi-process apps (chrome, code, etc.) roll up cleanly
    by_app: dict[str, dict] = defaultdict(lambda: {"name": "", "cpu_pct": 0.0, "mem_mb": 0.0, "pids": 0})
    for pid, (comm, j1, rss_kb) in p1.items():
        if exclude_pids and pid in exclude_pids:
            continue
        prev = p0.get(pid)
        cpu_pct = 0.0
        if prev is not None:
            dj = max(0, j1 - prev[1])
            cpu_pct = 100.0 * dj / dt_total
        rec = by_app[comm]
        rec["name"] = comm
        rec["cpu_pct"] += cpu_pct
        rec["mem_mb"] += rss_kb / 1024.0
        rec["pids"] += 1

    apps = list(by_app.values())
    for a in apps:
        a["cpu_pct"] = round(a["cpu_pct"], 1)
        a["mem_mb"] = round(a["mem_mb"], 0)

    top_cpu = sorted(apps, key=lambda a: a["cpu_pct"], reverse=True)[:5]
    top_mem = sorted(apps, key=lambda a: a["mem_mb"], reverse=True)[:5]

    return {
        "cpu_pct": sys_cpu_pct,
        "mem_used_gb": round(used_kb / (1024 * 1024), 1),
        "mem_total_gb": round(total_kb / (1024 * 1024), 1),
        "mem_pct": mem_pct,
        "load_1m": load_1m,
        "ncpu": _NCPU,
        "total_procs": len(p1),
        "top_cpu": top_cpu,
        "top_mem": top_mem,
    }


def format_summary(focus: str = "all") -> str:
    """Return a concise, overlay-friendly summary of system activity."""
    snap = snapshot(0.25)
    lines = [
        f"System: CPU {snap['cpu_pct']}% · RAM {snap['mem_used_gb']}/{snap['mem_total_gb']} GB ({snap['mem_pct']}%)"
    ]
    if focus in ("all", "cpu"):
        lines.append("Top CPU:")
        for a in snap["top_cpu"][:3]:
            if a["cpu_pct"] >= 0.5:
                lines.append(f"• {a['name']}: {a['cpu_pct']}% CPU ({int(a['mem_mb'])} MB)")
    if focus in ("all", "mem"):
        lines.append("Top Memory:")
        for a in snap["top_mem"][:3]:
            gb = a["mem_mb"] / 1024.0
            sz = f"{gb:.1f} GB" if gb >= 1.0 else f"{int(a['mem_mb'])} MB"
            lines.append(f"• {a['name']}: {sz} ({a['cpu_pct']}% CPU)")
    return "\n".join(lines)


class SystemMonitor:
    """Background /proc watcher that alerts on sustained unusual app activity."""

    def __init__(self, on_alert, interval_sec: float = 12.0,
                 cpu_threshold: float = 60.0, mem_pct_threshold: float = 28.0,
                 sys_mem_threshold: float = 92.0, cooldown_sec: float = 600.0):
        self.on_alert = on_alert
        self.interval_sec = interval_sec
        self.cpu_threshold = cpu_threshold
        self.mem_pct_threshold = mem_pct_threshold
        self.sys_mem_threshold = sys_mem_threshold
        self.cooldown_sec = cooldown_sec
        self._stop = threading.Event()
        self._thread = None
        self._streaks: dict[str, int] = defaultdict(int)
        self._last_alert: dict[str, float] = {}
        self._mem_baseline: dict[str, float] = {}

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _incident(self, kind: str, app: str, value: float, detail: str):
        try:
            import sysperf
            sysperf.record_incident(kind, sysperf.nice(app), float(value), detail)
        except Exception:
            pass

    def _can_alert(self, key: str, now: float) -> bool:
        return (now - self._last_alert.get(key, 0.0)) >= self.cooldown_sec

    def _loop(self):
        t0, idle0 = _total_cpu_jiffies()
        p0 = _read_proc_samples()
        while not self._stop.wait(self.interval_sec):
            try:
                t1, idle1 = _total_cpu_jiffies()
                p1 = _read_proc_samples()
                snap = _compute_snapshot(t0, idle0, p0, t1, idle1, p1, exclude_pids={os.getpid()})
                t0, idle0, p0 = t1, idle1, p1
                self._evaluate(snap)
                self._polls = getattr(self, "_polls", 0) + 1
                if self._polls % max(1, round(60 / self.interval_sec)) == 1:      # one sample a minute
                    import sysperf
                    sysperf.record(snap)
            except Exception:
                pass

    def _evaluate(self, snap: dict):
        now = time.time()
        total_mb = snap["mem_total_gb"] * 1024.0

        # 1) Sustained high CPU by a single app (3 consecutive polls = ~36s)
        hot_cpu = set()
        for app in snap["top_cpu"]:
            name = app["name"]
            if app["cpu_pct"] >= self.cpu_threshold:
                hot_cpu.add(name)
                self._streaks[f"cpu:{name}"] += 1
                if self._streaks[f"cpu:{name}"] >= 3 and self._can_alert(f"cpu:{name}", now):
                    self._last_alert[f"cpu:{name}"] = now
                    self.on_alert(f"Heads up — {name} has been using {int(app['cpu_pct'])}% CPU.")
                    self._incident("cpu", name, app["cpu_pct"], f"Used {int(app['cpu_pct'])}% of the processor for over half a minute.")
        for k in list(self._streaks):
            if k.startswith("cpu:") and k[4:] not in hot_cpu:
                self._streaks[k] = 0

        # 2) Rapid memory spike / heavy memory hog by an app
        for app in snap["top_mem"]:
            name = app["name"]
            mb = app["mem_mb"]
            base = self._mem_baseline.setdefault(name, mb)
            # Slowly adapt baseline upward/downward so steady-state browsers don't false-trigger
            self._mem_baseline[name] = 0.85 * base + 0.15 * mb
            pct = 100.0 * mb / max(1.0, total_mb)
            if pct >= self.mem_pct_threshold and (mb - base) >= 450.0 and self._can_alert(f"mem:{name}", now):
                self._last_alert[f"mem:{name}"] = now
                self.on_alert(f"Heads up — {name} spiked to {mb / 1024.0:.1f} GB of RAM.")
                self._incident("mem", name, mb, f"Jumped to {mb / 1024.0:.1f} GB of memory (up {int(mb - base)} MB).")

        # 3) Critical overall RAM pressure
        if snap["mem_pct"] >= self.sys_mem_threshold:
            self._streaks["sys:mem"] += 1
            if self._streaks["sys:mem"] >= 3 and self._can_alert("sys:mem", now):
                self._last_alert["sys:mem"] = now
                top = snap["top_mem"][0] if snap["top_mem"] else None
                extra = f" Top user is {top['name']} at {top['mem_mb'] / 1024.0:.1f} GB." if top else ""
                self.on_alert(f"Memory is at {int(snap['mem_pct'])}%.{extra}")
                self._incident("pressure", top["name"] if top else "", snap["mem_pct"],
                               f"Memory reached {int(snap['mem_pct'])}%.{extra}")
        else:
            self._streaks["sys:mem"] = 0

