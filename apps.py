"""Index installed .desktop apps, fuzzy-match spoken names, launch them."""
import configparser
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from rapidfuzz import fuzz, utils

import config
import paths

APP_DIRS = [
    Path("/usr/share/applications"),
    Path("/usr/local/share/applications"),
    Path.home() / ".local/share/applications",
    Path("/var/lib/flatpak/exports/share/applications"),
    Path.home() / ".local/share/flatpak/exports/share/applications",
    Path("/var/lib/snapd/desktop/applications"),
]


@dataclass
class App:
    id: str            # desktop file id without ".desktop"
    name: str
    generic: str = ""
    keywords: list = field(default_factory=list)
    exec_bin: str = ""
    wm_class: str = ""     # StartupWMClass: what its windows are called
    web: bool = False      # a site installed as an app: it runs inside the browser's process
    _name_proc: str = field(default="", repr=False)
    _name_words: tuple = field(default=(), repr=False)
    _id_tail: str = field(default="", repr=False)
    _gen_proc: str = field(default="", repr=False)
    _kw_proc: tuple = field(default=(), repr=False)
    _waydroid: bool = field(default=False, repr=False)

    def __post_init__(self):
        self._name_proc = utils.default_process(self.name)
        self._name_words = tuple(self._name_proc.split())
        self._id_tail = utils.default_process(self.id.split(".")[-1])
        self._gen_proc = utils.default_process(self.generic) if self.generic else ""
        self._kw_proc = tuple(utils.default_process(k) for k in self.keywords if k)
        self._waydroid = self.id.startswith("waydroid.")


def _parse(path: Path):
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        cp.read(path, encoding="utf-8")
        e = cp["Desktop Entry"]
    except Exception:
        return None
    if e.get("Type") != "Application":
        return None
    if e.get("NoDisplay", "false").lower() == "true" or e.get("Hidden", "false").lower() == "true":
        return None
    name = e.get("Name")
    if not name:
        return None
    kw = [k.strip() for k in e.get("Keywords", "").split(";") if k.strip()]
    raw_exec = (e.get("Exec") or "").strip()
    exec_bin = ""
    if raw_exec:
        first = raw_exec.split()[0].strip("\"'")
        exec_bin = os.path.basename(first)
        if exec_bin in ("env", "snap", "flatpak", "bash", "sh"):
            for tok in raw_exec.split()[1:]:
                if "=" not in tok and not tok.startswith("-"):
                    exec_bin = os.path.basename(tok.strip("\"'"))
                    break
    web = "--app=" in raw_exec or "--app-id=" in raw_exec or path.stem.startswith("WebApp-")
    return App(id=path.stem, name=name, generic=e.get("GenericName", ""), keywords=kw, exec_bin=exec_bin,
               wm_class=(e.get("StartupWMClass") or "").strip(), web=web)


def _dirs_signature() -> list:
    sig = []
    for d in APP_DIRS:
        try:
            st = d.stat()
            sig.append([str(d), st.st_mtime_ns, st.st_size])
        except OSError:
            pass
    return sig


def load_apps():
    if sys.platform == "win32":
        import win_platform
        out = []
        for row in win_platform.list_windows_apps():
            out.append(App(
                id=row["desktop"], name=row["name"], generic=row.get("generic", ""),
                keywords=row.get("keywords", []), exec_bin=row.get("exec", ""),
                wm_class=row.get("wm_class", ""), web=False,
            ))
        return out
    if sys.platform == "darwin":
        import mac_platform
        out = []
        for row in mac_platform.list_macos_apps():
            out.append(App(
                id=row["desktop"], name=row["name"], generic=row.get("generic", ""),
                keywords=row.get("keywords", []), exec_bin=row.get("exec", ""),
                wm_class=row.get("wm_class", ""), web=False,
            ))
        return out
    cache_path = paths.cache("app_index_v2.json")
    sig = _dirs_signature()
    if cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if cached.get("sig") == sig and isinstance(cached.get("apps"), list):
                return [App(**row) for row in cached["apps"]]
        except Exception:
            pass

    apps = {}
    for d in APP_DIRS:
        if not d.is_dir():
            continue
        for p in d.glob("*.desktop"):
            a = _parse(p)  # later dirs (user/flatpak) override system ones
            if a:
                apps[p.stem] = a
    out = list(apps.values())
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(
            json.dumps({
                "sig": sig,
                "apps": [
                    {
                        "id": a.id, "name": a.name, "generic": a.generic,
                        "keywords": a.keywords, "exec_bin": a.exec_bin,
                        "wm_class": a.wm_class, "web": a.web,
                    }
                    for a in out
                ],
            }),
            encoding="utf-8",
        )
    except Exception:
        pass
    return out


