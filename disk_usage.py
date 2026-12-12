"""Read-only disk space analysis for Delilah.

This module ONLY reads: it measures sizes with `du`, `stat` and `snap list`, and reports what
the user could clear themselves. It has no delete, move or clean-up code, and nothing in Delilah
calls a delete on its behalf. Hints are advice for the user, never actions.

One low-priority `du -a --threshold` pass lists every file and folder of SCAN_MIN_MB or more;
that single result gives the folder drill-down, the largest files and the clean-up categories.
Results are cached on disk so the Hub and the voice assistant share them.
"""
from __future__ import annotations

import paths
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

HOME = str(Path.home())


def root_path() -> str:
    return Path.home().anchor or "/"
CACHE = paths.cache("disk_scan.json")
SCAN_MIN_MB = 50
SCAN_ROOTS = [HOME, "/usr", "/var", "/opt", "/snap", "/boot", "/srv", "/tmp", "/root"]
MAX_AGE = 30 * 60
_lock = threading.Lock()

# Known space hogs: (name, paths relative to ~ or absolute, plain-language hint for the user)
CATEGORIES = [
    ("Trash", ["~/.local/share/Trash"], "Files you deleted but haven't emptied. Empty the Trash in Files."),
    ("App caches", ["~/.cache"], "Temporary files apps rebuild when needed. Usually safe to clear, app by app."),
    ("npm cache", ["~/.npm"], "Downloaded JavaScript packages. `npm cache clean --force` clears it."),
    ("Gradle cache", ["~/.gradle"], "Android/Java build downloads. Rebuilt on the next build."),
    ("pip cache", ["~/.cache/pip"], "Python package downloads. `pip cache purge` clears it."),
    ("AI model downloads", ["~/.cache/huggingface", "~/.ollama", "~/.cache/torch"],
     "Downloaded AI models. Remove the ones you no longer use."),
    ("Downloads", ["~/Downloads"], "Your Downloads folder. Old installers and archives are often safe to remove."),
    ("Rust / Go caches", ["~/.cargo/registry", "~/go/pkg/mod"], "Package caches; rebuilt when needed."),
    ("Snap packages", ["/var/lib/snapd/snaps"], "Installed snap apps, including older versions kept as backups."),
    ("System logs", ["/var/log/journal"], "System logs. `journalctl --vacuum-size=200M` trims them (needs your password)."),
    ("Package downloads", ["/var/cache/apt/archives"], "Downloaded .deb installers. `sudo apt clean` clears them."),
    ("Docker", ["/var/lib/docker"], "Docker images and containers. `docker system df` shows details."),
    ("Flatpak", ["/var/lib/flatpak", "~/.local/share/flatpak"], "Flatpak apps and runtimes. `flatpak uninstall --unused` removes leftovers."),
]


def _expand(p: str) -> str:
    return os.path.expanduser(p)


def usage(path: str = "") -> dict:
    u = shutil.disk_usage(path or root_path())
    # like `df`: space reserved for the system counts as unavailable, not free
    return {"total": u.total, "used": u.used, "free": u.free,
            "pct": round(100 * u.used / max(1, u.used + u.free))}


def cached(max_age: float = MAX_AGE) -> dict | None:
    try:
        data = json.loads(CACHE.read_text())
        if time.time() - data.get("t", 0) <= max_age:
            return data
    except Exception:
        pass
    return None


def last_scan() -> dict | None:
    return cached(max_age=float("inf"))


def _python_scan(roots: list[str], cancel_ev: threading.Event | None, timeout: float, t0: float) -> tuple[dict[str, int], set[str]]:
    """Cross-platform os.scandir fallback for Windows and macOS (where GNU `du --threshold` is unavailable)."""
    min_bytes = SCAN_MIN_MB << 20
    entries: dict[str, int] = {}
    big_files: set[str] = set()

    def _walk_dir(dpath: str, depth: int) -> int:
        if (cancel_ev is not None and cancel_ev.is_set()) or (time.time() - t0 > timeout) or depth > 16:
            return 0
        total = 0
        try:
            with os.scandir(dpath) as it:
                for ent in it:
                    try:
                        if ent.is_symlink():
                            continue
                        if ent.is_dir(follow_symlinks=False):
                            total += _walk_dir(ent.path, depth + 1)
                        elif ent.is_file(follow_symlinks=False):
                            sz = ent.stat(follow_symlinks=False).st_size
                            total += sz
                            if sz >= min_bytes:
                                p_norm = ent.path.replace("\\", "/")
                                entries[p_norm] = sz
                                big_files.add(p_norm)
                    except OSError:
                        continue
        except OSError:
            return 0
        if total >= min_bytes:
            entries[dpath.replace("\\", "/")] = total
        return total

    for r in roots:
        _walk_dir(r, 0)
    return entries, big_files


def scan(cancel_ev: threading.Event | None = None, timeout: float = 600) -> dict:
    """Run one read-only scan (low CPU and disk priority) and cache it. ~1 minute on a full disk."""
    with _lock:
        t0 = time.time()
        if sys.platform.startswith("linux") and shutil.which("du"):
            roots = [r for r in SCAN_ROOTS if os.path.isdir(r)]
            prefix = (["nice", "-n", "19"] if shutil.which("nice") else []) + (
                ["ionice", "-c", "3"] if shutil.which("ionice") else []
            )
            cmd = prefix + ["du", "-x", "-k", "-a", f"--threshold={SCAN_MIN_MB}M"] + roots
            proc = subprocess.Popen(
                cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True
            )
            entries: dict[str, int] = {}
            assert proc.stdout is not None
            for line in proc.stdout:
                if (cancel_ev is not None and cancel_ev.is_set()) or time.time() - t0 > timeout:
                    proc.kill()
                    break
                kb, _, path = line.rstrip("\n").partition("\t")
                if kb.isdigit() and path:
                    entries[path] = int(kb) * 1024
            proc.wait()
            files = {p for p in entries if os.path.isfile(p) and not os.path.islink(p)}
        else:
            roots = [HOME] if os.path.isdir(HOME) else [root_path()]
            entries, files = _python_scan(roots, cancel_ev, timeout, t0)
            roots = [r.replace("\\", "/") for r in roots]
        data = {"t": time.time(), "secs": round(time.time() - t0, 1), "roots": roots,
                "entries": entries, "files": sorted(files), "snaps": _old_snaps(), "usage": usage(),
                "partial": bool(cancel_ev is not None and cancel_ev.is_set())}
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(CACHE)
        return data


