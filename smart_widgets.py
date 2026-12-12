"""Smart Widgets engine for Delilah's Dynamic Island overlay.

Powers:
- clip:    Smart Clipboard Ring (last 6 items, URL/error/money/code classification + USD/NGN FX)
- shelf:   Top-edge Drag & Drop Stash (files, books, screenshots, text snippets + instant actions)
- reader:  Mini Book & Doc TTS Transport (play/pause/page/speed synced with reading history)
- lens:    Screen Region / Window Snap + Gemini Vision OCR & Error Explain
- money:   Finance Pulse (today's spend vs daily cap, month pace, upcoming bills, live USD/NGN)
- power:   Battery & Thermal Guard (charge %, watts, ETA, health, 1-tap power profile switcher)
- predict: Active-App & Time-of-Day Routine Predictor (3 tailored 1-tap macros)
- sound:   Procedural Focus Soundscape Mixer (Brown noise, Warm rain, Binaural drone + Focus sync)
- net:     Network Ping, Mic & Local/Cloud LLM Health monitor
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

import numpy as np

import config
import paths
import store


# ---------------------------------------------------------------------------
# 1. Live FX Rate (USD <-> NGN) with persistent cache
# ---------------------------------------------------------------------------
_fx_lock = threading.Lock()
_fx_mem: dict[str, float] = {"rate": 0.0, "ts": 0.0}


def get_usd_ngn_rate(allow_network: bool = True) -> float:
    """Return cached USD->NGN exchange rate (refreshes at most every 6 hours)."""
    now = time.time()
    with _fx_lock:
        if _fx_mem["rate"] > 0 and (now - _fx_mem["ts"] < 21600 or not allow_network):
            return _fx_mem["rate"]
    try:
        raw = store.get_setting("fx_usd_ngn_json", "") or ""
        if raw:
            d = json.loads(raw)
            r, ts = float(d.get("rate", 0)), float(d.get("ts", 0))
            if r > 100:
                with _fx_lock:
                    _fx_mem["rate"], _fx_mem["ts"] = r, ts
                if now - ts < 21600 or not allow_network:
                    return r
    except Exception:
        pass
    if allow_network:
        try:
            req = urllib.request.Request(
                "https://open.er-api.com/v6/latest/USD",
                headers={"User-Agent": "Delilah/2.0"},
            )
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                ngn = float((data.get("rates") or {}).get("NGN") or 0)
                if ngn > 100:
                    with _fx_lock:
                        _fx_mem["rate"], _fx_mem["ts"] = ngn, now
                    try:
                        store.set_setting("fx_usd_ngn_json", json.dumps({"rate": round(ngn, 2), "ts": now}))
                    except Exception:
                        pass
                    return round(ngn, 2)
        except Exception:
            pass
    return _fx_mem["rate"] if _fx_mem["rate"] > 100 else 1600.0


# ---------------------------------------------------------------------------
# 2. Smart Clipboard Ring (clip)
# ---------------------------------------------------------------------------
_URL_RE = re.compile(r"^https?://\S+$", re.I)
_MONEY_RE = re.compile(
    r"(?:(?P<sym>[$₦€£])\s*(?P<v1>\d[\d,]*(?:\.\d+)?)\s*(?P<s1>[kKmM])?)"
    r"|(?:(?P<v2>\d[\d,]*(?:\.\d+)?)\s*(?P<s2>[kKmM])?\s*(?P<cur>USD|NGN|EUR|GBP|naira|dollars?)\b)",
    re.I,
)
_ERR_RE = re.compile(r"(Traceback \(most recent|Exception:|Error:|ERR!|SyntaxError|TypeError|ValueError|failed with)", re.I)
_CODE_RE = re.compile(r"(\bdef\s+\w+|\bclass\s+\w+|\bimport\s+\w+|\bconst\s+\w+|=>|\{\s*\n|SELECT\s+.+\s+FROM\b)")


def classify_clipboard(text: str) -> tuple[str, str]:
    """Return (kind, fx_or_meta_hint) for copied text."""
    t = (text or "").strip()
    if not t:
        return "text", ""
    if _URL_RE.match(t):
        dom = re.sub(r"^https?://(?:www\.)?", "", t, flags=re.I).split("/")[0]
        return "url", dom[:28]
    if _ERR_RE.search(t):
        return "error", "Error / stack trace"
    m = _MONEY_RE.search(t)
    if m and len(t) <= 80:
        rate = get_usd_ngn_rate(allow_network=False)
        raw_v = (m.group("v1") or m.group("v2") or "0").replace(",", "")
        suf = (m.group("s1") or m.group("s2") or "").lower()
        mult = 1_000_000.0 if suf == "m" else (1_000.0 if suf == "k" else 1.0)
        try:
            val = float(raw_v) * mult
            sym = (m.group("sym") or m.group("cur") or "").upper()
            if sym in ("$", "USD", "DOLLAR", "DOLLARS"):
                return "money", f"≈ ₦{val * rate:,.0f}"
            if sym in ("₦", "NGN", "NAIRA"):
                return "money", f"≈ ${val / max(1.0, rate):,.2f}"
            if sym in ("€", "EUR"):
                return "money", f"≈ ₦{val * rate * 1.08:,.0f}"
            if sym in ("£", "GBP"):
                return "money", f"≈ ₦{val * rate * 1.27:,.0f}"
        except Exception:
            pass
    if _CODE_RE.search(t):
        return "code", "Code snippet"
    words = len(t.split())
    return "text", f"{words} word{'s' if words != 1 else ''}"


class ClipboardRing:
    """The pill's Clipboard widget. Backed by clip_history (shared with the Hub and the iPhone app)."""

    def __init__(self, limit: int = 9):
        self.limit = limit

    def push(self, text: str, source: str = "laptop", device: str = "") -> dict | None:
        t = (text or "").strip()
        if not t or len(t) < 2 or len(t) > 25000:
            return None
        import clip_history
        try:
            return clip_history.add(t, source, device)
        except Exception as e:
            print(f"[clip] not saved: {e!r}", flush=True)
            return None

    def clear(self):
        import clip_history
        clip_history.clear(keep_pinned=True)

    def snapshot(self) -> dict:
        import clip_history
        try:
            return clip_history.ring_snapshot(self.limit)
        except Exception:
            return {"count": 0, "items": [], "latest": None}