class AppIndex:
    def __init__(self):
        self.apps = load_apps()
        self._exact: dict[str, App] = {}
        for a in self.apps:
            if a._waydroid:
                continue
            for key in (a._name_proc, a._id_tail):
                if key and (key not in self._exact or len(a.name) < len(self._exact[key].name)):
                    self._exact[key] = a
        self._sorted_names = sorted({a.name for a in self.apps if not a._waydroid})

    def names(self):
        return self._sorted_names

    def match(self, query: str):
        """Return (App, score) for best match, or (None, 0)."""
        q = utils.default_process(query)
        if not q:
            return None, 0
        q = re.sub(r"^(?:a|an|the|my|up)\s+", "", q)
        q = re.sub(r"\s+(?:app|application|program)$", "", q).strip()
        if not q:
            return None, 0
        q = utils.default_process(config.ALIASES.get(q, q))
        hit = self._exact.get(q)
        if hit is not None:
            return hit, 100.0
        q_words = q.split()
        nq = len(q_words)
        allow_subset = (" and " not in q and "," not in query)
        best, best_score = None, 0.0
        for a in self.apps:
            name_proc = a._name_proc
            s = max(
                fuzz.ratio(q, name_proc),
                fuzz.token_sort_ratio(q, name_proc),
                fuzz.ratio(q, a._id_tail),
            )
            if allow_subset and nq <= len(a._name_words):
                ts = 0.95 * fuzz.token_set_ratio(q, name_proc)
                if ts > s:
                    s = ts
            if a._gen_proc:
                gs = 0.9 * fuzz.ratio(q, a._gen_proc)
                if gs > s:
                    s = gs
            for kp in a._kw_proc:
                ks = 0.8 * fuzz.ratio(q, kp)
                if ks > s:
                    s = ks
            if a._waydroid:
                s -= 5
            if s > best_score or (s == best_score and best and len(a.name) < len(best.name)):
                best, best_score = a, s
        if best_score >= config.MATCH_THRESHOLD:
            return best, best_score
        return None, best_score


def _raise_window(pid: int = 0, wm_class: str = "", hint: str = "") -> bool:
    """Bring a window to the front through Delilah's GNOME extension (the only way on Wayland,
    where xdotool sees nothing). True only when a window was really raised."""
    if not pid and not wm_class:
        return False
    try:
        out = subprocess.run(
            ["gdbus", "call", "--session", "--dest", "org.delilah.Context", "--object-path", "/org/delilah/Context",
             "--method", "org.delilah.Context.ActivateWindow", str(int(pid)), wm_class, hint[:40]],
            capture_output=True, text=True, timeout=2).stdout.strip()
    except Exception:
        return False
    return bool(out) and out.replace(" ", "") not in ("('',)", '("",)')


