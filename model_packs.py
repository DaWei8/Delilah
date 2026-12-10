"""The AI models Delilah uses, kept apart from her code. Each pack is one thing she can do; a person
installs the packs for the features they want and can add or remove them later.

    packs()               the catalogue, with whether each is installed and how it suits this computer
    recommended()         the pack ids that suit this computer
    Installer(ids).start()   download them in the background: progress, pause on failure, resume, cancel
    remove(id)            delete a pack's files and switch its feature off

Downloads go to paths.models_dir() (speech models that the libraries cache themselves go to their own
cache). Nothing is fetched unless the person asks for it.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
import zipfile
from pathlib import Path

import config
import paths

HF = "https://huggingface.co"
GB = 1 << 30

# file kinds:
#   {"url", "dest", "size", "sha256"}            a plain file, saved at models/<dest>
#   {"url", "unzip", "probe", "size"}            a zip unpacked into models/<unzip>; probe is a path that proves it
#   {"hf", "file", "size", "cache"}              a file the library finds in a Hugging Face cache:
#                                                cache "whisper" = models/whisper, "hub" = the shared default cache
CATALOG: list[dict] = [
    {"id": "core", "name": "Hearing and understanding", "kind": "required",
     "gives": "The wake word, speech recognition and matching what you say to what she can do.",
     "without": "Delilah cannot hear you at all, so this is always installed.",
     "files": [
         {"url": "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip", "unzip": "",
          "probe": "vosk-model-small-en-us-0.15/am", "size": 41205931},
         {"url": f"{HF}/Xenova/all-MiniLM-L6-v2/resolve/main/onnx/model_quantized.onnx", "dest": "minilm/model_quantized.onnx",
          "size": 22972370, "sha256": "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1"},
         {"url": f"{HF}/Xenova/all-MiniLM-L6-v2/resolve/main/tokenizer.json", "dest": "minilm/tokenizer.json",
          "size": 711661, "sha256": "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0"},
         *[{"hf": "Systran/faster-whisper-base.en", "file": f, "size": n, "cache": "whisper"}
           for f, n in (("model.bin", 145216508), ("config.json", 2400), ("tokenizer.json", 2130000), ("vocabulary.txt", 420000))],
     ]},
    {"id": "voice", "name": "Delilah's voice", "kind": "voice",
     "gives": "Her own voice: warm, natural, and she starts speaking while she is still thinking.",
     "without": "She would have to borrow another voice. See the voice choices.",
     "files": [
         # the revisions are the ones the voice library asks for; _voice_files() re-reads them from the library
         {"hf": "kyutai/pocket-tts-without-voice-cloning", "file": "languages/english/model.safetensors",
          "rev": "a7056f505a4a8ca72d8b5fb1440071d6f1a35739", "size": 219029196, "cache": "hub", "role": "weights_path_without_voice_cloning"},
         {"hf": "kyutai/pocket-tts-without-voice-cloning", "file": "languages/english/tokenizer.json",
          "rev": "00eac05ed3d16bdc3f6b5d598874019c34a89214", "size": 245020, "cache": "hub", "role": "tokenizer_path"},
     ]},
    {"id": "brain", "name": "Answers, summaries and conversation", "kind": "optional", "check": "everyday",
     "gives": "A small language model on your computer: she answers questions, summarises pages and email, "
              "drafts replies and handles requests that don't match a built-in command.",
     "without": "Built-in commands still work (alarms, timers, reminders, calendar, apps, media). "
                "Open questions and summaries won't.",
     "on": {"USE_LLM": True}, "off": {"USE_LLM": False},
     "files": [{"url": f"{HF}/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf",
                "dest": "qwen2.5-1.5b-instruct-q4_k_m.gguf", "size": 1117320736,
                "sha256": "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"}]},
    {"id": "recheck", "name": "Second listen when unsure", "kind": "optional", "check": "recheck",
     "gives": "A larger speech model re-hears commands the fast one wasn't sure of. Helps most with accents and noisy rooms.",
     "without": "She acts on her first hearing, so slightly more mishearings.",
     "on": {"WHISPER_RECHECK_MODEL": "small.en"}, "off": {"WHISPER_RECHECK_MODEL": ""},
     "files": [{"hf": "Systran/faster-whisper-small.en", "file": f, "size": n, "cache": "whisper"}
               for f, n in (("model.bin", 483545366), ("config.json", 2400), ("tokenizer.json", 2130000), ("vocabulary.txt", 420000))]},
    {"id": "meetings", "name": "Meeting transcripts and notes", "kind": "optional", "check": "transcribe", "tool": "meetings",
     "gives": "Record a meeting and get an accurate transcript, a summary, decisions and action items, all written on this computer.",
     "without": "The Meetings tool is hidden. Everything else works.",
     "files": [
         *[{"hf": "mobiuslabsgmbh/faster-whisper-large-v3-turbo", "file": f, "size": n, "cache": "whisper"}
           for f, n in (("model.bin", 1617884929), ("config.json", 2400), ("tokenizer.json", 2710000),
                        ("vocabulary.json", 1070000), ("preprocessor_config.json", 340))],
         {"url": f"{HF}/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf",
          "dest": "qwen2.5-3b-instruct-q4_k_m.gguf", "size": 2104932768,
          "sha256": "626b4a6678b86442240e33df819e00132d3ba7dddfe1cdc4fbb18e0a9615c62d"},
         {"url": f"{HF}/csukuangfj/speaker-embedding-models/resolve/main/wespeaker_en_voxceleb_CAM++_LM.onnx",
          "dest": "speaker/wespeaker_en_voxceleb_CAM++_LM.onnx", "size": 29281678,
          "sha256": "0be5daa2973ccf935ff75016ac908e78a2b8bba6b0d92a4d51474a6f4e767704"},
     ]},
    {"id": "notes_big", "name": "Sharper meeting notes", "kind": "optional", "needs": "meetings", "min_ram": 14.5,
     "gives": "A larger model writes the notes: it gets owners and figures right more often. Used when about 6 GB of memory is free.",
     "without": "Notes are written by the smaller model, which is fine for short meetings.",
     "files": [{"url": f"{HF}/bartowski/Qwen2.5-7B-Instruct-GGUF/resolve/main/Qwen2.5-7B-Instruct-Q4_K_M.gguf",
                "dest": "Qwen2.5-7B-Instruct-Q4_K_M.gguf", "size": 4683074240,
                "sha256": "65b8fcd92af6b4fefa935c625d1ac27ea29dcb6ee14589c55a8f115ceaaa1423"}]},
    {"id": "voice_kokoro", "name": "Kokoro voice", "kind": "altvoice", "engine": "kokoro",
     "gives": "A clear, pleasant stand-in voice.",
     "without": "",
     "files": [
         {"url": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.int8.onnx",
          "dest": "kokoro/kokoro-v1.0.int8.onnx", "size": 92361271,
          "sha256": "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb"},
         {"url": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin",
          "dest": "kokoro/voices-v1.0.bin", "size": 28214398,
          "sha256": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"},
     ]},
    {"id": "voice_piper", "name": "Piper voice", "kind": "altvoice", "engine": "piper",
     "gives": "The lightest stand-in voice; a little flat.",
     "without": "",
     "files": [
         {"url": f"{HF}/rhasspy/piper-voices/resolve/main/en/en_US/lessac/high/en_US-lessac-high.onnx",
          "dest": "piper/en_US-lessac-high.onnx", "size": 113895201,
          "sha256": "4cabf7c3a638017137f34a1516522032d4fe3f38228a843cc9b764ddcbcd9e09"},
         {"url": f"{HF}/rhasspy/piper-voices/resolve/main/en/en_US/lessac/high/en_US-lessac-high.onnx.json",
          "dest": "piper/en_US-lessac-high.onnx.json", "size": 4883,
          "sha256": "db42b97d9859f257bc1561b8ed980e7fb2398402050a74ddd6cbec931a92412f"},
     ]},
]

# What a person gives up by not using Delilah's own voice. Shown wherever the choice is made.
OWN_VOICE_DRAWBACKS = [
    "It won't be Delilah's voice, and her voice is part of who she is.",
    "Replies start later: another voice prepares each whole sentence before speaking, where hers starts while she is still thinking.",
    "It sounds flatter, with less warmth and fewer natural pauses.",
]
VOICE_ENGINES = [
    {"engine": "pocket", "name": "Delilah's voice", "pack": "voice", "note": "Recommended. Installed automatically."},
    {"engine": "kokoro", "name": "Kokoro", "pack": "voice_kokoro", "note": "Clear and pleasant, but not her."},
    {"engine": "piper", "name": "Piper", "pack": "voice_piper", "note": "Lightest on the computer; a little flat."},
    {"engine": "system", "name": "This computer's built-in voice", "pack": "",
     "note": "Nothing to download. The most robotic of the four."},
]


_voice_synced = False


def _sync_voice_files():
    """Ask the installed voice library exactly which files it loads, so the download matches even after the
    library is updated. Falls back to the revisions written in the catalogue."""
    global _voice_synced
    if _voice_synced:
        return
    _voice_synced = True
    try:
        import importlib.util
        import re
        spec = importlib.util.find_spec("pocket_tts")
        text_ = (Path(spec.origin).parent / "config" / "english.yaml").read_text()
        for f in next(p for p in CATALOG if p["id"] == "voice")["files"]:
            m = re.search(rf"^\s*{f['role']}:\s*hf://([^/\s]+/[^/\s]+)/([^@\s]+)@([0-9a-f]+)", text_, re.M)
            if m:
                f["hf"], f["file"], f["rev"] = m.group(1), m.group(2), m.group(3)
    except Exception:
        pass


def catalog() -> list[dict]:
    """The catalogue. DELILAH_PACKS (a JSON file) replaces it: for testing against a local server."""
    over = os.environ.get("DELILAH_PACKS", "").strip()
    if over:
        return json.loads(Path(over).read_text())
    _sync_voice_files()
    return CATALOG


def pack(pid: str) -> dict | None:
    return next((p for p in catalog() if p["id"] == pid), None)


# ------------------------------------------------------------------ where files live and whether they're there
def _models() -> Path:
    return paths.models_dir()


def _hf_cache(kind: str) -> Path | None:
    """The cache folder a library reads from: models/whisper for speech models, None for the shared default."""
    return (_models() / "whisper") if kind == "whisper" else None


def _hf_have(f: dict) -> bool:
    try:
        from huggingface_hub import try_to_load_from_cache
        hit = try_to_load_from_cache(f["hf"], f["file"], cache_dir=_hf_cache(f.get("cache", "hub")), revision=f.get("rev"))
        return isinstance(hit, str) and os.path.exists(hit)
    except Exception:
        return False


def file_done(f: dict) -> bool:
    if "hf" in f:
        return _hf_have(f)
    if "unzip" in f:
        return (_models() / f["unzip"] / f["probe"]).exists()
    p = _models() / f["dest"]
    return p.is_file() and (not f.get("size") or p.stat().st_size == f["size"])


def installed(pid: str) -> bool:
    p = pack(pid)
    return bool(p) and all(file_done(f) for f in p["files"])


def size(p: dict, remaining: bool = False) -> int:
    return sum(f.get("size", 0) for f in p["files"] if not (remaining and file_done(f)))


def fmt_size(n: float) -> str:
    return f"{n / GB:.1f} GB" if n >= 0.95 * GB else f"{max(1, round(n / (1 << 20)))} MB"


def packs() -> list[dict]:
    """Every pack with: installed, bytes, bytes_left, fit (good|ok|poor or "" when the computer doesn't matter),
    fit_word, fit_why."""
    import capability
    checks = {c["key"]: c for c in capability.checks()}
    ram = capability.system()["ram_gb"]
    out = []
    for p in catalog():
        c = checks.get(p.get("check", ""))
        fit, word, why = (c["level"], c["word"], c["why"]) if c else ("", "", "")
        if p.get("min_ram") and ram:
            ok = ram >= p["min_ram"]
            fit = "good" if ram >= 23 else "ok" if ok else "poor"
            word = capability.LEVEL_WORD[fit]
            why = (f"This computer has {ram:.0f} GB of memory. "
                   + ("Plenty for it." if fit == "good" else "It fits when other apps aren't using much." if ok
                      else f"It needs about {p['min_ram'] + 1.5:.0f} GB, so it would rarely get to run."))
        out.append(dict(p, installed=installed(p["id"]), bytes=size(p), bytes_left=size(p, remaining=True),
                        fit=fit, fit_word=word, fit_why=why))
    return out


def recommended() -> list[str]:
    """The packs that suit this computer: always hearing and her voice; the rest when they will run acceptably."""
    out = []
    for p in packs():
        if p["kind"] in ("required", "voice"):
            out.append(p["id"])
        elif p["kind"] == "optional" and p["fit"] in ("good", "ok") and not p.get("min_ram"):
            out.append(p["id"])
        elif p["kind"] == "optional" and p.get("min_ram") and p["fit"] == "good":
            out.append(p["id"])                 # the big extras only where there is room to spare
    return [i for i in out if not pack(i).get("needs") or pack(i)["needs"] in out]


def free_bytes() -> int:
    try:
        return shutil.disk_usage(_models()).free
    except Exception:
        return 0


# ------------------------------------------------------------------ switching features on and off
def _apply_settings(values: dict):
    """Write settings a pack turns on or off into the user's settings file, and into this process."""
    if not values:
        return
    from hub_pages.common import _toml_value, remove_user_config_key, save_user_config_keys
    for key, val in values.items():
        if val == config._DEFAULTS.get(key):
            remove_user_config_key(key.lower())
        else:
            save_user_config_keys({key.lower(): f"{key.lower()} = {_toml_value(val)}"})
        setattr(config, key, val)


def _set_tool(p: dict, on: bool):
    if not p.get("tool"):
        return
    try:
        import store
        cur = set(json.loads(store.get_setting("hub_hidden_nav", "[]") or "[]"))
        (cur.discard if on else cur.add)(p["tool"])
        store.set_setting("hub_hidden_nav", json.dumps(sorted(cur)))
    except Exception as e:
        print(f"[packs] tool visibility: {e}", flush=True)


def sync_features(chosen: list[str] | None = None):
    """Make the settings match what is installed: a feature whose pack is missing is switched off (so nothing
    tries to download it behind the person's back), and back on once the pack is there."""
    for p in catalog():
        if p["kind"] != "optional":
            continue
        on = installed(p["id"])
        _apply_settings(p.get("on" if on else "off") or {})
        _set_tool(p, on)


def set_voice(engine: str):
    _apply_settings({"TTS_ENGINE": engine})


def remove(pid: str) -> str:
    """Delete a pack's files. Returns "" or why it can't be removed."""
    p = pack(pid)
    if not p:
        return "Unknown pack"
    if p["kind"] == "required":
        return "Delilah can't hear without this, so it stays."
    dependants = [q["name"] for q in catalog() if q.get("needs") == pid and installed(q["id"])]
    if dependants:
        return f"Remove {dependants[0]} first: it depends on this."
    for f in p["files"]:
        try:
            if "hf" in f:
                from huggingface_hub import scan_cache_dir
                info = scan_cache_dir(_hf_cache(f.get("cache", "hub")))
                revs = [r.commit_hash for repo in info.repos if repo.repo_id == f["hf"] for r in repo.revisions]
                if revs:
                    info.delete_revisions(*revs).execute()
            elif "unzip" in f:
                shutil.rmtree((_models() / f["unzip"] / f["probe"]).parent, ignore_errors=True)
            else:
                (_models() / f["dest"]).unlink(missing_ok=True)
        except Exception as e:
            print(f"[packs] remove {pid}: {e}", flush=True)
    sync_features()
    return ""


# ------------------------------------------------------------------ downloading
class Cancelled(Exception):
    pass


class Installer:
    """Downloads packs one after another on a background thread. Poll .state from the UI:
        status   idle | running | done | failed | cancelled
        packs    {id: {"status": waiting|downloading|verifying|done|failed, "done": bytes, "total": bytes}}
        done, total, speed (bytes/s), eta (seconds), error (what went wrong, in plain words), current (pack id)
    A failed or cancelled run keeps what it downloaded: start() again carries on from there."""

    def __init__(self, ids: list[str]):
        order = [p["id"] for p in catalog()]
        self.ids = sorted(dict.fromkeys(ids), key=order.index)
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._marks: list[tuple[float, int]] = []
        self.state = {"status": "idle", "packs": {}, "done": 0, "total": 0, "speed": 0.0, "eta": None,
                      "error": "", "current": ""}
        self._plan()

    def _plan(self):
        st = self.state
        st["packs"] = {}
        for pid in self.ids:
            p = pack(pid)
            left = size(p, remaining=True)
            st["packs"][pid] = {"status": "done" if not left and installed(pid) else "waiting", "done": 0, "total": left}
        st["total"] = sum(x["total"] for x in st["packs"].values())
        st["done"] = 0

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._cancel.clear()
        self._plan()
        self.state.update(status="running", error="", speed=0.0, eta=None)
        self._thread = threading.Thread(target=self._run, daemon=True, name="pack-install")
        self._thread.start()

    def cancel(self):
        self._cancel.set()

    def running(self) -> bool:
        return self.state["status"] == "running"

    # ---- the work
    def _run(self):
        st = self.state
        try:
            need = st["total"]
            if need and free_bytes() < need + 300 * (1 << 20):
                raise OSError(f"Not enough disk space: {fmt_size(need)} to download and only "
                              f"{fmt_size(free_bytes())} free. Free some space or choose fewer features.")
            for pid in self.ids:
                ps = st["packs"][pid]
                if ps["status"] == "done":
                    continue
                st["current"] = pid
                ps["status"] = "downloading"
                for f in pack(pid)["files"]:
                    if file_done(f):
                        continue
                    self._fetch(f, ps)
                ps["status"] = "done" if installed(pid) else "failed"
                if ps["status"] == "failed":
                    raise OSError(f"{pack(pid)['name']} did not arrive complete. Try again.")
            sync_features()
            st.update(status="done", current="", speed=0.0, eta=0)
        except Cancelled:
            st.update(status="cancelled", current="", speed=0.0, eta=None)
        except Exception as e:
            cur = st["packs"].get(st["current"])
            if cur:
                cur["status"] = "failed"
            st.update(status="failed", error=_plain_error(e), speed=0.0, eta=None)
            print(f"[packs] install failed: {e!r}", flush=True)

    def _tick(self, ps: dict, n: int):
        """n more bytes arrived."""
        if self._cancel.is_set():
            raise Cancelled()
        st = self.state
        ps["done"] += n
        st["done"] += n
        now = time.time()
        self._marks.append((now, st["done"]))
        while len(self._marks) > 2 and now - self._marks[0][0] > 6:
            self._marks.pop(0)
        t0, b0 = self._marks[0]
        if now - t0 >= 0.5:
            st["speed"] = max(0.0, (st["done"] - b0) / (now - t0))
            st["eta"] = (st["total"] - st["done"]) / st["speed"] if st["speed"] > 1 else None

    def _fetch(self, f: dict, ps: dict):
        if "hf" in f:
            return self._fetch_hf(f, ps)
        if "unzip" in f:
            tmp = paths.cache("downloads", hashlib.md5(f["url"].encode()).hexdigest() + ".zip")
            self._http(f["url"], tmp, f, ps)
            ps["status"] = "verifying"
            dest = _models() / f["unzip"]
            dest.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(tmp) as z:
                root = dest.resolve()
                for name in z.namelist():           # never let an archive write outside its folder
                    if not (root / name).resolve().is_relative_to(root):
                        raise OSError("The download contained an unsafe file path.")
                z.extractall(dest)
            tmp.unlink(missing_ok=True)
            ps["status"] = "downloading"
            return
        dest = _models() / f["dest"]
        self._http(f["url"], dest, f, ps)

    def _http(self, url: str, dest: Path, f: dict, ps: dict):
        """Download to dest, carrying on from a .part file left by an earlier try, then check size and fingerprint."""
        import requests
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        last: Exception | None = None
        for attempt in range(4):
            have = part.stat().st_size if part.exists() else 0
            if f.get("size") and have > f["size"]:
                part.unlink()
                have = 0
            try:
                headers = {"Range": f"bytes={have}-"} if have else {}
                with requests.get(url, stream=True, timeout=(15, 60), headers=headers, allow_redirects=True) as r:
                    if r.status_code == 416:            # the .part already holds everything
                        break
                    if have and r.status_code != 206:    # server ignored the range: start over
                        have = 0
                    r.raise_for_status()
                    if attempt == 0 and have:
                        self._tick(ps, have)             # count what was already on disk
                    with open(part, "ab" if have else "wb") as out:
                        for chunk in r.iter_content(1 << 18):
                            out.write(chunk)
                            self._tick(ps, len(chunk))
                break
            except Cancelled:
                raise
            except Exception as e:
                last = e
                if self._cancel.is_set():
                    raise Cancelled()
                time.sleep(1.5 * (attempt + 1))
        else:
            raise last or OSError("download failed")
        ps["status"] = "verifying"
        if f.get("size") and part.stat().st_size != f["size"]:
            part.unlink(missing_ok=True)
            raise OSError("A download arrived incomplete.")
        if f.get("sha256"):
            h = hashlib.sha256()
            with open(part, "rb") as fh:
                for block in iter(lambda: fh.read(1 << 20), b""):
                    if self._cancel.is_set():
                        raise Cancelled()
                    h.update(block)
            if h.hexdigest() != f["sha256"]:
                part.unlink(missing_ok=True)
                raise OSError("A download didn't match its fingerprint, so it was thrown away.")
        os.replace(part, dest)
        ps["status"] = "downloading"

    def _fetch_hf(self, f: dict, ps: dict):
        """A file that lives in a Hugging Face cache: the library's own downloader resumes and verifies it."""
        from huggingface_hub import hf_hub_download
        from tqdm.auto import tqdm as _tqdm
        owner = self

        class Bar(_tqdm):
            def __init__(self, *a, **k):
                k["disable"] = True
                super().__init__(*a, **k)

            def update(self, n=1):
                room = f.get("size", 0) - (ps["done"] - counted)     # the library can report the same bytes twice
                if n and room > 0:
                    owner._tick(ps, min(int(n), room))
                elif owner._cancel.is_set():
                    raise Cancelled()
                return super().update(n)

        counted = ps["done"]
        last: Exception | None = None
        for attempt in range(4):
            try:
                hf_hub_download(f["hf"], f["file"], cache_dir=_hf_cache(f.get("cache", "hub")), revision=f.get("rev"),
                                tqdm_class=Bar)
                break
            except Cancelled:
                raise
            except Exception as e:
                last = e
                if self._cancel.is_set():
                    raise Cancelled()
                time.sleep(1.5 * (attempt + 1))
        else:
            raise last or OSError("download failed")
        short = f.get("size", 0) - (ps["done"] - counted)       # small files report no progress: level up
        if short > 0:
            self._tick(ps, short)


def _plain_error(e: Exception) -> str:
    s = str(e)
    name = type(e).__name__
    if isinstance(e, OSError) and not any(w in name for w in ("Connection", "Timeout", "HTTP")) and s and "Errno" not in s:
        return s
    if "No space left" in s:
        return "The disk filled up. Free some space, then try again."
    if any(w in name + s for w in ("Connection", "Timeout", "timed out", "Temporary failure", "NameResolution", "Max retries")):
        return "The internet connection dropped. What was downloaded is kept: press Try again to carry on."
    if "401" in s or "403" in s or "404" in s:
        return "The download server refused the file. Try again later."
    return f"Something went wrong ({name}). What was downloaded is kept: press Try again."