def _old_snaps() -> list[dict]:
    """Disabled (older, kept-as-backup) snap revisions and their file sizes. Read-only."""
    if not sys.platform.startswith("linux") or not shutil.which("snap"):
        return []
    out = []
    try:
        res = subprocess.run(["snap", "list", "--all"], capture_output=True, text=True, timeout=15)
        for ln in res.stdout.splitlines()[1:]:
            parts = ln.split()
            if len(parts) >= 3 and "disabled" in ln:
                name, rev = parts[0], parts[2]
                f = Path(f"/var/lib/snapd/snaps/{name}_{rev}.snap")
                out.append({"name": name, "rev": rev, "size": f.stat().st_size if f.exists() else 0})
    except Exception:
        pass
    return out


# ---------------------------------------------------------------- views over one scan
def children(data: dict, path: str) -> list[dict]:
    """Direct children of `path` that were big enough to be listed, biggest first, plus the rest."""
    ents, files = data["entries"], set(data["files"])
    path = path.rstrip("/") or "/"
    kids = []
    if path == "/":
        kids = [{"path": r, "size": ents.get(r, 0), "is_file": False} for r in data["roots"] if r in ents]
    else:
        pre = path + "/"
        for p, sz in ents.items():
            if p.startswith(pre) and "/" not in p[len(pre):]:
                kids.append({"path": p, "size": sz, "is_file": p in files})
    kids.sort(key=lambda k: -k["size"])
    total = ents.get(path, 0) if path != "/" else data["usage"]["used"]
    rest = total - sum(k["size"] for k in kids)
    if rest > 1 << 20:
        kids.append({"path": "", "size": rest, "is_file": False, "rest": True})
    return kids


def largest_files(data: dict, limit: int = 15) -> list[dict]:
    ents = data["entries"]
    return [{"path": p, "size": ents[p]} for p in sorted(data["files"], key=lambda p: -ents[p])[:limit]]


def categories(data: dict) -> list[dict]:
    ents = data["entries"]
    out = []
    for name, paths, hint in CATEGORIES:
        found = [(_expand(p), ents.get(_expand(p), 0)) for p in paths]
        # a path inside another listed path (pip cache inside ~/.cache) is counted on its own row too
        size = sum(sz for _, sz in found)
        if size >= SCAN_MIN_MB << 20:
            out.append({"name": name, "size": size, "hint": hint,
                        "paths": [p for p, sz in found if sz]})
    old = data.get("snaps") or []
    old_sz = sum(s["size"] for s in old)
    if old_sz >= SCAN_MIN_MB << 20:
        out.append({"name": "Old snap versions", "size": old_sz,
                    "hint": f"{len(old)} older app versions kept as backups. Lowering "
                            "`snap set system refresh.retain=2` keeps fewer (needs your password).",
                    "paths": ["/var/lib/snapd/snaps"]})
    logs = [p for p in data["files"] if p.startswith("/var/log/") and ents[p] >= 1 << 30]
    if logs:
        out.append({"name": "Oversized system logs", "size": sum(ents[p] for p in logs),
                    "hint": "Log files over 1 GB usually mean a program is writing errors non-stop. "
                            "Find the cause first, then old rotated logs (ending .1 or .gz) can be removed "
                            "with your password.",
                    "paths": sorted(logs, key=lambda p: -ents[p])})
    nm = [(p, sz) for p, sz in ents.items() if p.endswith("/node_modules") and "/node_modules/" not in p]
    if nm:
        out.append({"name": f"node_modules folders ({len(nm)})", "size": sum(sz for _, sz in nm),
                    "hint": "Project dependencies; `npm install` brings them back when you need the project.",
                    "paths": [p for p, _ in sorted(nm, key=lambda x: -x[1])[:5]]})
    out.sort(key=lambda c: -c["size"])
    return out


def fmt(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB", "MB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def pretty(path: str) -> str:
    return path.replace(HOME, "~", 1) if path.startswith(HOME) else path


def spoken_summary(data: dict) -> str:
    u = usage()
    top = [k for k in children(data, HOME) if not k.get("rest")][:4]
    cats = categories(data)[:3]
    msg = f"Your disk is {u['pct']}% full, with {fmt(u['free'])} free of {fmt(u['total'])}. "
    big = largest_files(data, 1)
    if big and big[0]["size"] > 0.08 * u["used"]:
        msg += f"One file alone, {pretty(big[0]['path'])}, takes {fmt(big[0]['size'])}. "
    if top:
        msg += "The biggest folders in your home are " + ", ".join(
            f"{os.path.basename(k['path'])} at {fmt(k['size'])}" for k in top) + ". "
    if cats:
        msg += "Things you could clear yourself: " + ", ".join(
            f"{c['name'].split(' (')[0].lower()} at {fmt(c['size'])}" for c in cats) + ". "
    msg += "I only looked; I haven't deleted anything. The Storage page in the Hub has the details."
    return msg