def focus_running_app(app: App) -> bool:
    """If `app` already has an open window, bring it to the front and return True."""
    if sys.platform == "win32":
        import win_platform
        for q in (app.name, app.wm_class, Path(app.exec_bin).stem if app.exec_bin else ""):
            if q and win_platform.focus_window_by_name(q):
                return True
        return False
    if sys.platform == "darwin":
        import mac_platform
        return mac_platform.focus_app(app.name)
    if app.web:
        # A web app shares the browser's process, so "the browser is running" says nothing about it.
        # Only its own window counts; otherwise the caller launches it.
        return _raise_window(wm_class=app.wm_class or app.id)
    for cls in dict.fromkeys(c for c in (app.wm_class, app.exec_bin, app.id.split(".")[-1]) if c and len(c) >= 4):
        if _raise_window(wm_class=cls):
            return True
    env = dict(os.environ)
    env.setdefault("DISPLAY", ":0")

    terms: list[str] = []
    short_name = re.sub(r"\s+(?:desktop|app|client)$", "", app.name, flags=re.I).strip()
    for t in (app.name, short_name, app.exec_bin, app.id.split(".")[-1]):
        t = (t or "").strip()
        if t and len(t) >= 3 and t not in terms:
            terms.append(t)

    # 1) Try focusing an existing window via xdotool
    for term in terms:
        for extra in (["--onlyvisible", "--name", term], ["--name", term]):
            try:
                out = subprocess.check_output(
                    ["xdotool", "search", *extra],
                    env=env, stderr=subprocess.DEVNULL, timeout=1.2,
                ).decode().strip()
                wids = [w for w in out.splitlines() if w.strip()]
                if wids:
                    subprocess.run(
                        ["xdotool", "windowactivate", wids[-1]],
                        env=env, stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL, timeout=1.2,
                    )
                    return True
            except Exception:
                pass

    # 2) Fallback: check if the binary/snap process is already running (ignore shells/python wrappers)
    proc_tokens = [t.lower() for t in (app.exec_bin, app.id.split("_")[-1], short_name.lower()) if t and len(t) >= 4]
    if proc_tokens:
        try:
            ps_out = subprocess.check_output(
                ["ps", "-eo", "pid,comm,args"],
                stderr=subprocess.DEVNULL, timeout=1.0,
            ).decode(errors="ignore")
            my_pids = {str(os.getpid()), str(os.getppid())}
            tried = 0
            for line in ps_out.splitlines()[1:]:
                parts = line.strip().split(None, 2)
                if len(parts) < 3:
                    continue
                pid, comm, args = parts[0], parts[1].lower(), parts[2].lower()
                if pid in my_pids or comm in ("bash", "sh", "zsh", "dash", "ps"):
                    continue
                if any(tok in comm or f"/{tok}" in args for tok in proc_tokens):
                    tried += 1
                    if tried > 4:            # a browser has dozens of helper processes
                        break
                    if _raise_window(pid=int(pid)):
                        return True
                    raised = False
                    try:
                        wout = subprocess.check_output(
                            ["xdotool", "search", "--pid", pid],
                            env=env, stderr=subprocess.DEVNULL, timeout=1.0,
                        ).decode().strip()
                        wids = [w for w in wout.splitlines() if w.strip()]
                        if wids:
                            subprocess.run(
                                ["xdotool", "windowactivate", wids[-1]],
                                env=env, stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL, timeout=1.0,
                            )
                            raised = True
                    except Exception:
                        pass
                    if raised:
                        return True
                    # no window we can raise here (in the tray, or a helper process): keep looking;
                    # if nothing turns up, launching it again is what brings its window up
        except Exception:
            pass
    return False


def launch(app: App, force_new: bool = False):
    if not force_new and focus_running_app(app):
        return
    if sys.platform == "win32":
        import win_platform
        if app.exec_bin:
            win_platform.open_target(app.exec_bin)
        return
    if sys.platform == "darwin":
        import mac_platform
        mac_platform.launch_app(app.exec_bin or app.name)
        return
    subprocess.Popen(["gtk-launch", app.id], start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def web_search(query: str):
    """Open search or news inside Delilah's built-in browser (fallback to xdg-open)."""
    from urllib.parse import quote_plus
    import threading
    import web_summary

    url = web_summary.news_url(query) if web_summary.NEWS_RE.search(query) else config.SEARCH_URL.format(quote_plus(query))

    def _open_in_hub():
        try:
            import browser_client
            res = browser_client.open_url(url)
            if res and res.get("ok"):
                return
        except Exception:
            pass
        subprocess.Popen(["xdg-open", url], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    threading.Thread(target=_open_in_hub, daemon=True).start()


if __name__ == "__main__":
    import sys
    idx = AppIndex()
    print(f"{len(idx.apps)} apps indexed")
    for q in sys.argv[1:] or ["firefox", "terminal", "files", "calculator"]:
        a, s = idx.match(q)
        print(f"{q!r:20} -> {a.name if a else None} ({a.id if a else ''}) score={s:.0f}")
