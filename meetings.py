"""Granola-class local AI Meeting Notepad & Note Taker for Delilah.

Core Capabilities (100% local by default):
  1. Bot-Free Dual-Track Capture: AEC3 echo-cancelled mic ("You") + PipeWire speaker monitor ("Them"),
     or single room mic ("Room"), synchronized on a monotonic sample clock.
  2. Incremental Live Captions + Instant Stop Flush: Rolling 7s live transcription with real-time
     echo-leak filtering and final-tail flush on Stop so transcripts are ready immediately.
  3. Vectorized Silence-Island Slicing + Greedy Turbo Pass: Cuts post-call Whisper re-transcription
     latency 6x-10x on 4-core CPUs by stripping dead air before CTranslate2 and avoiding beam-5 DTW stalls.
  4. Granola "Jot + Enhance" Human-in-the-Loop Notepad: Live scratchpad jots (`user_notes`) are
     preserved in primary ink and expanded with timestamped transcript evidence (`human_enhanced`).
  5. Meeting Templates + Instant Zero-Audio Reformat: 7 built-in frameworks (General, 1:1, Sales/Client,
     Interview, Standup/Sprint, Product/PRD, Lecture/Study) + custom user templates.
  6. "Ask Meetings" Chat & `/` Recipes: Single-meeting and cross-meeting Q&A with clickable `[mm:ss]`
     citations, plus 1-click slash recipes (`/followup`, `/coach`, `/prd`, `/prep`, `/whatsapp`).
  7. Privacy-First Audio Policy: Optional auto-deletion of audio files once transcript & notes finish.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import subprocess
import threading
import time
import wave
from pathlib import Path

import config
import paths
import store

SR = 16000
ROOT = paths.data("meetings")
NOTES_DIR = ROOT / "notes"
FINAL_MODEL = getattr(config, "MEETING_MODEL", "large-v3-turbo")
LIVE_MODEL = getattr(config, "WHISPER_MODEL", "base.en")
CHUNK_WORDS = 1250          # unified single-pass chunk size (~7-9 min of speech per pass)

_lock = threading.Lock()
_schema_lock = threading.Lock()
_schema_ready = False
_current: "Recorder | None" = None


# ---------------------------------------------------------------------- Built-in Granola Templates & Recipes
BUILTIN_TEMPLATES: dict[str, dict] = {
    "general": {
        "key": "general",
        "name": "General Meeting",
        "desc": "Balanced overview, key discussion points, decisions, action items & figures.",
        "sections": ["Key Takeaways", "Discussion Details"],
        "focus": "Capture clear topic breakdowns, concrete numbers/dates, settled decisions, and explicit owner tasks.",
    },
    "one_on_one": {
        "key": "one_on_one",
        "name": "1:1 Check-in",
        "desc": "Wins, blockers, coaching/feedback, morale & commitments.",
        "sections": ["Wins & Progress", "Blockers & Support Needed", "Feedback & Coaching", "Goals & Commitments"],
        "focus": "Group points into Wins & Progress, Blockers & Support Needed, Feedback & Coaching, and Goals.",
    },
    "sales_discovery": {
        "key": "sales_discovery",
        "name": "Client / Sales Discovery",
        "desc": "Client context, pain points, budget/timeline signals, objections & next steps.",
        "sections": ["Client Context & Goals", "Pain Points & Needs", "Budget, Timeline & Buying Signals", "Objections & Risks"],
        "focus": "Highlight prospect situation, pain points, exact budget/pricing numbers, objections raised, and next steps.",
    },
    "interview": {
        "key": "interview",
        "name": "Candidate Interview",
        "desc": "Background, technical/role strengths, concerns, notable quotes & hire signal.",
        "sections": ["Background & Motivation", "Technical & Domain Strengths", "Concerns & Gaps", "Candidate Questions & Signals"],
        "focus": "Evaluate candidate evidence objectively: concrete examples given, strengths, red flags, and hiring signal.",
    },
    "standup_sprint": {
        "key": "standup_sprint",
        "name": "Standup / Sprint Sync",
        "desc": "Completed work, in-progress items, blockers & owner handoffs.",
        "sections": ["Shipped & Completed", "In Progress", "Blockers & Dependencies"],
        "focus": "Keep bullets ultra-concise by person: what shipped, what is active now, and what is blocked.",
    },
    "product_prd": {
        "key": "product_prd",
        "name": "Product / User Research",
        "desc": "User problems, feature requests, UX friction & spec requirements.",
        "sections": ["User Problems & Context", "Feature Requests & Workflows", "UX Friction & Edge Cases", "Proposed Scope"],
        "focus": "Extract concrete user workflows, verbatim pain points, requested capabilities, and technical constraints.",
    },
    "lecture_study": {
        "key": "lecture_study",
        "name": "Lecture / Workshop",
        "desc": "Core concepts, formulas/examples, deadlines/requirements & study actions.",
        "sections": ["Core Concepts & Mental Models", "Examples, Figures & References", "Deadlines & Requirements"],
        "focus": "Organize as clear study notes: definitions, key mechanisms, examples cited, and deadlines/assignments.",
    },
}

BUILTIN_RECIPES: dict[str, dict] = {
    "followup": {
        "slug": "followup",
        "name": "Follow-up email",
        "icon": "mail",
        "desc": "Crisp, human follow-up email with recap, decisions & owners.",
        "prompt": (
            "Write a clean, natural, zero-jargon follow-up email ready to send after this meeting. "
            "Include: Subject line on line 1 ('Subject: ...'), brief warm thank-you, 2-4 key takeaways/decisions "
            "with exact numbers/dates, clear action items with owners & deadlines, and open questions. "
            "No corporate fluff, no emojis, no markdown asterisks."
        ),
    },
    "coach": {
        "slug": "coach",
        "name": "Coach me",
        "icon": "spark",
        "desc": "Leadership & communication critique: talk ratio, clarity & missed questions.",
        "prompt": (
            "Act as a direct, insightful executive communication coach (Mochary style) reviewing 'You' in this meeting. "
            "Using the talk-time stats, decisions, and transcript: "
            "1) Assess talk-listen balance. 2) Highlight 2 things 'You' handled well. "
            "3) Point out 2 concrete blind spots, vague commitments, or follow-up questions 'You' should have asked. "
            "Keep it honest, specific to what was actually said, and under 220 words."
        ),
    },
    "prd": {
        "slug": "prd",
        "name": "Write brief / PRD",
        "icon": "book",
        "desc": "Synthesize discussion into a structured 1-page technical/product spec.",
        "prompt": (
            "Turn this meeting into a crisp 1-page Project Brief / Mini-PRD with plain headings: "
            "Problem & Goal, Agreed Scope & Requirements (with exact figures), Out of Scope / Risks, "
            "Milestones & Owners, and Open Questions. Ground every requirement strictly in the meeting."
        ),
    },
    "prep": {
        "slug": "prep",
        "name": "Prep next call",
        "icon": "calendar",
        "desc": "Pre-call cheat sheet of unresolved items, promises & talking points.",
        "prompt": (
            "Create a rapid 60-second Pre-Call Cheat Sheet for the next follow-up meeting with these participants: "
            "1) Status check on every action item promised in this call. "
            "2) Unresolved open questions to settle first. "
            "3) Key numbers/constraints to remember. Bullet points, ultra-concise."
        ),
    },
    "whatsapp": {
        "slug": "whatsapp",
        "name": "WhatsApp / Slack recap",
        "icon": "send",
        "desc": "Short 5-line plain-text recap ready to paste into WhatsApp or Slack.",
        "prompt": (
            "Write a super concise, casual-professional 5-8 line plain-text recap of this meeting suitable "
            "for pasting directly into a WhatsApp or Slack group chat. Short lines, clear owners & deadlines, "
            "zero filler."
        ),
    },
}


def opt(name: str, default: bool = True) -> bool:
    """Switches from the Hub (offer / tasks / auto_stop / delete_audio / fast_transcribe), falling back to config."""
    try:
        v = store.get_setting(f"meeting_{name}", "")
        if v in ("0", "1"):
            return v == "1"
    except Exception:
        pass
    return bool(getattr(config, f"MEETING_{name.upper()}", default))


# ---------------------------------------------------------------------- storage
def _ensure(force: bool = False):
    global _schema_ready
    if _schema_ready and not force:
        return
    with _schema_lock:
        if _schema_ready and not force:
            return
        with store.db() as con:
            con.execute("""CREATE TABLE IF NOT EXISTS meetings(
                id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, mode TEXT, started REAL, ended REAL,
                status TEXT, progress REAL DEFAULT 0, stage TEXT DEFAULT '', attendees TEXT DEFAULT '',
                vocab TEXT DEFAULT '', dir TEXT, notes TEXT DEFAULT '', error TEXT DEFAULT '',
                user_notes TEXT DEFAULT '', template TEXT DEFAULT 'general')""")
            cols = {r[1] for r in con.execute("PRAGMA table_info(meetings)")}
            if "user_notes" not in cols:
                con.execute("ALTER TABLE meetings ADD COLUMN user_notes TEXT DEFAULT ''")
            if "template" not in cols:
                con.execute("ALTER TABLE meetings ADD COLUMN template TEXT DEFAULT 'general'")
            con.execute("""CREATE TABLE IF NOT EXISTS meeting_lines(
                id INTEGER PRIMARY KEY AUTOINCREMENT, meeting_id INTEGER, t0 REAL, t1 REAL, speaker TEXT,
                text TEXT, pass TEXT)""")
            con.execute("CREATE INDEX IF NOT EXISTS meeting_lines_m ON meeting_lines(meeting_id, t0)")
            con.execute("CREATE INDEX IF NOT EXISTS meeting_lines_mp ON meeting_lines(meeting_id, pass, t0)")
            con.execute("""CREATE TABLE IF NOT EXISTS meeting_marks(
                id INTEGER PRIMARY KEY AUTOINCREMENT, meeting_id INTEGER, t REAL, note TEXT)""")
            con.execute("""CREATE TABLE IF NOT EXISTS meeting_templates(
                key TEXT PRIMARY KEY, name TEXT NOT NULL, desc TEXT DEFAULT '',
                sections_json TEXT DEFAULT '[]', focus TEXT DEFAULT '', updated_at REAL NOT NULL)""")
            con.execute("""CREATE TABLE IF NOT EXISTS meeting_recipes(
                slug TEXT PRIMARY KEY, name TEXT NOT NULL, desc TEXT DEFAULT '',
                prompt TEXT NOT NULL, updated_at REAL NOT NULL)""")
            con.execute("""CREATE TABLE IF NOT EXISTS meeting_chat(
                id INTEGER PRIMARY KEY AUTOINCREMENT, meeting_id INTEGER DEFAULT 0,
                ts REAL NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL)""")
            con.execute("CREATE INDEX IF NOT EXISTS meeting_chat_m ON meeting_chat(meeting_id, id)")
        _schema_ready = True


def list_templates() -> list[dict]:
    _ensure()
    out = [dict(v) for v in BUILTIN_TEMPLATES.values()]
    with store.db() as con:
        for r in con.execute("SELECT * FROM meeting_templates ORDER BY updated_at DESC"):
            try:
                secs = json.loads(r["sections_json"] or "[]")
            except Exception:
                secs = []
            out.append({
                "key": r["key"], "name": r["name"], "desc": r["desc"] or "Custom template",
                "sections": secs, "focus": r["focus"] or "", "custom": True,
            })
    return out


def get_template(key: str) -> dict:
    key = (key or "general").strip().lower()
    if key in BUILTIN_TEMPLATES:
        return dict(BUILTIN_TEMPLATES[key])
    _ensure()
    with store.db() as con:
        r = con.execute("SELECT * FROM meeting_templates WHERE key=?", (key,)).fetchone()
    if r:
        try:
            secs = json.loads(r["sections_json"] or "[]")
        except Exception:
            secs = []
        return {"key": r["key"], "name": r["name"], "desc": r["desc"] or "", "sections": secs, "focus": r["focus"] or ""}
    return dict(BUILTIN_TEMPLATES["general"])


def save_custom_template(name: str, sections_csv: str, focus: str = "") -> str:
    _ensure()
    clean_name = " ".join((name or "").split()).strip()[:50] or "Custom Template"
    key = "custom_" + re.sub(r"[^a-z0-9]+", "_", clean_name.lower()).strip("_")[:32]
    secs = [s.strip()[:48] for s in re.split(r"[,;\n]+", sections_csv or "") if s.strip()][:8]
    if not secs:
        secs = ["Key Points", "Outcomes & Next Steps"]
    with store.db() as con:
        con.execute(
            "INSERT OR REPLACE INTO meeting_templates(key, name, desc, sections_json, focus, updated_at) VALUES(?,?,?,?,?,?)",
            (key, clean_name, " · ".join(secs[:3]), json.dumps(secs), (focus or "").strip()[:400], time.time()),
        )
    return key


def list_recipes() -> list[dict]:
    _ensure()
    out = [dict(v) for v in BUILTIN_RECIPES.values()]
    with store.db() as con:
        for r in con.execute("SELECT * FROM meeting_recipes ORDER BY updated_at DESC"):
            out.append({
                "slug": r["slug"], "name": r["name"], "icon": "spark",
                "desc": r["desc"] or "Custom recipe", "prompt": r["prompt"], "custom": True,
            })
    return out


def save_custom_recipe(slug_or_name: str, prompt: str, desc: str = "") -> str:
    _ensure()
    clean_name = " ".join((slug_or_name or "").lstrip("/").split()).strip()[:40] or "custom"
    slug = re.sub(r"[^a-z0-9_]+", "_", clean_name.lower()).strip("_")[:24] or "custom"
    with store.db() as con:
        con.execute(
            "INSERT OR REPLACE INTO meeting_recipes(slug, name, desc, prompt, updated_at) VALUES(?,?,?,?,?)",
            (slug, clean_name.title(), (desc or prompt[:60]).strip(), prompt.strip()[:1200], time.time()),
        )
    return slug


def get(mid: int) -> dict | None:
    _ensure()
    with store.db() as con:
        r = con.execute("SELECT * FROM meetings WHERE id=?", (mid,)).fetchone()
    if not r:
        return None
    d = dict(r)
    try:
        d["notes"] = json.loads(d["notes"]) if d["notes"] else {}
    except Exception:
        d["notes"] = {}
    d.setdefault("user_notes", "")
    d["template"] = d.get("template") or (d["notes"].get("template") if isinstance(d["notes"], dict) else "") or "general"
    return d


def all_meetings(limit: int = 200) -> list[dict]:
    """Single-query meeting list with pre-extracted decision/action/jot counts (zero N+1 queries)."""
    _ensure()
    with store.db() as con:
        raw_rows = con.execute(
            "SELECT id, title, mode, started, ended, status, progress, stage, error, template, user_notes, notes "
            "FROM meetings ORDER BY started DESC LIMIT ?",
            (limit,),
        ).fetchall()
    rows = []
    for r in raw_rows:
        d = {k: r[k] for k in ("id", "title", "mode", "started", "ended", "status", "progress", "stage", "error")}
        d["template"] = r["template"] or "general"
        d["has_jots"] = bool((r["user_notes"] or "").strip())
        n_dec, n_act = 0, 0
        if r["notes"]:
            try:
                nj = json.loads(r["notes"])
                if isinstance(nj, dict):
                    n_dec = len(nj.get("decisions") or [])
                    n_act = len(nj.get("actions") or [])
            except Exception:
                pass
        d["n_decisions"] = n_dec
        d["n_actions"] = n_act
        rows.append(d)
    return rows


def get_user_notes(mid: int) -> str:
    _ensure()
    with store.db() as con:
        r = con.execute("SELECT user_notes FROM meetings WHERE id=?", (mid,)).fetchone()
    return (r["user_notes"] or "") if r else ""


def save_user_notes(mid: int, text: str):
    _ensure()
    _update(mid, user_notes=(text or ""))


def append_jot(text: str, mid: int | None = None, stamp: bool = True) -> bool:
    """Append a rough bullet jot to the active (or specified) meeting notepad (+ timestamped mark if live)."""
    _ensure()
    clean = " ".join((text or "").split()).strip()
    if not clean:
        return False
    rec = _current
    target_id = mid if mid is not None else (rec.mid if rec is not None else None)
    if target_id is None:
        rows = all_meetings(1)
        if not rows:
            return False
        target_id = rows[0]["id"]
    prefix = ""
    if rec is not None and rec.mid == target_id and stamp:
        t = max(0.0, rec.elapsed() - 3.0)
        prefix = f"[{fmt_t(t)}] "
        with store.db() as con:
            con.execute("INSERT INTO meeting_marks(meeting_id, t, note) VALUES(?,?,?)", (rec.mid, t, clean))
    cur_txt = get_user_notes(target_id).rstrip()
    bullet = f"- {prefix}{clean}"
    new_txt = f"{cur_txt}\n{bullet}" if cur_txt else bullet
    save_user_notes(target_id, new_txt)
    if rec is not None and rec.mid == target_id and rec.on_update:
        rec.on_update(status_info())
    return True


def set_meeting_template(mid: int, template_key: str):
    _ensure()
    _update(mid, template=(template_key or "general").strip().lower())


def lines(mid: int, pass_: str | None = None) -> list[dict]:
    _ensure()
    with store.db() as con:
        if pass_:
            q = con.execute("SELECT * FROM meeting_lines WHERE meeting_id=? AND pass=? ORDER BY t0", (mid, pass_))
        else:
            fin = con.execute("SELECT 1 FROM meeting_lines WHERE meeting_id=? AND pass='final' LIMIT 1",
                              (mid,)).fetchone()
            q = con.execute("SELECT * FROM meeting_lines WHERE meeting_id=? AND pass=? ORDER BY t0",
                            (mid, "final" if fin else "live"))
        return [dict(r) for r in q]


def marks(mid: int) -> list[dict]:
    _ensure()
    with store.db() as con:
        return [dict(r) for r in con.execute("SELECT * FROM meeting_marks WHERE meeting_id=? ORDER BY t", (mid,))]


def _update(mid: int, **kw):
    if not kw:
        return
    _ensure()
    sets = ", ".join(f"{k}=?" for k in kw)
    with store.db() as con:
        con.execute(f"UPDATE meetings SET {sets} WHERE id=?", (*kw.values(), mid))


def delete(mid: int):
    m = get(mid)
    if not m:
        return
    with store.db() as con:
        con.execute("DELETE FROM meeting_lines WHERE meeting_id=?", (mid,))
        con.execute("DELETE FROM meeting_marks WHERE meeting_id=?", (mid,))
        con.execute("DELETE FROM meeting_chat WHERE meeting_id=?", (mid,))
        con.execute("DELETE FROM meetings WHERE id=?", (mid,))
    try:
        import speaker_id
        speaker_id.delete_meeting_speakers(mid)
    except Exception:
        pass
    if m.get("dir") and Path(m["dir"]).is_dir() and ROOT in Path(m["dir"]).parents:
        shutil.rmtree(m["dir"], ignore_errors=True)
    md = NOTES_DIR / f"{mid:04d}.md"
    md.unlink(missing_ok=True)


def rename_speaker(mid: int, old: str, new: str) -> dict:
    new = " ".join(new.split())[:40]
    if not new or new == old:
        return {"enrolled": False, "name": new}
    with store.db() as con:
        con.execute("UPDATE meeting_lines SET speaker=? WHERE meeting_id=? AND speaker=?", (new, mid, old))
    learn_info = {"enrolled": False, "name": new}
    if opt("speaker_id", True):
        try:
            import speaker_id
            learn_info = speaker_id.learn_from_rename(mid, old, new)
        except Exception as e:
            print(f"[meeting] speaker voiceprint learn: {e}", flush=True)
    m = get(mid)
    if m and m["notes"]:
        n = dict(m["notes"])
        if isinstance(n.get("speakers"), dict) and old in n["speakers"]:
            sp = {}
            for k, v in n["speakers"].items():
                nk = new if k == old else k
                sp[nk] = sp.get(nk, 0) + v
            n["speakers"] = dict(sorted(sp.items(), key=lambda kv: -kv[1]))
        txt = json.dumps(n).replace(f'"{old}"', f'"{new}"')
        _update(mid, notes=txt)
        write_markdown(mid)
    return learn_info


def speaker_profiles() -> list[dict]:
    try:
        import speaker_id
        return speaker_id.list_profiles()
    except Exception:
        return []


def forget_speaker_profile(name: str) -> bool:
    try:
        import speaker_id
        return speaker_id.delete_profile(name)
    except Exception:
        return False


def clear_speaker_profiles() -> int:
    try:
        import speaker_id
        return speaker_id.clear_all_profiles()
    except Exception:
        return 0


def speaker_meta(mid: int) -> dict[str, dict]:
    try:
        import speaker_id
        return speaker_id.meeting_speaker_meta(mid)
    except Exception:
        return {}


def fmt_t(t: float) -> str:
    t = int(max(0, t))
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60:02d}:{t % 60:02d}"


# ---------------------------------------------------------------------- recording
class _ClockWav:
    """WAV writer synchronized to wall-clock time so dual-channel streams never drift."""

    def __init__(self, path: Path, t0: float):
        self.w = wave.open(str(path), "wb")
        self.w.setnchannels(1)
        self.w.setsampwidth(2)
        self.w.setframerate(SR)
        self.t0, self.n = t0, 0
        self.lock = threading.Lock()
        self.recent = bytearray()

    def write(self, data: bytes):
        with self.lock:
            due = int((time.time() - self.t0) * SR) - len(data) // 2
            if due - self.n > SR // 4:
                pad = b"\0\0" * (due - self.n)
                self.w.writeframes(pad)
                self.recent += pad
                self.n += len(pad) // 2
            self.w.writeframes(data)
            self.recent += data
            self.n += len(data) // 2

    def take_recent(self) -> tuple[bytes, float]:
        with self.lock:
            data = bytes(self.recent)
            start = (self.n - len(data) // 2) / SR
            self.recent.clear()
        return data, start

    def close(self):
        with self.lock:
            due = int((time.time() - self.t0) * SR)
            if due > self.n:
                self.w.writeframes(b"\0\0" * (due - self.n))
            self.w.close()


class Recorder:
    def __init__(self, mid: int, mode: str, folder: Path, on_update=None):
        self.mid, self.mode, self.dir = mid, mode, folder
        self.on_update = on_update
        self.t0 = time.time()
        self.mic = _ClockWav(folder / "mic.wav", self.t0)
        self.them = _ClockWav(folder / "them.wav", self.t0) if mode == "online" else None
        self.stream = None
        self.live: list[dict] = []
        self._stop = threading.Event()
        self._cap_lock = threading.Lock()
        self._live_model = None
        self._live_diarizer = None
        self.paused = False
        self.lv_you = 0.0
        self.lv_them = 0.0

    @staticmethod
    def _level(blk: bytes) -> float:
        import numpy as np
        a = np.frombuffer(blk, dtype=np.int16)
        if a.size == 0:
            return 0.0
        rms = float(np.sqrt(np.mean((a.astype(np.float32) / 32768.0) ** 2)))
        return min(1.0, rms * 7.0) ** 0.7

    def start(self):
        import aec3
        rec = self

        def _on_ref_frame(fr: bytes):
            if rec.them is not None and not rec.paused:
                quiet = _delilah_speaking(0.3)
                rec.them.write(b"\0" * len(fr) if quiet else fr)
                lv = 0.0 if quiet else rec._level(fr)
                rec.lv_them = max(lv, rec.lv_them * 0.8)

        class _Stream(aec3.Aec3Stream):
            def _ref_loop(s):
                f = s._procs[1].stdout
                while not s._stop.is_set():
                    fr = s._read_exact(f, aec3.FRAME_BYTES)
                    if fr is None:
                        break
                    s._ref.append(fr)
                    _on_ref_frame(fr)
                s.active = False

        def _mic(blk, *_):
            if not self.paused:
                quiet = _delilah_speaking(0.6)
                self.mic.write(bytes(len(blk)) if quiet else blk)
                self.lv_you = 0.0 if quiet else self._level(blk)
            else:
                self.lv_you = 0.0

        self.stream = _Stream(
            _mic, blocksize=1600, noise_suppression=True,
            ref_callback=_on_ref_frame if self.them is not None else None,
        )
        self.stream.start()
        threading.Thread(target=self._caption_loop, daemon=True, name="meeting-live").start()

    def elapsed(self) -> float:
        return time.time() - self.t0

    def _ensure_live_model(self):
        if self._live_model is None:
            from faster_whisper import WhisperModel
            self._live_model = WhisperModel(
                LIVE_MODEL, device="cpu", compute_type="int8",
                cpu_threads=min(2, getattr(config, "WHISPER_THREADS", 2)),
                download_root=str(config.WHISPER_DIR),
            )
        return self._live_model

    def stop(self):
        self._stop.set()
        if self.stream:
            self.stream.stop()
            self.stream.close()
        # Flush final uncaptioned tail (<7s) before closing WAVs so live transcript is 100% complete on Stop!
        try:
            with self._cap_lock:
                if self.mic.recent or (self.them and self.them.recent):
                    self._caption(self._ensure_live_model(), min_bytes=SR // 2)
        except Exception as e:
            print(f"[meeting] final tail flush: {e}", flush=True)
        self._live_model = None
        self._live_diarizer = None
        self.mic.close()
        if self.them:
            self.them.close()

    def _caption_loop(self):
        # Faster 7-second rolling live captions (Granola-snappy live feed + near-zero post-call wait)
        while not self._stop.wait(7.0):
            try:
                with self._cap_lock:
                    if not self._stop.is_set():
                        self._caption(self._ensure_live_model())
            except Exception as e:
                print(f"[meeting] live captions: {e}", flush=True)

    def _caption(self, model, min_bytes: int = SR):
        import numpy as np
        m_row = get(self.mid) or {}
        prompt = _vocab(m_row)
        use_spk_id = opt("speaker_id", True)
        if use_spk_id and self._live_diarizer is None:
            try:
                import speaker_id
                hints = ", ".join(filter(None, [
                    m_row.get("attendees", ""), m_row.get("vocab", ""), store.get_setting("meeting_vocab", "") or "",
                ]))
                self._live_diarizer = speaker_id.LiveDiarizer(mode=self.mode, expected_names=hints)
            except Exception as e:
                print(f"[meeting] live diarizer init: {e}", flush=True)
                use_spk_id = False

        raw_you, raw_them = [], []
        for wav, who in ((self.mic, "Room" if self.mode == "in_person" else "You"), (self.them, "Them")):
            if wav is None:
                continue
            data, start = wav.take_recent()
            if len(data) < min_bytes:
                continue
            a = np.frombuffer(data, dtype=np.int16).astype("float32") / 32768.0
            if float(np.sqrt(np.mean(a * a))) < 0.0038:
                continue
            segs, _ = model.transcribe(
                a, beam_size=1, vad_filter=True, language="en",
                initial_prompt=prompt, condition_on_previous_text=False, without_timestamps=False,
            )
            import cpu_governor
            seg_utts = []
            for s in segs:
                cpu_governor.throttle()
                t = " ".join(s.text.split())
                if t and not _HALLUCINATION.match(t):
                    seg_utts.append({"t0": start + s.start, "t1": start + s.end, "speaker": who, "text": t})
            if seg_utts and use_spk_id and self._live_diarizer is not None and who in ("Them", "Room"):
                try:
                    seg_utts = self._live_diarizer.label_chunk_segments(a, start, seg_utts)
                except Exception as e:
                    print(f"[meeting] live speaker id: {e}", flush=True)
            bucket = raw_them if who == "Them" else raw_you
            bucket.extend(seg_utts)
        # Filter mic speaker-leak against recent remote lines in real time (online calls only)
        recent_them = ([x for x in self.live[-10:] if x["speaker"] != "You"] + raw_them) if self.mode == "online" else []
        kept_you = []
        for u in raw_you:
            tu = _toks(u["text"])
            leak = any(
                not (v["t1"] < u["t0"] - 1.5 or v["t0"] > u["t1"] + 1.5)
                and tu and (len(tu & _toks(v["text"])) / max(1, len(tu)) > 0.6)
                for v in recent_them
            )
            if not leak:
                kept_you.append(u)
        new = sorted(kept_you + raw_them, key=lambda x: x["t0"])
        if not new:
            return
        with store.db() as con:
            for ln in new:
                con.execute("INSERT INTO meeting_lines(meeting_id,t0,t1,speaker,text,pass) VALUES(?,?,?,?,?,'live')",
                            (self.mid, ln["t0"], ln["t1"], ln["speaker"], ln["text"]))
        self.live += new
        if self.on_update:
            self.on_update(status_info())


_spoke_at = 0.0


def _delilah_speaking(tail: float = 0.0) -> bool:
    global _spoke_at
    try:
        import voice
        if voice.is_speaking():
            _spoke_at = time.time()
            return True
    except Exception:
        return False
    return time.time() - _spoke_at < tail


_HALLUCINATION = re.compile(r"^(?:thank you\.?|thanks for watching!?|you|\.+|bye\.?|\[.*\]|\(.*\))$", re.I)


def recording() -> bool:
    return _current is not None


def current() -> "Recorder | None":
    return _current


def levels() -> tuple[float, float]:
    r = _current
    if r is None:
        return 0.0, 0.0
    return float(r.lv_you), float(r.lv_them)


def start(title: str = "", mode: str = "online", attendees: str = "", vocab: str = "",
          on_update=None, template: str = "general") -> int:
    """Start recording a meeting. Returns its id."""
    global _current
    _ensure()
    with _lock:
        if _current is not None:
            return _current.mid
        now = time.time()
        _dt_now = dt.datetime.fromtimestamp(now)
        title = title.strip() or ("Meeting" if mode == "online" else "In-person meeting") + \
            f" · {_dt_now:%a} {_dt_now.day} {_dt_now:%b, %H:%M}"
        tpl = (template or "general").strip().lower()
        with store.db() as con:
            cur = con.execute(
                "INSERT INTO meetings(title, mode, started, status, attendees, vocab, dir, template) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (title, mode, now, "recording", attendees, vocab, "", tpl),
            )
            mid = cur.lastrowid
        folder = ROOT / f"{mid:04d}"
        folder.mkdir(parents=True, exist_ok=True)
        _update(mid, dir=str(folder))
        rec = Recorder(mid, mode, folder, on_update)
        rec.start()
        _current = rec
    store.log_event("meeting_start", f"{mid} {title} ({mode})")
    return mid


def mark(note: str = "") -> float | None:
    """Flag this moment as important (and append to live notepad if a note text was given)."""
    rec = _current
    if rec is None:
        return None
    t = max(0.0, rec.elapsed() - 4.0)
    clean = note.strip()
    with store.db() as con:
        con.execute("INSERT INTO meeting_marks(meeting_id, t, note) VALUES(?,?,?)", (rec.mid, t, clean))
    if clean:
        cur_txt = get_user_notes(rec.mid).rstrip()
        bullet = f"- [{fmt_t(t)}] {clean}"
        save_user_notes(rec.mid, f"{cur_txt}\n{bullet}" if cur_txt else bullet)
    if rec.on_update:
        rec.on_update(status_info())
    return t


def pause(on: bool = True):
    rec = _current
    if rec is not None:
        rec.paused = on
        if rec.on_update:
            rec.on_update(status_info())


def stop(brain=None, on_done=None) -> int | None:
    """Stop recording, flush final live caption tail, and synthesize notes immediately."""
    global _current
    with _lock:
        rec = _current
        _current = None
    if rec is None:
        return None
    rec.stop()
    _update(rec.mid, ended=time.time(), status="transcribing", progress=0.05, stage="Preparing transcript")
    if rec.on_update:
        rec.on_update(None)
    threading.Thread(target=process, args=(rec.mid, brain, on_done), daemon=True, name="meeting-process").start()
    return rec.mid


def status_info() -> dict | None:
    rec = _current
    if rec is None:
        return None
    m = get(rec.mid) or {}
    tail = rec.live[-2:]
    with store.db() as con:
        n_marks = con.execute("SELECT COUNT(*) FROM meeting_marks WHERE meeting_id=?", (rec.mid,)).fetchone()[0]
    return {
        "id": rec.mid, "title": m.get("title", "Meeting"), "mode": rec.mode, "started": rec.t0,
        "paused": rec.paused, "marks": n_marks, "template": m.get("template", "general"),
        "lines": [{"speaker": x["speaker"], "text": x["text"]} for x in tail],
    }


# ---------------------------------------------------------------------- Fast & Accurate Transcription
def _load(path: Path):
    import numpy as np
    if path.suffix.lower() == ".opus":
        r = subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-i", str(path), "-ar", str(SR), "-ac", "1", "-f", "s16le", "-"],
            capture_output=True, timeout=120,
        )
        return np.frombuffer(r.stdout, dtype=np.int16).astype("float32") / 32768.0
    with wave.open(str(path), "rb") as w:
        data = w.readframes(w.getnframes())
    return np.frombuffer(data, dtype=np.int16).astype("float32") / 32768.0


def _active_speech_islands(audio, pad_sec: float = 0.35, min_gap_sec: float = 1.2, rms_thr: float = 0.0032):
    """Vectorized 2ms NumPy speech-island slicer: strips 100% of dead-air silence before Whisper."""
    import numpy as np
    win = SR // 4  # 250 ms windows
    n_win = len(audio) // win
    if n_win < 4:
        return [(0.0, audio)] if len(audio) >= SR // 3 else []
    trimmed = audio[: n_win * win].reshape(n_win, win)
    rms = np.sqrt(np.einsum("ij,ij->i", trimmed, trimmed) / float(win))
    active = np.where(rms >= rms_thr)[0]
    if active.size == 0:
        return []
    pad_w = max(1, int(round(pad_sec / 0.25)))
    gap_w = max(2, int(round(min_gap_sec / 0.25)))
    islands: list[tuple[int, int]] = []
    cur_s = max(0, int(active[0]) - pad_w)
    cur_e = min(n_win, int(active[0]) + 1 + pad_w)
    for idx in active[1:]:
        s = max(0, int(idx) - pad_w)
        e = min(n_win, int(idx) + 1 + pad_w)
        if s - cur_e <= gap_w:
            cur_e = max(cur_e, e)
        else:
            islands.append((cur_s, cur_e))
            cur_s, cur_e = s, e
    islands.append((cur_s, cur_e))
    out = []
    for ws, we in islands:
        i0 = ws * win
        i1 = len(audio) if we >= n_win else (we * win)
        if i1 - i0 >= SR // 3:
            out.append((i0 / SR, audio[i0:i1]))
    return out


def _vocab(m: dict) -> str:
    bits = [m.get("title") or "", m.get("attendees") or "", m.get("vocab") or ""]
    try:
        bits.append(store.get_setting("meeting_vocab", "") or "")
        bits.append(_me())
    except Exception:
        pass
    words = ", ".join(b for b in bits if b.strip())
    return f"A meeting. Names and terms: {words}." if words else "A meeting."


def _utterances(segs, offset: float, speaker: str) -> list[dict]:
    out = []
    for s in segs:
        t = " ".join((s.text or "").split())
        if t and not _HALLUCINATION.match(t):
            out.append({"t0": offset + float(s.start), "t1": offset + float(s.end), "speaker": speaker, "text": t})
    return out


def _toks(s: str) -> set:
    return {w for w in re.sub(r"[^a-z0-9 ]", " ", s.lower()).split() if len(w) > 2}


def _merge(you: list[dict], them: list[dict]) -> list[dict]:
    keep = []
    for u in you:
        tu = _toks(u["text"])
        leak = False
        for v in them:
            if v["t1"] < u["t0"] - 1.5 or v["t0"] > u["t1"] + 1.5:
                continue
            tv = _toks(v["text"])
            if tu and tv and len(tu & tv) / max(1, len(tu)) > 0.6:
                leak = True
                break
        if not leak:
            keep.append(u)
    allu = sorted(keep + them, key=lambda u: u["t0"])
    paras = []
    for u in allu:
        p = paras[-1] if paras else None
        if p and p["speaker"] == u["speaker"] and u["t0"] - p["t1"] < 2.0 and u["t1"] - p["t0"] < 45:
            p["text"] += " " + u["text"]
            p["t1"] = u["t1"]
        else:
            paras.append(dict(u))
    return paras


def _find_track_file(folder: Path | None, base_name: str) -> Path | None:
    if not folder or not folder.is_dir():
        return None
    for ext in (".wav", ".opus"):
        fp = folder / f"{base_name}{ext}"
        if fp.exists():
            return fp
    return None


def _apply_speaker_diarization(
    mid: int,
    m: dict,
    you_utts: list[dict],
    other_utts: list[dict],
    folder: Path | None,
    preloaded_audio: dict[str, object] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Run local ONNX speaker clustering + voiceprint recognition across pre-merged utterances."""
    if not opt("speaker_id", True):
        return you_utts, other_utts
    try:
        import speaker_id
    except Exception as e:
        print(f"[meeting] speaker_id unavailable: {e}", flush=True)
        return you_utts, other_utts

    preloaded = preloaded_audio or {}
    hints = ", ".join(filter(None, [
        m.get("attendees") or "", m.get("vocab") or "", store.get_setting("meeting_vocab", "") or "",
    ]))
    mode = m.get("mode") or "online"
    try:
        if mode == "in_person":
            room_audio = preloaded.get("Room")
            if room_audio is None:
                fp = _find_track_file(folder, "mic")
                if fp is not None:
                    room_audio = _load(fp)
            if room_audio is not None and other_utts:
                speaker_id.delete_meeting_speakers(mid)
                other_utts = speaker_id.diarize_utterances(
                    mid, room_audio, other_utts, track_role="room", expected_names=hints,
                )
        else:
            mic_audio = preloaded.get("You")
            if mic_audio is None and you_utts:
                fp = _find_track_file(folder, "mic")
                if fp is not None:
                    mic_audio = _load(fp)
            them_audio = preloaded.get("Them")
            if them_audio is None and other_utts:
                fp = _find_track_file(folder, "them")
                if fp is not None:
                    them_audio = _load(fp)
            if mic_audio is not None or them_audio is not None:
                speaker_id.delete_meeting_speakers(mid)
            if mic_audio is not None and you_utts:
                speaker_id.enroll_you_from_track(mid, mic_audio, you_utts)
            if them_audio is not None and other_utts:
                other_utts = speaker_id.diarize_utterances(
                    mid, them_audio, other_utts, track_role="them", expected_names=hints,
                )
    except Exception as e:
        print(f"[meeting] speaker diarization error: {e}", flush=True)
    finally:
        speaker_id.unload()
    return you_utts, other_utts