# ---------------------------------------------------------------------------
# 3. Top-Edge Drop Shelf (shelf)
# ---------------------------------------------------------------------------
_BOOK_EXTS = {".pdf", ".epub", ".docx", ".txt", ".md"}
_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def _fmt_bytes(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


class DropShelf:
    def __init__(self, limit: int = 5):
        self.limit = limit
        self._file = paths.cache("drop_shelf.json")
        self._items: list[dict] = []
        self._seq = 0
        self._lock = threading.Lock()
        self._load()

    def _load(self):
        try:
            if self._file.is_file():
                rows = json.loads(self._file.read_text(encoding="utf-8"))
                if isinstance(rows, list):
                    for r in rows[: self.limit]:
                        p = r.get("path", "")
                        if p and not Path(p).exists():
                            continue
                        self._seq += 1
                        r["id"] = self._seq
                        self._items.append(r)
        except Exception:
            pass

    def _save(self):
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            self._file.write_text(json.dumps(self._items[: self.limit]), encoding="utf-8")
        except Exception:
            pass

    def add_path(self, path_str: str) -> dict | None:
        p = Path(path_str).expanduser()
        if not p.exists():
            return None
        ext = p.suffix.lower()
        kind = "book" if ext in _BOOK_EXTS else ("image" if ext in _IMG_EXTS else "file")
        try:
            sz = _fmt_bytes(p.stat().st_size) if p.is_file() else "Folder"
        except Exception:
            sz = ""
        with self._lock:
            self._items = [it for it in self._items if it.get("path") != str(p)]
            self._seq += 1
            item = {
                "id": self._seq,
                "kind": kind,
                "name": p.name,
                "path": str(p),
                "text": "",
                "ext": (ext.lstrip(".").upper() or "FILE")[:5],
                "meta": sz,
                "ts": time.time(),
            }
            self._items.insert(0, item)
            self._items = self._items[: self.limit]
            self._save()
            return dict(item)

    def add_text(self, txt: str) -> dict | None:
        t = (txt or "").strip()
        if not t:
            return None
        prev = " ".join(t.split())[:48]
        with self._lock:
            self._items = [it for it in self._items if it.get("text") != t]
            self._seq += 1
            item = {
                "id": self._seq,
                "kind": "text",
                "name": prev + ("…" if len(t) > 48 else ""),
                "path": "",
                "text": t[:12000],
                "ext": "TEXT",
                "meta": f"{len(t.split())}w",
                "ts": time.time(),
            }
            self._items.insert(0, item)
            self._items = self._items[: self.limit]
            self._save()
            return dict(item)

    def remove(self, item_id: int):
        with self._lock:
            self._items = [it for it in self._items if int(it.get("id", 0)) != int(item_id)]
            self._save()

    def clear(self):
        with self._lock:
            self._items.clear()
            self._save()

    def snapshot(self) -> dict:
        with self._lock:
            items = [dict(x) for x in self._items]
        return {"count": len(items), "items": items}


# ---------------------------------------------------------------------------
# 4. Mini Book & Doc TTS Transport (reader)
# ---------------------------------------------------------------------------
class PillBookPlayer:
    SPEEDS = (1.0, 1.2, 1.4)

    def __init__(self, on_change=None):
        self.on_change = on_change
        self._ctrl = None
        self._sentence = ""
        self._speed_idx = 0
        self._lock = threading.Lock()

    def _ensure_ctrl(self):
        if self._ctrl is not None:
            return self._ctrl
        import book_reader
        self._ctrl = book_reader.BookPlaybackController(
            on_sentence=self._on_sent,
            on_page_turn=lambda _p: self._emit(),
            on_state=lambda _s: self._emit(),
        )
        return self._ctrl

    def _on_sent(self, page_idx: int, start: int, end: int, _dur: float):
        try:
            ctrl = self._ctrl
            if ctrl and ctrl.book and 0 <= page_idx < len(ctrl.book.pages):
                pg = ctrl.book.pages[page_idx]
                self._sentence = " ".join(pg[start:end].split())[:130]
        except Exception:
            pass
        self._emit()

    def _emit(self):
        if callable(self.on_change):
            try:
                self.on_change(self.snapshot())
            except Exception:
                pass

    def load_file(self, path_str: str, auto_play: bool = False) -> bool:
        import book_reader
        try:
            bk = book_reader.load_book(path_str)
            prog = store.get_reading_progress(bk.path) or {}
            ctrl = self._ensure_ctrl()
            ctrl.load(bk, int(prog.get("page_idx", 0)), int(prog.get("sent_idx", 0)))
            pg = bk.pages[ctrl.page_idx] if bk.pages else ""
            self._sentence = " ".join(pg.split())[:120]
            store.save_reading_progress(bk.path, bk.title, bk.fmt, ctrl.page_idx, len(bk.pages), ctrl.sent_idx)
            if auto_play:
                ctrl.play()
            self._emit()
            return True
        except Exception:
            return False

    def ensure_latest_loaded(self) -> bool:
        ctrl = self._ensure_ctrl()
        if ctrl.book is not None:
            return True
        hist = store.list_reading_history(limit=3)
        for h in hist:
            p = h.get("path", "")
            if p and Path(p).is_file():
                return self.load_file(p, auto_play=False)
        return False

    def toggle_play(self):
        if not self.ensure_latest_loaded():
            self._emit()
            return
        ctrl = self._ensure_ctrl()
        if ctrl.playing:
            ctrl.pause()
        else:
            ctrl.play()
        self._emit()

    def step_page(self, delta: int):
        if not self.ensure_latest_loaded():
            return
        ctrl = self._ensure_ctrl()
        if not ctrl.book:
            return
        was_playing = ctrl.playing
        new_p = max(0, min(len(ctrl.book.pages) - 1, ctrl.page_idx + delta))
        if was_playing:
            ctrl.pause()
        ctrl.page_idx = new_p
        ctrl.sent_idx = 0
        self._sentence = " ".join(ctrl.book.pages[new_p].split())[:120]
        store.save_reading_progress(ctrl.book.path, ctrl.book.title, ctrl.book.fmt, new_p, len(ctrl.book.pages), 0)
        if was_playing:
            ctrl.play(page_idx=new_p, sent_idx=0)
        self._emit()

    def cycle_speed(self):
        self._speed_idx = (self._speed_idx + 1) % len(self.SPEEDS)
        spd = self.SPEEDS[self._speed_idx]
        try:
            config.KOKORO_SPEED = spd
        except Exception:
            pass
        self._emit()

    def snapshot(self) -> dict:
        hist = []
        try:
            hist = store.list_reading_history(limit=3) or []
        except Exception:
            pass
        ctrl = self._ctrl
        spd = self.SPEEDS[self._speed_idx]
        if ctrl and ctrl.book:
            bk = ctrl.book
            tot = max(1, len(bk.pages))
            pg = ctrl.page_idx + 1
            pct = int(round(100.0 * pg / tot))
            return {
                "has_book": True,
                "playing": bool(ctrl.playing),
                "title": bk.title,
                "path": bk.path,
                "fmt": bk.fmt,
                "page": pg,
                "total_pages": tot,
                "pct": pct,
                "sentence": self._sentence or "Ready to read aloud.",
                "speed": spd,
                "history_count": len(hist),
            }
        if hist:
            top = hist[0]
            tot = max(1, int(top.get("total_pages") or 1))
            pg = min(tot, int(top.get("page_idx") or 0) + 1)
            return {
                "has_book": True,
                "playing": False,
                "title": top.get("title") or Path(top.get("path", "Book")).stem,
                "path": top.get("path") or "",
                "fmt": top.get("fmt") or "DOC",
                "page": pg,
                "total_pages": tot,
                "pct": int(round(100.0 * pg / tot)),
                "sentence": "Tap Play to resume where you stopped.",
                "speed": spd,
                "history_count": len(hist),
            }
        return {
            "has_book": False,
            "playing": False,
            "title": "No book open yet",
            "path": "",
            "fmt": "",
            "page": 0,
            "total_pages": 0,
            "pct": 0,
            "sentence": "Drop a PDF/EPUB onto the pill or open Reader in Hub.",
            "speed": spd,
            "history_count": 0,
        }


# ---------------------------------------------------------------------------
# 5. Screen Lens (lens) — Region / Fullscreen Snap + Vision OCR / Explain
# ---------------------------------------------------------------------------
class ScreenLens:
    def __init__(self, on_change=None):
        self.on_change = on_change
        self._dir = paths.cache("snaps")
        self._last_path = ""
        self._last_ts = 0.0
        self._result = "Snap any screen region for instant OCR or error help."
        self._busy = False

    def _emit(self):
        if callable(self.on_change):
            try:
                self.on_change(self.snapshot())
            except Exception:
                pass

    def snapshot(self) -> dict:
        age = int(time.time() - self._last_ts) if self._last_ts else -1
        return {
            "path": self._last_path,
            "has_snap": bool(self._last_path and Path(self._last_path).is_file()),
            "age_sec": age,
            "busy": self._busy,
            "result": self._result,
        }

    def capture(self, interactive: bool = True, after_action: str = "") -> str | None:
        self._busy = True
        self._result = "Select a region…" if interactive else "Capturing screen…"
        self._emit()
        self._dir.mkdir(parents=True, exist_ok=True)
        out = self._dir / f"snap_{int(time.time())}.png"
        ok = False
        try:
            script = Path(__file__).resolve().parent / "portal_screenshot.py"
            if interactive:
                code = (
                    "import sys, gi; gi.require_version('Gio','2.0'); from gi.repository import Gio; "
                    f"sys.path.insert(0, {str(script.parent)!r}); import portal_screenshot as ps; "
                    "bus = Gio.bus_get_sync(Gio.BusType.SESSION, None); "
                    f"ok, _ = ps._try_portal(bus, True, {str(out)!r}, 20000); "
                    "sys.exit(0 if ok else 1)"
                )
                r = subprocess.run(["/usr/bin/python3", "-c", code], timeout=25)
                ok = r.returncode == 0 and out.is_file()
            else:
                r = subprocess.run(["/usr/bin/python3", str(script), str(out)], timeout=12)
                ok = r.returncode == 0 and out.is_file()
        except Exception:
            ok = False

        if ok:
            self._last_path = str(out)
            self._last_ts = time.time()
            self._result = f"Captured {out.name} · pick OCR or Explain."
            self._busy = False
            self._emit()
            if after_action:
                self.analyze(after_action)
            return str(out)
        self._busy = False
        self._result = "Capture cancelled or unavailable."
        self._emit()
        return None

    def analyze(self, mode: str = "ocr") -> str | None:
        if not self._last_path or not Path(self._last_path).is_file():
            return self.capture(interactive=True, after_action=mode)
        self._busy = True
        self._result = "Reading text from snap…" if mode == "ocr" else "Analyzing screen…"
        self._emit()
        import cloud_llm
        if mode == "ocr":
            prompt = (
                "Extract all readable text from this screenshot verbatim. "
                "Preserve line breaks cleanly. Output ONLY the extracted text, no commentary."
            )
        else:
            prompt = (
                "Explain concisely in 1-2 short sentences what is on this screen. "
                "If there is an error, bug, or question, give the direct fix."
            )
        ans = cloud_llm.describe_image(self._last_path, prompt=prompt)
        self._busy = False
        if ans:
            self._result = " ".join(ans.split())[:170]
            self._emit()
            return ans.strip()
        self._result = "Vision unavailable (add a Gemini or OpenRouter key in Cloud Boost)."
        self._emit()
        return None


# ---------------------------------------------------------------------------
# 6. Finance Pulse (money) & Battery Guard (power)
# ---------------------------------------------------------------------------
def money_pulse_snapshot() -> dict:
    try:
        import finance
        hide = (store.get_setting("finance_hide", "0") or "0") == "1"
        snap = finance.snapshot()
        rate = get_usd_ngn_rate(allow_network=False)
        today_out = float((snap.get("today") or {}).get("out") or 0.0)
        month_out = float(snap.get("everyday") or 0.0)
        plan = finance.budget_plan() or {}
        limits = plan.get("limits") or {}
        monthly_cap = sum(float(v) for v in limits.values() if v) if limits else float(snap.get("projected_month_spend") or 0.0)
        daily_cap = monthly_cap / 30.0 if monthly_cap > 0 else 0.0
        due = finance.due_soon(7) or []
        accs = snap.get("accounts") or []
        bal = sum(float(a.get("balance") or 0.0) for a in accs if (a.get("currency") or "NGN") == "NGN" and a.get("balance") is not None)
        ep = finance.earnings_plan(usd_ngn=rate)
        if hide:
            today_str, cap_str, month_str, bal_str = "₦••••", "₦••••", "₦••••", "₦••••"
            need_day_str = need_week_str = need_month_str = "₦••••"
            week_prog_str = week_target_str = week_left_str = "₦••••"
        else:
            today_str = finance.fmt(today_out, "NGN", short=True)
            cap_str = finance.fmt(daily_cap, "NGN", short=True) if daily_cap > 0 else "No cap"
            month_str = finance.fmt(month_out, "NGN", short=True)
            bal_str = finance.fmt(bal, "NGN", short=True) if bal > 0 else ""
            need_day_str = finance.fmt(ep["need_day"], "NGN", short=True)
            need_week_str = finance.fmt(ep["need_week"], "NGN", short=True)
            need_month_str = finance.fmt(ep["need_month"], "NGN", short=True)
            week_prog_str = finance.fmt(ep["week_progress"], "NGN", short=True)
            week_target_str = finance.fmt(ep["week_target"], "NGN", short=True)
            week_left_str = finance.fmt(ep["week_shortfall"], "NGN", short=True)
        frac = min(1.5, today_out / daily_cap) if daily_cap > 0 else 0.0
        return {
            "today_str": today_str,
            "cap_str": cap_str,
            "month_str": month_str,
            "bal_str": bal_str,
            "frac": frac,
            "usd_ngn": round(rate),
            "due_count": len(due),
            "due_next": due[0].get("name", "") if due else "",
            "hide": hide,
            "has_goals": bool(ep["has_goals"]),
            "need_day_str": need_day_str,
            "need_week_str": need_week_str,
            "need_month_str": need_month_str,
            "week_prog_str": week_prog_str,
            "week_target_str": week_target_str,
            "week_left_str": week_left_str,
            "week_pct": float(ep["week_pct"]),
            "week_met": bool(ep["week_met"]),
            "week_target": float(ep["week_target"]),
        }
    except Exception:
        rate = get_usd_ngn_rate(allow_network=False)
        return {
            "today_str": "₦0",
            "cap_str": "No cap",
            "month_str": "₦0",
            "bal_str": "",
            "frac": 0.0,
            "usd_ngn": round(rate),
            "due_count": 0,
            "due_next": "",
            "hide": False,
        }


def power_guard_snapshot(top_cpu: str = "") -> dict:
    try:
        import power
        st = power.status() or {}
        if not st:
            return {"has_battery": False, "profile": power.profile(), "profiles": power.profiles(), "top_hog": top_cpu}
        mins = st.get("minutes")
        if mins is not None:
            m = int(round(mins))
            eta = f"{m}m" if m < 60 else f"{m // 60}h {m % 60:02d}m"
        else:
            eta = "AC" if st.get("plugged") else "—"
        return {
            "has_battery": True,
            "percent": st.get("percent") or 0,
            "state": st.get("state") or "idle",
            "plugged": bool(st.get("plugged")),
            "watts": st.get("watts"),
            "eta": eta,
            "health": st.get("health"),
            "profile": st.get("profile") or "balanced",
            "profiles": power.profiles(),
            "top_hog": top_cpu,
        }
    except Exception:
        return {"has_battery": False, "profile": "balanced", "profiles": [], "top_hog": top_cpu}


# ---------------------------------------------------------------------------
# 7. Active-App & Time-of-Day Routine Predictor (predict)
# ---------------------------------------------------------------------------
def _active_window() -> tuple[str, str]:
    """Return (wm_class, window_title) via zero-fork ctypes libX11 (~0.03 ms)."""
    try:
        import mem_governor
        return mem_governor.x11_active_window()
    except Exception:
        return "", ""


def predict_context_snapshot(clip_snap: dict | None = None, meeting_info: dict | None = None, reader_snap: dict | None = None) -> dict:
    cls, title = _active_window()
    low = f"{cls} {title}".lower()
    hr = dt.datetime.now().hour
    latest_clip = (clip_snap or {}).get("latest") or {}
    clip_kind = latest_clip.get("kind", "")

    actions: list[dict] = []
    if meeting_info and float(meeting_info.get("minutes", 99)) <= 15:
        ctx = f"Pre-meeting · {meeting_info.get('title', 'Call')[:22]}"
        if meeting_info.get("url"):
            actions.append({"key": "join_rec", "icon": "video", "label": "Join + Notes", "cmd": "__join_rec__"})
        actions.append({"key": "rec", "icon": "record", "label": "Record notes", "cmd": "__start_rec__"})
        actions.append({"key": "dnd", "icon": "bell_off", "label": "Quiet mode", "cmd": "__toggle_dnd__"})
    elif any(k in low for k in ("code", "antigravity", "cursor", "pycharm", "terminal", "kitty", "alacritty", "wezterm", "nvim")):
        app_lbl = cls[:18] or "Developer IDE"
        ctx = f"Coding · {app_lbl}"
        if clip_kind in ("error", "code"):
            actions.append({"key": "fix_clip", "icon": "bolt", "label": "Fix copied err", "cmd": "explain my clipboard"})
        else:
            actions.append({"key": "snap_err", "icon": "camera", "label": "Explain screen", "cmd": "__lens_explain__"})
        actions.append({"key": "deep50", "icon": "focus", "label": "Deep 50m", "cmd": "__focus_50__"})
        actions.append({"key": "brown", "icon": "headphones", "label": "Brown noise", "cmd": "__sound_toggle__"})
    elif any(k in low for k in ("brave", "chrome", "firefox", "chromium", "zen")):
        ctx = f"Browsing · {(title.split('—')[0].split('-')[0].strip() or cls)[:22]}"
        if clip_kind == "url":
            actions.append({"key": "sum_url", "icon": "spark", "label": "Summarize link", "cmd": "summarize my clipboard"})
        else:
            actions.append({"key": "ocr_snap", "icon": "camera", "label": "OCR region", "cmd": "__lens_ocr__"})
        actions.append({"key": "save_kb", "icon": "note", "label": "Save clip to KB", "cmd": "save what I just copied to my knowledge base"})
        actions.append({"key": "read_clip", "icon": "speak", "label": "Read copied", "cmd": "__read_clip__"})
    elif hr < 11:
        ctx = "Morning flow"
        actions.append({"key": "brief", "icon": "news", "label": "Morning brief", "cmd": "read me the news"})
        actions.append({"key": "inbox", "icon": "mail", "label": "Triage inbox", "cmd": "check my unread emails"})
        actions.append({"key": "plan", "icon": "focus", "label": "Focus 25m", "cmd": "__focus_25__"})
    elif hr >= 18:
        ctx = "Evening wind-down"
        if (reader_snap or {}).get("has_book"):
            actions.append({"key": "book", "icon": "book", "label": "Resume book", "cmd": "__reader_play__"})
        actions.append({"key": "spend", "icon": "wallet", "label": "Today's spend", "cmd": "__switch_money__"})
        actions.append({"key": "tomorrow", "icon": "clock", "label": "Tomorrow's plan", "cmd": "what is on my calendar tomorrow"})
    else:
        ctx = f"Active · {(cls or 'Desktop')[:20]}"
        actions.append({"key": "focus25", "icon": "focus", "label": "Focus 25m", "cmd": "__focus_25__"})
        actions.append({"key": "memo", "icon": "mic", "label": "Voice memo", "cmd": "__memo_start__"})
        actions.append({"key": "ocr", "icon": "camera", "label": "Snap & OCR", "cmd": "__lens_ocr__"})

    return {"context": ctx, "app": cls, "title": title[:44], "actions": actions[:3]}


# ---------------------------------------------------------------------------
# 8. Procedural Focus Soundscape Mixer (sound)
# ---------------------------------------------------------------------------
class FocusSoundMixer:
    MODES = (("brown", "Brown noise"), ("rain", "Warm rain"), ("drone", "Deep drone"))
    LEVELS = (("soft", "Soft", 0.25), ("med", "Med", 0.52), ("deep", "Deep", 0.85))

    def __init__(self, on_change=None):
        self.on_change = on_change
        self.playing = False
        self.mode = "brown"
        self.level_idx = 1
        self.sync_focus = True
        self._ducked = False
        self._stop_ev = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def _emit(self):
        if callable(self.on_change):
            try:
                self.on_change(self.snapshot())
            except Exception:
                pass

    def snapshot(self) -> dict:
        lk, ll, _ = self.LEVELS[self.level_idx]
        ml = dict(self.MODES).get(self.mode, "Brown noise")
        return {
            "playing": self.playing,
            "ducked": self._ducked,
            "mode": self.mode,
            "mode_label": ml,
            "level": lk,
            "level_label": ll,
            "sync_focus": self.sync_focus,
        }

    def set_ducked(self, duck: bool):
        if self._ducked != duck:
            self._ducked = duck
            self._emit()

    def on_timer_active(self, active: bool):
        if not self.sync_focus:
            return
        if active and not self.playing:
            self.start()
        elif not active and self.playing:
            self.stop()

    def toggle(self):
        if self.playing:
            self.stop()
        else:
            self.start()

    def select_mode(self, mode: str):
        if mode in dict(self.MODES):
            self.mode = mode
            self._emit()

    def cycle_level(self):
        self.level_idx = (self.level_idx + 1) % len(self.LEVELS)
        self._emit()

    def toggle_sync(self):
        self.sync_focus = not self.sync_focus
        self._emit()

    def start(self):
        with self._lock:
            if self.playing:
                return
            self._stop_ev.clear()
            self.playing = True
            self._thread = threading.Thread(target=self._audio_loop, daemon=True, name="focus-sound")
            self._thread.start()
        self._emit()

    def stop(self):
        with self._lock:
            self._stop_ev.set()
            self.playing = False
            proc = self._proc
            self._proc = None
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass
        self._emit()

    def _synth_chunk(self, sr: int, n: int, rng: np.random.Generator, state: dict) -> np.ndarray:
        _, _, gain = self.LEVELS[self.level_idx]
        if self._ducked:
            gain *= 0.12
        mode = self.mode
        if mode == "brown":
            white = rng.standard_normal((n, 2)).astype(np.float32) * 0.035
            out = np.empty_like(white)
            last = state.get("brown", np.zeros(2, dtype=np.float32))
            # Fast leaky integrator via IIR loop in blocks or cumulative sum with high-pass decay
            cs = np.cumsum(white, axis=0) + last
            # Remove drift with moving baseline
            drift = np.linspace(cs[0], cs[-1], n, dtype=np.float32) * 0.85
            out = np.tanh((cs - drift) * 0.45) * (0.38 * gain)
            state["brown"] = (cs[-1] - drift[-1]) * 0.92
            return out
        if mode == "rain":
            white = rng.standard_normal((n, 2)).astype(np.float32)
            # 3-tap lowpass + gentle random droplet envelopes
            kern = np.array([0.2, 0.35, 0.25, 0.12, 0.08], dtype=np.float32)
            l = np.convolve(white[:, 0], kern, mode="same")
            r = np.convolve(white[:, 1], kern, mode="same")
            drops = (rng.random((n, 2), dtype=np.float32) > 0.9988).astype(np.float32) * rng.uniform(0.2, 0.55)
            drops_l = np.convolve(drops[:, 0], np.exp(-np.linspace(0, 5, 48)).astype(np.float32), mode="same")
            drops_r = np.convolve(drops[:, 1], np.exp(-np.linspace(0, 5, 48)).astype(np.float32), mode="same")
            out = np.stack([l * 0.16 + drops_l, r * 0.16 + drops_r], axis=1)
            return np.clip(out * gain, -0.9, 0.9)
        # "drone": warm 110Hz + 165Hz fifth + subtle 2Hz binaural shimmer
        t0 = state.get("t0", 0.0)
        t = (np.arange(n, dtype=np.float32) / sr) + t0
        state["t0"] = float(t[-1] + 1.0 / sr) % 1000.0
        lfo = 0.82 + 0.18 * np.sin(2 * np.pi * 0.12 * t)
        ch_l = (0.55 * np.sin(2 * np.pi * 110.0 * t) + 0.28 * np.sin(2 * np.pi * 165.0 * t) + 0.12 * np.sin(2 * np.pi * 220.0 * t)) * lfo
        ch_r = (0.55 * np.sin(2 * np.pi * 111.5 * t) + 0.28 * np.sin(2 * np.pi * 165.5 * t) + 0.12 * np.sin(2 * np.pi * 220.0 * t)) * lfo
        out = np.stack([ch_l, ch_r], axis=1).astype(np.float32) * (0.24 * gain)
        return out

    def _audio_loop(self):
        sr = 24000
        chunk = sr // 2  # 0.5s chunks for instant mode/volume response
        rng = np.random.default_rng()
        state: dict = {}
        cmd = None
        if shutil.which("paplay"):
            cmd = ["paplay", "--raw", f"--rate={sr}", "--format=s16le", "--channels=2", "--latency-msec=120"]
        elif shutil.which("aplay"):
            cmd = ["aplay", "-q", "-t", "raw", "-f", "S16_LE", "-c", "2", "-r", str(sr)]
        if not cmd:
            self.playing = False
            self._emit()
            return
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            with self._lock:
                self._proc = proc
            while not self._stop_ev.is_set() and proc.poll() is None:
                pcm = self._synth_chunk(sr, chunk, rng, state)
                s16 = np.clip(pcm * 32767.0, -32767, 32767).astype(np.int16).tobytes()
                if proc.stdin:
                    proc.stdin.write(s16)
                    proc.stdin.flush()
        except Exception:
            pass
        finally:
            try:
                if self._proc and self._proc.poll() is None:
                    self._proc.terminate()
            except Exception:
                pass
            self._proc = None
            if self.playing:
                self.playing = False
                self._emit()


# ---------------------------------------------------------------------------
# 9. Network, Mic & AI Engine Health (net)
# ---------------------------------------------------------------------------
def net_health_snapshot(mic_paused: bool = False, mic_listening: bool = False) -> dict:
    ping_ms: int | None = None
    t0 = time.monotonic()
    try:
        with socket.create_connection(("1.1.1.1", 443), timeout=1.2):
            ping_ms = max(1, int(round((time.monotonic() - t0) * 1000)))
    except Exception:
        ping_ms = None

    local_llm = False
    local_name = "Off"
    try:
        mp = Path(getattr(config, "LLM_MODEL", ""))
        if mp.is_file():
            local_llm = True
            local_name = mp.stem.split("-instruct")[0].replace("qwen", "Qwen ").replace("Qwen ", "Qwen").title()
    except Exception:
        pass

    cloud = None
    try:
        import cloud_llm
        cloud = cloud_llm.active_provider()
    except Exception:
        pass

    mic_st = "Paused" if mic_paused else ("Listening" if mic_listening else "Ready")
    if ping_ms is None:
        net_lbl, quality = "Offline", "bad"
    elif ping_ms <= 65:
        net_lbl, quality = f"{ping_ms} ms · Fast", "good"
    elif ping_ms <= 180:
        net_lbl, quality = f"{ping_ms} ms · Fair", "warn"
    else:
        net_lbl, quality = f"{ping_ms} ms · Slow", "bad"

    ai_lbl = f"{(cloud or '').title()} + {local_name}" if (cloud and local_llm) else (
        f"{(cloud or '').title()} Cloud" if cloud else (f"Local ({local_name})" if local_llm else "Rules only")
    )
    return {
        "online": ping_ms is not None,
        "ping_ms": ping_ms,
        "net_label": net_lbl,
        "quality": quality,
        "mic_status": mic_st,
        "ollama": local_llm,
        "local_name": local_name,
        "cloud": cloud or "",
        "ai_label": ai_lbl,
    }
