"""What this computer can handle. Delilah looks at the memory, processor and graphics card and says, for
each of her heavier jobs, whether it will run well here, be usable, or is better left off.

Works on Linux, Windows and macOS with nothing but the standard library. Nothing is changed by looking:
checks() only reports, recommended() only suggests.
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import time

import config

_cache: dict = {"t": 0.0, "sys": None}

LEVEL_WORD = {"good": "Runs well", "ok": "Usable", "poor": "Not recommended"}


# ------------------------------------------------------------------ what the machine has
def _ram_mb() -> tuple[int, int]:
    """(installed, available now) in MB; 0 when it can't be read."""
    sysname = platform.system()
    try:
        if sysname == "Linux":
            info = {}
            for ln in open("/proc/meminfo"):
                k, _, v = ln.partition(":")
                info[k] = int(v.split()[0]) // 1024
            return info.get("MemTotal", 0), info.get("MemAvailable", 0)
        if sysname == "Darwin":
            total = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True,
                                       timeout=3).stdout) // (1 << 20)
            free = 0
            out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=3).stdout
            page = 4096
            for ln in out.splitlines():
                if "page size of" in ln:
                    page = int(ln.split("page size of")[1].split()[0])
                if ln.startswith(("Pages free", "Pages inactive", "Pages speculative")):
                    free += int(ln.split(":")[1].strip().rstrip("."))
            return total, free * page // (1 << 20)
        if sysname == "Windows":
            import ctypes

            class _Mem(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = _Mem()
            m.dwLength = ctypes.sizeof(_Mem)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.ullTotalPhys // (1 << 20), m.ullAvailPhys // (1 << 20)
    except Exception:
        pass
    return 0, 0


def _cores() -> tuple[int, int]:
    """(physical cores, threads)."""
    threads = os.cpu_count() or 1
    try:
        if platform.system() == "Linux":
            seen, phys, core = set(), "0", None
            for ln in open("/proc/cpuinfo"):
                if ln.startswith("physical id"):
                    phys = ln.split(":")[1].strip()
                elif ln.startswith("core id"):
                    core = ln.split(":")[1].strip()
                    seen.add((phys, core))
            if seen:
                return len(seen), threads
        elif platform.system() == "Darwin":
            n = int(subprocess.run(["sysctl", "-n", "hw.physicalcpu"], capture_output=True, text=True,
                                   timeout=3).stdout)
            return n, threads
    except Exception:
        pass
    return max(1, threads // 2), threads


def _gpu() -> str:
    """A graphics card Delilah's models can use: its name, or "" for none (built-in Intel/AMD graphics don't count)."""
    if platform.system() == "Darwin" and platform.machine() == "arm64":
        return "Apple silicon"
    if shutil.which("nvidia-smi"):
        try:
            out = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], capture_output=True,
                                 text=True, timeout=4)
            if out.returncode == 0 and out.stdout.strip():
                return out.stdout.strip().splitlines()[0]
        except Exception:
            pass
    return ""


def system(fresh: bool = False) -> dict:
    """ram_gb, free_gb (memory available now), cores, threads, gpu, os, disk_free_gb. Cached for 30 s."""
    if not fresh and _cache["sys"] and time.time() - _cache["t"] < 30:
        return _cache["sys"]
    total, avail = _ram_mb()
    cores, threads = _cores()
    try:
        disk = shutil.disk_usage(config.BASE).free / 1e9
    except Exception:
        disk = 0.0
    s = {"ram_gb": round(total / 1024, 1), "free_gb": round(avail / 1024, 1), "cores": cores, "threads": threads,
         "gpu": _gpu(), "os": {"Darwin": "macOS"}.get(platform.system(), platform.system()),
         "disk_free_gb": round(disk, 1)}
    _cache.update(t=time.time(), sys=s)
    return s


def tier(s: dict | None = None) -> str:
    """small (under 12 GB), standard (12 to 23 GB) or large (24 GB and up). Memory decides it: Delilah's
    models all run on the processor for now, so a graphics card is reported but doesn't change the verdicts."""
    s = s or system()
    if s["ram_gb"] >= 23:
        return "large"
    return "standard" if s["ram_gb"] >= 11.5 else "small"


def describe(s: dict | None = None) -> str:
    s = s or system()
    ram = f"{s['ram_gb']:.0f} GB memory" if s["ram_gb"] else "memory not readable"
    return f"{ram}, {s['cores']} cores, {s['gpu'] or 'no graphics card'}"