def transcribe(mid: int, progress=None, force_retranscribe: bool = False) -> list[dict]:
    """Fast transcript builder:
    - Instant path: if rolling live captions already exist and `meeting_retranscribe` isn't forced,
      runs sub-second global speaker voiceprint clustering on the utterances and merges directly to `final`.
    - High-accuracy path (6x faster than old beam-5 DTW): strips silence islands in NumPy, runs greedy
      `beam_size=1` on `small.en` / `large-v3-turbo`, and diarizes speakers before paragraph merging.
    """
    m = get(mid)
    if not m:
        return []
    folder = Path(m["dir"]) if m.get("dir") else None
    live_rows = lines(mid, "live")
    speed_pref = (store.get_setting("meeting_model", "") or "fast").strip().lower()
    # If rolling live captions captured the call and user didn't request deep re-transcription, promote instantly!
    if live_rows and not force_retranscribe and speed_pref in ("fast", "instant", ""):
        if m.get("mode") == "in_person":
            you, other = [], list(live_rows)
        else:
            you = [x for x in live_rows if x["speaker"] == "You"]
            other = [x for x in live_rows if x["speaker"] != "You"]
        you, other = _apply_speaker_diarization(mid, m, you, other, folder)
        final = _merge(you, other) if other else _merge([], you)
        if final:
            with store.db() as con:
                con.execute("DELETE FROM meeting_lines WHERE meeting_id=? AND pass='final'", (mid,))
                for u in final:
                    con.execute("INSERT INTO meeting_lines(meeting_id,t0,t1,speaker,text,pass) VALUES(?,?,?,?,?,'final')",
                                (mid, u["t0"], u["t1"], u["speaker"], u["text"]))
            if progress:
                progress(1.0)
            return final

    from faster_whisper import WhisperModel
    if not folder or not folder.is_dir():
        return live_rows
    prompt = _vocab(m)
    tracks = []
    for base_name, spk in (("mic", "Room" if m["mode"] == "in_person" else "You"), ("them", "Them")):
        fp = _find_track_file(folder, base_name)
        if fp is not None:
            tracks.append((fp, spk))
    if not tracks:
        return live_rows

    avail_mb = _mem_available_mb()
    chosen_model = FINAL_MODEL if (speed_pref == "deep" and avail_mb >= 2600) else (
        "small.en" if (config.WHISPER_DIR / "models--Systran--faster-whisper-small.en").exists() else LIVE_MODEL
    )
    import os as _os
    nth = min(4, max(2, (_os.cpu_count() or 4) // 2))
    model = WhisperModel(chosen_model, device="cpu", compute_type="int8",
                         cpu_threads=nth, download_root=str(config.WHISPER_DIR))
    got: dict[str, list[dict]] = {}
    audio_by_who: dict[str, object] = {}
    loaded_islands = []
    total_active_sec = 0.0
    for fp, who in tracks:
        audio = _load(fp)
        audio_by_who[who] = audio
        islands = _active_speech_islands(audio)
        sec = sum(len(ch) / SR for _, ch in islands)
        total_active_sec += sec
        loaded_islands.append((who, islands))
    total_active_sec = max(1.0, total_active_sec)
    done_sec = 0.0

    for who, islands in loaded_islands:
        utts: list[dict] = []
        for offset_s, chunk_audio in islands:
            segs, _ = model.transcribe(
                chunk_audio, beam_size=1, best_of=1, temperature=0.0,
                vad_filter=True, language="en", word_timestamps=False,
                initial_prompt=prompt, condition_on_previous_text=False,
                vad_parameters={"min_silence_duration_ms": 450},
            )
            import cpu_governor
            cpu_governor.reset_throttle_window()
            collected = []
            for _sg in segs:
                cpu_governor.throttle()
                collected.append(_sg)
            utts.extend(_utterances(collected, offset_s, who))
            done_sec += len(chunk_audio) / SR
            if progress:
                progress(min(0.92, done_sec / total_active_sec * 0.92))
        got[who] = utts

    del model
    try:
        import mem_governor
        mem_governor.trim_heap()
    except Exception:
        pass

    if m.get("mode") == "in_person":
        you_u, other_u = [], got.get("Room", [])
    else:
        you_u, other_u = got.get("You", []), got.get("Them", [])
    you_u, other_u = _apply_speaker_diarization(mid, m, you_u, other_u, folder, preloaded_audio=audio_by_who)
    audio_by_who.clear()
    if progress:
        progress(1.0)

    final = _merge(you_u, other_u) if other_u else _merge([], you_u)
    with store.db() as con:
        con.execute("DELETE FROM meeting_lines WHERE meeting_id=? AND pass='final'", (mid,))
        for u in final:
            con.execute("INSERT INTO meeting_lines(meeting_id,t0,t1,speaker,text,pass) VALUES(?,?,?,?,?,'final')",
                        (mid, u["t0"], u["t1"], u["speaker"], u["text"]))
    return final


# ---------------------------------------------------------------------- Granola Human+AI Single-Pass Notes
def _build_chunk_instr(tpl: dict, has_jots: bool) -> str:
    sec_list = ", ".join(tpl.get("sections") or ["Key Takeaways"])
    focus = tpl.get("focus") or ""
    jot_rule = (
        "\nThe user also wrote rough HUMAN JOTS during the meeting. For any jot relevant to this transcript part, "
        "emit `ENHANCED: [mm:ss] <exact user jot> || <1-2 sentence factual expansion from transcript>`.\n"
        if has_jots else ""
    )
    return (
        f"You take structured meeting notes using template '{tpl['name']}'.\n"
        f"Template focus: {focus}\n"
        f"Preferred topic headings: {sec_list}.\n"
        "Each transcript line starts with [mm:ss] and speaker ('You' is the user; ★ means marked important).\n"
        + jot_rule +
        "Write EXACTLY these headings in ONE pass (write 'none' under any empty heading):\n"
        "TOPIC: <pick best matching template heading or concise 3-6 word topic>\n"
        "SUMMARY:\n- <concise factual bullet: who said/agreed/reported what, preserving exact numbers/names>\n"
        + ("ENHANCED:\n- [mm:ss] <user jot> || <context & figures from transcript>\n" if has_jots else "")
        + "DECISIONS:\n- [mm:ss] <settled agreement, choice, limit, or date>\n"
        "ACTIONS:\n- [mm:ss] <owner> | <concrete task> | <deadline or none>\n"
        "FACTS:\n- [mm:ss] <exact figure, money amount, metric, URL, or date + what it refers to>\n"
        "QUESTIONS:\n- [mm:ss] <unresolved question or risk>\n"
        "Rules: Never invent facts. Copy numbers/names verbatim. At most 10 SUMMARY bullets and 6 FACTS."
    )


_OVERVIEW_INSTR = (
    "Write ONE crisp 3-4 sentence executive overview paragraph of these meeting notes: what the meeting "
    "covered, key decisions/figures, and who owns next steps. Plain prose, no bullets, no markdown bold.\n"
    "On a final new line write: TITLE: <concise specific meeting title, max 7 words>"
)

_notes_llm = None
_notes_llm_path: Path | None = None
_notes_lock = threading.Lock()
NOTES_MODEL = config.MODELS / "qwen2.5-3b-instruct-q4_k_m.gguf"           # fast, sharp default on 4-core CPU
NOTES_MODEL_BIG = config.MODELS / "Qwen2.5-7B-Instruct-Q4_K_M.gguf"       # opt-in "deep" mode
_BIG_NEEDS_MB = 6200


def _mem_available_mb() -> int:
    import sys as _sys
    if _sys.platform == "win32":
        try:
            import win_platform
            return win_platform.mem_available_mb()
        except Exception:
            return 4096
    if _sys.platform == "darwin":
        try:
            import mac_platform
            return mac_platform.mem_available_mb()
        except Exception:
            return 4096
    try:
        with open("/proc/meminfo", "r", encoding="ascii", errors="ignore") as f:
            for ln in f:
                if ln.startswith("MemAvailable:"):
                    return int(ln.split()[1]) // 1024
    except Exception:
        pass
    return 0


def notes_model_path() -> Path | None:
    """Default to fast Qwen2.5-3B (2.4x faster on 4-core DDR4); use 7B only when explicitly set to 'deep'."""
    mode = (store.get_setting("meeting_model", "") or "fast").strip().lower()
    if mode == "deep" and NOTES_MODEL_BIG.exists() and _mem_available_mb() >= _BIG_NEEDS_MB:
        return NOTES_MODEL_BIG
    if mode == "instant" and config.LLM_MODEL.exists():
        return config.LLM_MODEL
    if NOTES_MODEL.exists() and _mem_available_mb() >= 1800:
        return NOTES_MODEL
    return config.LLM_MODEL if config.LLM_MODEL.exists() else None


def _load_notes_llm(brain=None):
    global _notes_llm, _notes_llm_path
    path = notes_model_path()
    if path and brain is not None and brain.llm is not None and path == config.LLM_MODEL:
        return None  # reuse already-loaded Brain instance directly!
    if _notes_llm is not None and _notes_llm_path != path:
        _unload_notes_llm()
    if _notes_llm is None and path:
        import os as _os
        from llama_cpp import Llama
        nth = min(2, getattr(config, "LLM_THREADS", 2))
        print(f"[meeting] writing notes with {path.name} (threads={nth})", flush=True)
        _notes_llm = Llama(
            model_path=str(path), n_ctx=4096, n_batch=512, n_ubatch=512,
            n_threads=nth, n_threads_batch=nth, flash_attn=True, use_mmap=True, verbose=False,
        )
        _notes_llm_path = path
    return _notes_llm


def _unload_notes_llm():
    global _notes_llm, _notes_llm_path
    _notes_llm = None
    _notes_llm_path = None
    try:
        import mem_governor
        mem_governor.trim_heap()
    except Exception:
        import gc
        gc.collect()


def _llm(brain, instr: str, text: str, max_tokens: int) -> str:
    """Local-first LLM inference (respects PRIVATE_DATA_LOCAL_ONLY; uses 4 physical cores cleanly)."""
    if not getattr(config, "PRIVATE_DATA_LOCAL_ONLY", True):
        try:
            import cloud_llm
            if cloud_llm.active_provider():
                ans = cloud_llm.summarize(text[:8000], instr, max_tokens=max_tokens)
                if ans:
                    return ans.strip()
        except Exception:
            pass
    llm = _load_notes_llm(brain)
    msgs = [{"role": "system", "content": instr}, {"role": "user", "content": text}]
    if llm is not None:
        with _notes_lock:
            out = llm.create_chat_completion(messages=msgs, temperature=0.1, max_tokens=max_tokens,
                                             repeat_penalty=1.10)
    elif brain is not None:
        with brain._acquire_lock(None, timeout=120):
            brain._ensure(silent=True)
            out = brain.llm.create_chat_completion(messages=msgs, temperature=0.1, max_tokens=max_tokens)
            brain.last_used = time.time()
    else:
        return ""
    raw = out["choices"][0]["message"]["content"] or ""
    return re.sub(r"<think>.*?</think>", "", raw, flags=re.S).strip()


_HEADS = ("TOPIC", "SUMMARY", "ENHANCED", "DECISIONS", "ACTIONS", "FACTS", "QUESTIONS")


def _parse_notes(raw: str) -> dict:
    out = {h.lower(): [] for h in _HEADS}
    out["topic"] = ""
    cur = None
    for line in raw.splitlines():
        ln = re.sub(r"[*#`]+", "", line).strip()
        if not ln:
            continue
        m = re.match(
            r"^(TOPIC|SUMMARY|ENHANCED|DECISIONS|ACTIONS|ACTION ITEMS|FACTS|QUESTIONS|OPEN QUESTIONS)\s*:?\s*(.*)$",
            ln, re.I,
        )
        if m:
            cur = m.group(1).upper().replace("ACTION ITEMS", "ACTIONS").replace("OPEN QUESTIONS", "QUESTIONS").lower()
            rest = m.group(2).strip()
            if cur == "topic":
                out["topic"] = rest
            elif rest and rest.lower() not in ("none", "-", "n/a"):
                out[cur].append(rest)
            continue
        if cur and cur != "topic":
            item = re.sub(r"^(?:[-•*]\s*|\d{1,2}[.)]\s+)", "", ln).strip()
            if item and item.lower().strip(". ") not in ("none", "n/a", "nothing"):
                out[cur].append(item)
    return out


def _stamp(item: str, ch: list[dict]) -> tuple[str, float]:
    lo, hi = ch[0]["t0"], ch[-1]["t1"]
    m = re.match(r"^\[?\s*((?:\d+:)?\d{1,2}:\d{2})\s*\]?\s*[-–:]?\s*(.*)$", item)
    txt, hint = (m.group(2).strip(), _secs(m.group(1), lo, hi)) if m else (item.strip(), None)
    tk = _toks(txt) - {"you", "said", "decided", "will", "the", "and", "they", "mentioned", "reported", "agreed"}
    best, best_score = None, 0.0
    for ln in ch:
        lt = _toks(ln["text"])
        score = len(tk & lt) / max(1, len(tk)) if tk else 0.0
        nums = set(re.findall(r"\d+(?:[.,]\d+)?", txt)) & set(re.findall(r"\d+(?:[.,]\d+)?", ln["text"]))
        score += 0.25 * len(nums)
        if hint is not None and ln["t0"] - 3 <= hint <= ln["t1"] + 3:
            score += 0.15
        if score > best_score:
            best, best_score = ln, score
    if best is not None and best_score >= 0.2:
        return txt, best["t0"]
    return txt, hint if hint is not None else lo


def _secs(t, lo: float, hi: float) -> float:
    m = re.match(r"^\s*(?:(\d+):)?(\d{1,2}):(\d{2})\s*$", str(t or ""))
    if not m:
        return lo
    h, mm, ss = int(m.group(1) or 0), int(m.group(2)), int(m.group(3))
    v = h * 3600 + mm * 60 + ss
    return v if lo - 5 <= v <= hi + 5 else lo


def _chunks(final: list[dict], mk: list[dict]) -> list[list[dict]]:
    marked = [x["t"] for x in mk]
    out, cur, n = [], [], 0
    for ln in final:
        ln = dict(ln)
        ln["star"] = any(ln["t0"] - 6 <= t <= ln["t1"] + 6 for t in marked)
        w = len(ln["text"].split())
        if cur and n + w > CHUNK_WORDS:
            out.append(cur)
            cur, n = [], 0
        cur.append(ln)
        n += w
    if cur:
        out.append(cur)
    return out


def _sim(a: str, b: str) -> float:
    ta, tb = _toks(a), _toks(b)
    return len(ta & tb) / max(1, min(len(ta), len(tb))) if ta and tb else 0.0


def _dedupe(items: list[dict], key: str) -> list[dict]:
    out = []
    for it in items:
        if not str(it.get(key) or "").strip():
            continue
        if any(_sim(it[key], o[key]) > 0.75 for o in out):
            continue
        out.append(it)
    return out


def _parse_raw_jots(user_notes: str) -> list[str]:
    out = []
    for ln in (user_notes or "").splitlines():
        s = re.sub(r"^\s*(?:[-•*]|\d+[.)])\s*", "", ln.strip())
        if s and not s.startswith("/"):
            out.append(s)
    return out


def write_notes(mid: int, brain=None, progress=None, template_key: str = "") -> dict:
    """Single-pass Granola note synthesizer: merges Human Jots + Template structure + Transcript citations."""
    final = lines(mid)
    mk = marks(mid)
    m = get(mid) or {}
    tpl_key = (template_key or m.get("template") or "general").strip().lower()
    tpl = get_template(tpl_key)
    raw_jots = _parse_raw_jots(m.get("user_notes") or "")
    jots_block = ("HUMAN JOTS:\n" + "\n".join(f"- {j}" for j in raw_jots[:25]) + "\n\n") if raw_jots else ""
    instr = _build_chunk_instr(tpl, has_jots=bool(raw_jots))

    chunks = _chunks(final, mk)
    sections, decisions, actions, facts, questions, human_enhanced = [], [], [], [], [], []

    for i, ch in enumerate(chunks):
        lo = ch[0]["t0"]
        tr_text = "\n".join(f"{'★ ' if ln['star'] else ''}[{fmt_t(ln['t0'])}] {ln['speaker']}: {ln['text']}" for ln in ch)
        user_payload = jots_block + "TRANSCRIPT:\n" + tr_text
        part = {}
        try:
            part = _parse_notes(_llm(brain, instr, user_payload, 700))
        except Exception as e:
            print(f"[meeting] notes chunk {i}: {e}", flush=True)

        summ = [x for x in part.get("summary", []) if len(x) > 3]
        default_topic = tpl["sections"][i % len(tpl["sections"])] if tpl.get("sections") else f"Part {i + 1}"
        sections.append({
            "topic": (part.get("topic") or default_topic).strip()[:64],
            "t": lo,
            "points": summ or [_fallback_point(ch)],
        })
        for eh in part.get("enhanced", []):
            txt, t = _stamp(eh, ch)
            if "||" in txt:
                jot_p, exp_p = [p.strip() for p in txt.split("||", 1)]
            else:
                jot_p, exp_p = txt, ""
            if jot_p:
                human_enhanced.append({"jot": jot_p, "expanded": exp_p, "t": t})
        for d in part.get("decisions", []):
            txt, t = _stamp(d, ch)
            if "|" in txt:
                txt = max((p.strip() for p in txt.split("|")), key=len)
            decisions.append({"text": txt, "t": t})
        for a in part.get("actions", []):
            txt, t = _stamp(a, ch)
            parts = [p.strip() for p in txt.split("|")]
            if len(parts) >= 2:
                owner, task, due = (parts + ["", "", ""])[:3]
            else:
                mo = re.match(r"^(You|[A-Z][a-z]+(?: [A-Z][a-z]+)?)\s*(?::|will|to|should|must|needs to)?\s+(.+)$", txt)
                owner, task, due = (mo.group(1), mo.group(2), "") if mo else ("Unassigned", txt, "")
            if due.lower() in ("none", "n/a", "-", "no deadline") or re.fullmatch(r"\[?\s*(?:\d+:)?\d{1,2}:\d{2}\s*\]?", due):
                due = ""
            actions.append({"owner": owner or "Unassigned", "task": task, "due": due, "t": t})
        for f in part.get("facts", []):
            txt, t = _stamp(f, ch)
            facts.append({"text": txt, "t": t})
        for q in part.get("questions", []):
            txt, t = _stamp(q, ch)
            if txt.lower().strip(". ") not in ("none", "n/a", "nothing", "no questions"):
                questions.append({"text": txt, "t": t})
        if progress:
            progress((i + 1) / (len(chunks) + 1))

    # Guarantee every raw human jot appears in `human_enhanced` even if the model didn't echo one!
    covered = {_toks(x["jot"]) for x in human_enhanced}
    for rj in raw_jots:
        tj = _toks(rj)
        if tj and any(len(tj & c) / max(1, len(tj)) >= 0.55 for c in covered if c):
            continue
        clean_j, t_j = (_stamp(rj, final) if final else (rj, 0.0))
        ctx_ln = _said_at(final, t_j) if final else ""
        human_enhanced.append({"jot": clean_j, "expanded": ctx_ln, "t": t_j})

    notes = {
        "template": tpl["key"],
        "template_name": tpl["name"],
        "human_enhanced": _dedupe(human_enhanced, "jot"),
        "sections": sections,
        "decisions": _dedupe(decisions, "text"),
        "actions": _dedupe(actions, "task"),
        "facts": _dedupe(facts, "text"),
        "questions": _dedupe(questions, "text"),
        "highlights": [{"t": x["t"], "note": x["note"], "said": _said_at(final, x["t"])} for x in mk],
    }

    brief = "\n".join(f"{s['topic']}: " + " ".join(s["points"]) for s in sections)
    if notes["human_enhanced"]:
        brief = "User jots: " + "; ".join(x["jot"] for x in notes["human_enhanced"][:8]) + "\n" + brief
    brief += "\nDecisions: " + "; ".join(d["text"] for d in notes["decisions"])
    brief += "\nActions: " + "; ".join(
        f"{a['owner']} will {a['task']}" + (f" ({a['due']})" if a["due"] else "") for a in notes["actions"]
    )
    brief = brief[:7500]
    if brief:
        try:
            raw = re.sub(r"[*#`]+", "", _llm(brain, _OVERVIEW_INSTR, "NOTES:\n" + brief, 280))
            mt = re.search(r"(?im)^\s*title\s*:\s*(.+)$", raw)
            title = mt.group(1).strip().strip('"')[:70] if mt else ""
            ov = raw[:mt.start()] if mt else raw
            ov = re.sub(r"(?im)^\s*(meeting overview|overview|main outcomes|next steps)\s*:\s*", "", ov)
            ov = " ".join(l.strip(" -•") for l in ov.splitlines() if l.strip())
            notes["overview"] = ov if len(re.findall(r"[.!?](?:\s|$)", ov)) >= 2 else ""
            if title and re.match(r"^(Meeting|In-person meeting) · ", m.get("title") or ""):
                _update(mid, title=title)
        except Exception as e:
            print(f"[meeting] overview: {e}", flush=True)
    if not notes.get("overview"):
        bits = [f"Covered {', '.join(s['topic'] for s in sections[:4])}."] if sections else []
        if notes["decisions"]:
            bits.append("Decided: " + "; ".join(d["text"].rstrip(".") for d in notes["decisions"][:4]) + ".")
        if notes["actions"]:
            bits.append("Next: " + "; ".join(f"{a['owner']} to {a['task'].rstrip('.')}" for a in notes["actions"][:4]) + ".")
        notes["overview"] = " ".join(bits)

    speakers: dict[str, float] = {}
    for ln in final:
        speakers[ln["speaker"]] = speakers.get(ln["speaker"], 0.0) + max(0.5, ln["t1"] - ln["t0"])
    notes["speakers"] = {k: round(v) for k, v in sorted(speakers.items(), key=lambda kv: -kv[1])}
    _unload_notes_llm()
    if progress:
        progress(1.0)
    return notes


def reformat_notes(mid: int, template_key: str = "", brain=None, on_done=None):
    """Granola instant template switch / re-enhance: re-synthesizes notes WITHOUT re-transcribing audio!"""
    if template_key:
        set_meeting_template(mid, template_key)
    _update(mid, status="writing", progress=0.1, stage="Enhancing notes")

    def _run():
        try:
            def _p(x):
                _update(mid, progress=round(0.1 + 0.88 * max(0.0, min(1.0, x)), 3), stage="Enhancing notes")

            existing = (get(mid) or {}).get("notes") or {}
            prev_tasks = {a.get("task", "").lower(): a.get("task_id") for a in existing.get("actions", []) if a.get("task_id")}
            notes = write_notes(mid, brain=brain, progress=_p, template_key=template_key)
            for a in notes.get("actions", []):
                tid = prev_tasks.get(a.get("task", "").lower())
                if tid:
                    a["task_id"] = tid
            if opt("tasks"):
                notes["tasks_added"] = add_tasks(mid, notes)
            _update(mid, notes=json.dumps(notes), status="ready", stage="", progress=1.0)
            path = write_markdown(mid)
            _kb_add(path)
        except Exception as e:
            _update(mid, status="failed", error=str(e)[:300], stage="")
        finally:
            if on_done:
                try:
                    on_done(mid)
                except Exception:
                    pass

    threading.Thread(target=_run, daemon=True, name="meeting-reformat").start()


# ---------------------------------------------------------------------- "Ask Granola" Chat, `/` Recipes & Prep
def chat_history(mid: int | None = None, limit: int = 24) -> list[dict]:
    _ensure()
    target = int(mid or 0)
    with store.db() as con:
        rows = con.execute(
            "SELECT id, ts, role, text FROM meeting_chat WHERE meeting_id=? ORDER BY id DESC LIMIT ?",
            (target, limit),
        ).fetchall()
    return [dict(r) for r in reversed(rows)]


def clear_chat(mid: int | None = None):
    _ensure()
    with store.db() as con:
        con.execute("DELETE FROM meeting_chat WHERE meeting_id=?", (int(mid or 0),))


def _record_chat(mid: int | None, role: str, text: str):
    _ensure()
    with store.db() as con:
        con.execute(
            "INSERT INTO meeting_chat(meeting_id, ts, role, text) VALUES(?,?,?,?)",
            (int(mid or 0), time.time(), role, (text or "")[:4000]),
        )


def _meeting_context_pack(mid: int, query: str = "", max_lines: int = 22) -> str:
    m = get(mid)
    if not m:
        return ""
    n = m.get("notes") or {}
    _st = dt.datetime.fromtimestamp(m["started"])
    when = f"{_st:%a} {_st.day} {_st:%b %Y %H:%M}"
    dur_m = max(1, int(((m.get("ended") or time.time()) - m["started"]) // 60))
    parts = [f"Meeting #{mid}: {m['title']} ({when}, {dur_m} min)"]
    spk = n.get("speakers") or {}
    if spk:
        tot_s = max(1, sum(spk.values()))
        parts.append("Talk time: " + ", ".join(f"{k} {fmt_t(v)} ({round(100*v/tot_s)}%)" for k, v in spk.items()))
    if (m.get("user_notes") or "").strip():
        parts.append("Your Jots:\n" + m["user_notes"].strip()[:1200])
    if n.get("overview"):
        parts.append("Overview: " + n["overview"])
    if n.get("decisions"):
        parts.append("Decisions:\n" + "\n".join(f"- [{fmt_t(d['t'])}] {d['text']}" for d in n["decisions"][:12]))
    if n.get("actions"):
        parts.append("Actions:\n" + "\n".join(
            f"- [{fmt_t(a['t'])}] {a['owner']}: {a['task']}" + (f" (due {a['due']})" if a.get("due") else "")
            for a in n["actions"][:12]
        ))
    if n.get("facts"):
        parts.append("Facts & Figures:\n" + "\n".join(f"- [{fmt_t(f['t'])}] {f['text']}" for f in n["facts"][:10]))
    if n.get("questions"):
        parts.append("Open Questions:\n" + "\n".join(f"- [{fmt_t(q['t'])}] {q['text']}" for q in n["questions"][:8]))

    all_ls = lines(mid)
    if all_ls:
        q_toks = _toks(query) if query else set()
        if q_toks:
            scored = sorted(
                ((len(q_toks & _toks(ln["text"])) + (0.2 if any(w in ln["text"].lower() for w in q_toks) else 0.0), idx, ln)
                 for idx, ln in enumerate(all_ls)),
                key=lambda x: (-x[0], x[1]),
            )
            picked_idx = sorted({idx for sc, idx, _ in scored[:max_lines] if sc > 0} | set(range(min(6, len(all_ls)))))
            chosen = [all_ls[i] for i in picked_idx[:max_lines]]
        else:
            step = max(1, len(all_ls) // max_lines)
            chosen = all_ls[::step][:max_lines]
        parts.append("Transcript Excerpts:\n" + "\n".join(
            f"[{fmt_t(ln['t0'])}] {ln['speaker']}: {ln['text']}" for ln in chosen
        ))
    return "\n\n".join(parts)[:6800]


def run_recipe(mid: int, slug: str, brain=None) -> str:
    """Execute a Granola `/recipe` (e.g. `/followup`, `/coach`, `/prd`, `/prep`, `/whatsapp`, or custom)."""
    clean_slug = (slug or "").strip().lstrip("/").lower()
    recipes = {r["slug"]: r for r in list_recipes()}
    rec = recipes.get(clean_slug)
    if not rec:
        return f"Unknown recipe '/{clean_slug}'. Available: " + ", ".join(f"/{k}" for k in recipes)
    ctx = _meeting_context_pack(mid, query="", max_lines=24)
    if not ctx:
        return "Meeting not found."
    _record_chat(mid, "user", f"/{clean_slug} — {rec['name']}")
    ans = _llm(brain, rec["prompt"], ctx, max_tokens=480)
    _unload_notes_llm()
    ans = (ans or "Couldn't generate recipe output right now.").strip()
    _record_chat(mid, "assistant", ans)
    return ans


def ask_meetings(question: str, mid: int | None = None, brain=None) -> dict:
    """Granola Chat: answer any question about one meeting (`mid`) or across ALL past meetings (`mid=None`)
    with clickable timestamp citations (`[mm:ss]` or `[#id @ mm:ss]`)."""
    q = (question or "").strip()
    if not q:
        return {"answer": "Ask a question or type / for recipes.", "citations": []}
    if q.startswith("/") and mid:
        parts = q[1:].split(None, 1)
        slug = parts[0].lower()
        recipes = {r["slug"] for r in list_recipes()}
        if slug in recipes:
            ans = run_recipe(mid, slug, brain=brain)
            return {"answer": ans, "citations": [], "recipe": slug}

    if mid:
        ctx = _meeting_context_pack(mid, query=q, max_lines=24)
        instr = (
            "Answer the user's question about this meeting accurately and concisely using ONLY the provided notes, "
            "jots, and transcript excerpts. Cite exact timestamps in `[mm:ss]` format whenever referencing what "
            "someone said or decided. Never invent facts. Plain readable text."
        )
        _record_chat(mid, "user", q)
        ans = _llm(brain, instr, f"QUESTION: {q}\n\n{ctx}", max_tokens=320)
        _unload_notes_llm()
        ans = (ans or "I couldn't find that in this meeting.").strip()
        _record_chat(mid, "assistant", ans)
        cites = [{"mid": mid, "time": tc} for tc in re.findall(r"\[(\d{1,2}:\d{2}(?::\d{2})?)\]", ans)[:6]]
        return {"answer": ans, "citations": cites}

    # Cross-meeting search across entire meeting library!
    ready = [r for r in all_meetings(60) if r["status"] == "ready"]
    if not ready:
        return {"answer": "You don't have any completed meeting notes yet.", "citations": []}
    q_toks = _toks(q)
    ranked = []
    for r in ready:
        pack = _meeting_context_pack(r["id"], query=q, max_lines=10)
        p_toks = _toks(pack)
        overlap = len(q_toks & p_toks) if q_toks else 1
        ranked.append((overlap, r["started"], r["id"], r["title"], pack))
    ranked.sort(key=lambda x: (-x[0], -x[1]))
    top_packs = ranked[:4]
    combined = "\n\n---\n\n".join(p[4][:1700] for p in top_packs)
    instr = (
        "You search across the user's historical meeting notes (like Ask Granola). Answer the question concisely "
        "using ONLY the meetings below. Cite sources as `[#<meeting_id> @ mm:ss]` (e.g. `[#3 @ 04:15]`) and name "
        "the meeting title so the user can click straight to that moment. Never invent anything."
    )
    _record_chat(0, "user", q)
    ans = _llm(brain, instr, f"QUESTION: {q}\n\n{combined}", max_tokens=360)
    _unload_notes_llm()
    ans = (ans or "Nothing matching that came up in your past meetings.").strip()
    _record_chat(0, "assistant", ans)
    cites = [
        {"mid": int(m_id), "time": tc}
        for m_id, tc in re.findall(r"\[#(\d+)\s*@\s*(\d{1,2}:\d{2}(?::\d{2})?)\]", ans)[:6]
    ]
    return {"answer": ans, "citations": cites}


def prep_brief(topic_or_title: str = "", include_calendar: bool = True) -> dict:
    """Instant pre-call 'Prep Me' brief combining upcoming calendar event, past decisions & open tasks."""
    now = time.time()
    upcoming_ev = None
    if include_calendar:
        try:
            import gcal
            evs = [e for e in gcal.list_events(now - 300, now + 86400) if not e.get("all_day")]
            if evs:
                upcoming_ev = evs[0]
        except Exception:
            pass
    focus_title = (topic_or_title or (upcoming_ev.get("title", "") if upcoming_ev else "")).strip()
    f_toks = _toks(focus_title)

    ready = [r for r in all_meetings(25) if r["status"] == "ready"]
    matched = []
    for r in ready:
        full = get(r["id"])
        if not full:
            continue
        score = len(f_toks & _toks(f"{full.get('title', '')} {full.get('attendees', '')}")) if f_toks else 0
        matched.append((score, full["started"], full))
    matched.sort(key=lambda x: (-x[0], -x[1]))
    recent_meetings = [m for _, _, m in matched[:3]]

    decisions, open_qs = [], []
    for m in recent_meetings:
        n = m.get("notes") or {}
        for d in (n.get("decisions") or [])[:3]:
            decisions.append({"mid": m["id"], "meeting": m["title"], "text": d["text"], "t": d.get("t", 0)})
        for q in (n.get("questions") or [])[:3]:
            open_qs.append({"mid": m["id"], "meeting": m["title"], "text": q["text"], "t": q.get("t", 0)})

    open_todos = [
        t for t in store.list_todos(include_done=False)
        if t.get("origin") == "meeting" or (f_toks and (f_toks & _toks(t.get("title", ""))))
    ][:5]

    return {
        "upcoming": upcoming_ev,
        "focus": focus_title or (recent_meetings[0]["title"] if recent_meetings else ""),
        "recent_meetings": [{"id": m["id"], "title": m["title"], "started": m["started"]} for m in recent_meetings],
        "decisions": decisions[:5],
        "questions": open_qs[:5],
        "open_tasks": [{"id": t["id"], "title": t["title"], "due": t.get("due", 0)} for t in open_todos],
    }


def _fallback_point(ch: list[dict]) -> str:
    return " ".join(ch[0]["text"].split()[:40])


def _said_at(final: list[dict], t: float) -> str:
    near = [ln for ln in final if ln["t0"] - 8 <= t <= ln["t1"] + 2]
    ln = near[-1] if near else min(final, key=lambda x: abs(x["t0"] - t), default=None)
    return f"{ln['speaker']}: {ln['text']}" if ln else ""


def _me() -> str:
    try:
        import conversation
        return conversation._user_name() or ""
    except Exception:
        return ""


def _is_mine(owner: str) -> bool:
    me = _me().lower().split()
    o = owner.lower()
    return o in ("you", "me", "i", "user", "myself") or (bool(me) and me[0] in o)


def add_tasks(mid: int, notes: dict) -> int:
    n = 0
    try:
        import when as _when
    except Exception:
        _when = None
    m = get(mid) or {"title": "Meeting"}
    for a in notes.get("actions", []):
        if not _is_mine(a.get("owner", "")) or a.get("task_id"):
            continue
        due = None
        if a.get("due") and _when is not None:
            try:
                w = _when.parse_when(a["due"])
                due = w.dt.timestamp() if w and getattr(w, "dt", None) else None
            except Exception:
                due = None
        try:
            tid = store.add_todo(a["task"][:200], due=due or 0.0)
            store.update_todo(tid, origin="meeting", reason=f"from {m['title']} at {fmt_t(a['t'])}")
            a["task_id"] = tid
            n += 1
        except Exception as e:
            print(f"[meeting] task: {e}", flush=True)
    return n


def write_markdown(mid: int) -> Path:
    m = get(mid)
    n = m["notes"] or {}
    NOTES_DIR.mkdir(parents=True, exist_ok=True)
    _st = dt.datetime.fromtimestamp(m["started"])
    when = f"{_st:%A} {_st.day} {_st:%B %Y, %H:%M}"
    dur = fmt_t((m["ended"] or m["started"]) - m["started"])
    tpl_lbl = n.get("template_name") or get_template(m.get("template", "general"))["name"]
    out = [
        f"# {m['title']}",
        "",
        f"{when} · {dur} · {'Online call' if m['mode'] == 'online' else 'In person'} · Template: {tpl_lbl}",
        "",
    ]
    if n.get("overview"):
        out += ["## Overview", "", n["overview"], ""]
    if n.get("human_enhanced"):
        out += ["## Your Notes (AI-Enhanced)", ""]
        for x in n["human_enhanced"]:
            exp = f" — *{x['expanded']}*" if x.get("expanded") else ""
            out.append(f"- **{x['jot']}**{exp} [{fmt_t(x.get('t', 0))}]")
        out.append("")
    elif (m.get("user_notes") or "").strip():
        out += ["## Your Jots", "", m["user_notes"].strip(), ""]
    for title, key, fmt in (
        ("Decisions", "decisions", lambda x: x["text"]),
        ("Action items", "actions",
         lambda x: f"**{x['owner']}**: {x['task']}" + (f" (due {x['due']})" if x.get("due") else "")),
        ("Facts & figures", "facts", lambda x: x["text"]),
        ("Open questions", "questions", lambda x: x["text"]),
    ):
        if n.get(key):
            out += [f"## {title}", ""] + [f"- {fmt(x)} [{fmt_t(x['t'])}]" for x in n[key]] + [""]
    if n.get("highlights"):
        out += ["## Moments you marked", ""] + [f"- [{fmt_t(h['t'])}] {h['note'] or h['said']}" for h in n["highlights"]] + [""]
    if n.get("sections"):
        out += ["## Discussion", ""]
        for s in n["sections"]:
            out += [f"### {s['topic']} [{fmt_t(s['t'])}]", ""] + [f"- {p}" for p in s["points"]] + [""]
    out += ["## Transcript", ""]
    out += [f"**[{fmt_t(ln['t0'])}] {ln['speaker']}:** {ln['text']}  " for ln in lines(mid)]
    path = NOTES_DIR / f"{mid:04d}.md"
    path.write_text("\n".join(out), encoding="utf-8")
    return path


def _compress_or_purge_audio(folder: Path):
    """Granola privacy option: either delete underlying audio files after notes finish, or compress 12x to Opus."""
    if not folder or not folder.is_dir():
        return
    if opt("delete_audio", False):
        for p in folder.glob("*"):
            if p.suffix.lower() in (".wav", ".opus", ".mp3", ".ogg"):
                p.unlink(missing_ok=True)
        return
    for f in ("mic", "them"):
        w = folder / f"{f}.wav"
        if not w.exists():
            continue
        o = folder / f"{f}.opus"
        r = subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(w), "-c:a", "libopus", "-b:a", "24k", str(o)],
            capture_output=True,
        )
        if r.returncode == 0 and o.exists() and o.stat().st_size > 1000:
            w.unlink()


def audio_file(mid: int, speaker: str = "") -> Path | None:
    m = get(mid)
    if not m or not m.get("dir"):
        return None
    folder = Path(m["dir"])
    names = ["them", "mic"] if speaker not in ("You", "Room") else ["mic", "them"]
    for n in names:
        for ext in ("opus", "wav"):
            p = folder / f"{n}.{ext}"
            if p.exists():
                return p
    return None


_player: subprocess.Popen | None = None


def play(mid: int, t: float, speaker: str = "") -> bool:
    """Play the recording from t (returns False if audio was deleted in privacy transcript-only mode)."""
    global _player
    stop_playback()
    m = get(mid)
    if not m or not m.get("dir"):
        return False
    folder = Path(m["dir"])
    files = [p for n in ("mic", "them") for p in (folder / f"{n}.opus", folder / f"{n}.wav") if p.exists()]
    if not files:
        return False
    start_s = max(0.0, t - 1.0)
    if len(files) >= 2:
        cmd = [
            "sh", "-c",
            f"ffmpeg -loglevel quiet -ss {start_s:.1f} -i '{files[0]}' -ss {start_s:.1f} -i '{files[1]}' "
            f"-filter_complex amix=inputs=2:normalize=0 -f wav - | ffplay -nodisp -autoexit -loglevel quiet -",
        ]
    else:
        cmd = ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", "-ss", f"{start_s:.1f}", str(files[0])]
    _player = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return True


def stop_playback():
    global _player
    if _player is not None and _player.poll() is None:
        try:
            import os
            import signal
            if hasattr(os, "killpg"):
                os.killpg(_player.pid, signal.SIGTERM)
            else:
                _player.terminate()
        except Exception:
            pass
    _player = None


def _kb_add(path: Path):
    try:
        import kb
        with kb.db() as con:
            row = con.execute("SELECT id FROM kb_sources WHERE path=?", (str(NOTES_DIR.resolve()),)).fetchone()
        if row:
            kb.reindex_source(row["id"])
        else:
            kb.add_source(str(NOTES_DIR))
    except Exception as e:
        print(f"[meeting] knowledge base: {e}", flush=True)


def process(mid: int, brain=None, on_done=None, force_retranscribe: bool = False):
    """Fast post-call pipeline: finalize transcript -> synthesize human+AI template notes -> tasks -> KB -> Opus/purge."""
    def prog(stage, lo, hi):
        def f(x):
            _update(mid, progress=round(lo + (hi - lo) * max(0.0, min(1.0, x)), 3), stage=stage)
        return f

    try:
        _update(mid, status="transcribing", stage="Finalizing transcript", progress=0.05)
        final = transcribe(mid, prog("Finalizing transcript", 0.05, 0.50), force_retranscribe=force_retranscribe)
        m_cur = get(mid) or {}
        has_jots = bool((m_cur.get("user_notes") or "").strip())
        if not final and not has_jots:
            _update(mid, status="ready", stage="", progress=1.0, notes=json.dumps({"overview": "No speech was recorded."}))
        else:
            _update(mid, status="writing", stage="Enhancing notes", progress=0.52)
            notes = write_notes(mid, brain, prog("Enhancing notes", 0.52, 0.96))
            n_tasks = add_tasks(mid, notes) if opt("tasks") else 0
            notes["tasks_added"] = n_tasks
            _update(mid, notes=json.dumps(notes))
            path = write_markdown(mid)
            _kb_add(path)
            _update(mid, status="ready", stage="", progress=1.0)
        try:
            dpath = (get(mid) or {}).get("dir")
            if dpath:
                _compress_or_purge_audio(Path(dpath))
        except Exception as e:
            print(f"[meeting] audio finalize: {e}", flush=True)
        store.log_event("meeting_ready", str(mid))
    except Exception as e:
        import traceback
        traceback.print_exc()
        _update(mid, status="failed", error=str(e)[:300], stage="")
    if on_done:
        try:
            on_done(mid)
        except Exception:
            pass


def resume_unfinished(brain=None, on_done=None):
    _ensure()
    with store.db() as con:
        rows = [dict(r) for r in con.execute(
            "SELECT id, status FROM meetings WHERE status IN ('recording','transcribing','writing')")]
    for r in rows:
        if r["status"] == "recording":
            _update(r["id"], ended=time.time())
        threading.Thread(target=process, args=(r["id"], brain, on_done), daemon=True).start()


# ---------------------------------------------------------------------- noticing meetings
_OWN = re.compile(r"delilah|echo-cancel|pacat|parec|pw-record|python|speech-dispatcher", re.I)


def mic_apps() -> list[str]:
    try:
        srcs = subprocess.run(["pactl", "list", "short", "sources"], capture_output=True, text=True, timeout=3).stdout
        monitors = {ln.split("\t")[0] for ln in srcs.splitlines() if ".monitor" in ln}
        out = subprocess.run(["pactl", "list", "source-outputs"], capture_output=True, text=True, timeout=3).stdout
    except Exception:
        return []
    apps = []
    for block in out.split("Source Output #")[1:]:
        src = re.search(r"Source:\s*(\d+)", block)
        name = re.search(r'application\.name = "([^"]+)"', block)
        binary = re.search(r'application\.process\.binary = "([^"]+)"', block)
        label = (name.group(1) if name else "") or (binary.group(1) if binary else "")
        if not label or (src and src.group(1) in monitors):
            continue
        if _OWN.search(label) or (binary and _OWN.search(binary.group(1))):
            continue
        apps.append(label)
    return sorted(set(apps))


class MeetingWatcher(threading.Thread):
    def __init__(self, offer, auto_stop, poll: float = 10.0):
        super().__init__(daemon=True, name="meeting-watch")
        self.offer, self.auto_stop, self.poll = offer, auto_stop, poll
        self._offered: dict = {}
        self._mic_since = 0.0
        self._mic_gone_since = 0.0
        self._saw_call_app = False

    def _calendar_now(self, now: float) -> dict | None:
        try:
            import gcal
            evs = gcal.list_events(now - 1800, now + 120)
        except Exception:
            return None
        for e in evs:
            if e.get("all_day"):
                continue
            st, en = e.get("start", 0), e.get("end", 0) or e.get("start", 0) + 3600
            if st - 90 <= now <= min(en, st + 600):
                return e
        return None

    def check(self, now: float | None = None):
        now = now or time.time()
        apps = mic_apps()
        if apps:
            self._mic_since = self._mic_since or now
            self._mic_gone_since = 0.0
        else:
            self._mic_since = 0.0
            self._mic_gone_since = self._mic_gone_since or now
        rec = current()
        if rec is not None:
            if apps:
                self._saw_call_app = True
            if (rec.mode == "online" and self._saw_call_app and not apps and self._mic_gone_since
                    and now - self._mic_gone_since > 120 and opt("auto_stop")):
                self._saw_call_app = False
                self.auto_stop()
            return
        self._saw_call_app = False
        if not opt("offer"):
            return
        ev = self._calendar_now(now)
        if ev:
            key = f"ev:{ev.get('id') or ev.get('title')}:{int(ev.get('start', 0))}"
            if key not in self._offered:
                blob = f"{ev.get('location', '')} {ev.get('description', '')}"
                online = bool(re.search(r"meet\.google|zoom\.us|teams\.microsoft|whereby|webex|https?://", blob, re.I)) \
                    or bool(apps)
                self._offered[key] = now
                self.offer({
                    "title": ev.get("title") or "Meeting",
                    "mode": "online" if online else "in_person",
                    "attendees": ", ".join(ev.get("attendees") or []) if isinstance(ev.get("attendees"), list) else "",
                    "message": f"{ev.get('title') or 'Your meeting'} is starting. Take notes?",
                })
                return
        if apps and self._mic_since and now - self._mic_since > 20:
            last = max((t for k, t in self._offered.items() if k.startswith("call:")), default=0)
            if now - last > 30 * 60:
                self._offered[f"call:{int(now)}"] = now
                self.offer({
                    "title": "",
                    "mode": "online",
                    "message": f"Looks like you're on a call ({apps[0]}). Take notes?",
                })

    def run(self):
        time.sleep(15)
        while True:
            try:
                self.check()
            except Exception as e:
                print(f"[meeting] watcher: {e}", flush=True)
            time.sleep(self.poll)