# ------------------------------------------------------------------ what that means for each job
def checks(s: dict | None = None) -> list[dict]:
    """One entry per heavier job: key, name, level (good|ok|poor), why, on (is it in use now), setting
    (the setting that switches it, or "")."""
    s = s or system()
    ram, cores, gpu = s["ram_gb"] or 8.0, s["cores"], ""     # models run on the processor: see tier()
    out = []

    def add(key, name, level, why, on=True, setting=""):
        out.append({"key": key, "name": name, "level": level, "word": LEVEL_WORD[level], "why": why,
                    "on": on, "setting": setting})

    add("everyday", "Everyday requests",
        "good" if ram >= 7.5 and cores >= 4 else "ok" if ram >= 5.5 else "poor",
        "The small local model (about 1.5 GB) that answers questions and summarises. "
        + ("Fits comfortably." if ram >= 7.5 and cores >= 4 else
           "Fits, but close other heavy apps for quick answers." if ram >= 5.5 else
           "Too little memory: answers will be slow, and simple commands are all that stay quick."),
        on=bool(config.USE_LLM), setting="USE_LLM")

    add("hearing", "Hearing your commands",
        "good" if cores >= 4 else "ok",
        "Speech is recognised on the processor. " + ("Four or more cores keep it under a second or two."
                                                    if cores >= 4 else "With fewer than four cores expect a short wait "
                                                    "after you stop talking."))

    recheck = bool(getattr(config, "WHISPER_RECHECK_MODEL", ""))
    add("recheck", "Second listen when unsure",
        "good" if ram >= 11.5 and cores >= 4 else "ok" if ram >= 7.5 else "poor",
        "A larger speech model (about 0.5 GB) re-hears commands the fast one wasn't sure of. "
        + ("No trouble here." if ram >= 11.5 and cores >= 4 else
           "Works, and adds a second or two on unclear commands." if ram >= 7.5 else
           "Better off on this little memory."),
        on=recheck, setting="WHISPER_RECHECK_MODEL")

    add("transcribe", "Meeting transcription",
        "good" if gpu or (ram >= 15 and cores >= 6) else "ok" if ram >= 7.5 else "poor",
        "The final transcript uses a large speech model (about 1.6 GB) after the meeting ends. "
        + ("Quick here." if gpu or (ram >= 15 and cores >= 6) else
           "It works, but an hour of meeting can take many minutes; it runs in the background." if ram >= 7.5 else
           "Likely to run out of memory."))

    big = ram >= 23 or (gpu and ram >= 15)
    add("notes", "Meeting notes",
        "good" if big else "ok" if ram >= 7.5 else "poor",
        ("The 7B notes model (about 6 GB while writing) fits with room to spare." if big else
         "The 7B notes model needs about 6 GB free, so it is used when memory allows and the smaller 3B "
         "writes the notes otherwise." if ram >= 14.5 else
         "The 7B notes model won't fit; the 3B (about 2.5 GB) writes the notes, which is fine for short meetings."
         if ram >= 7.5 else "Even the 3B notes model is a squeeze here."))

    kev_good = bool(gpu) and ram >= 15
    kev_ok = not kev_good and ram >= 15 and cores >= 8
    add("kev", "Decision model (Kev)",
        "good" if kev_good else "ok" if kev_ok else "poor",
        ("A graphics card makes each decision take a fraction of a second, so the extra accuracy is free."
         if kev_good else
         "Enough memory and cores that a decision takes a second or two. Worth it if wrong-tool mistakes bother you."
         if kev_ok else
         f"With {describe(s)}, each decision adds 2 to 5 seconds and takes 1.7 GB"
         + (", which is memory Delilah's other models need." if ram < 15 else
            " of memory, for a small gain in picking the right tool.")
         + " Best left off."
         + (" Delilah doesn't use the graphics card yet." if s["gpu"] else "")),
        on=bool(config.USE_KEV), setting="USE_KEV")
    return out


def check(key: str) -> dict | None:
    return next((c for c in checks() if c["key"] == key), None)


def for_setting(setting: str) -> dict | None:
    """The check a setting switches (USE_KEV -> the Kev check), or None."""
    return next((c for c in checks() if c["setting"] == setting), None)


def recommended(s: dict | None = None) -> dict:
    """Settings that suit this computer. A suggestion for first-time setup; nothing is written."""
    s = s or system()
    t = tier(s)
    kev = next(c for c in checks(s) if c["key"] == "kev")["level"] == "good"
    return {"USE_LLM": s["ram_gb"] >= 5.5 or not s["ram_gb"],
            "USE_KEV": kev,
            "WHISPER_MODEL": "small.en" if t == "large" else "base.en",
            "WHISPER_RECHECK_MODEL": "" if t == "small" and s["ram_gb"] < 7.5 else "small.en",
            "LLM_THREADS": max(1, min(4, s["cores"]))}


def summary() -> str:
    """A few spoken sentences."""
    s = system(fresh=True)
    cs = checks(s)
    poor = [c["name"].lower() for c in cs if c["level"] == "poor" and c["on"]]
    off = [c["name"].lower() for c in cs if c["level"] == "poor" and not c["on"]]
    head = f"This computer has {describe(s)}. "
    if not poor:
        tail = "Everything I have switched on suits it."
        if off:
            tail += f" I'm keeping {' and '.join(off)} off, because it would slow me down here."
        return head + tail
    return head + f"It will struggle with {' and '.join(poor)}, so I'd turn that off in Settings."
