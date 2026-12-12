"""Voice memos: record what you want to say, then save the audio and a transcript together in
~/Music/memo/<memo title>/  ->  <title>.m4a  +  <title> - transcript.txt

Everything happens on this computer: the mic is recorded with echo cancelling (Delilah's own
voice is muted out), a quick live preview of the words shows on the pill, and when you stop, a
more accurate transcript is written and a short title is chosen from what you said."""
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import config

SR = 16000
MEMO_DIR = Path(getattr(config, "MEMO_DIR", Path.home() / "Music" / "memo"))
FINAL_MODEL = getattr(config, "WHISPER_RECHECK_MODEL", "small.en")
LIVE_MODEL = getattr(config, "WHISPER_MODEL", "base.en")
MAX_SECONDS = 2 * 3600

_current: "MemoRecorder | None" = None
_lock = threading.Lock()


class MemoRecorder:
    def __init__(self, on_update=None):
        import meetings
        self.on_update = on_update
        self.t0 = time.time()
        self.tmp = MEMO_DIR / f".recording-{int(self.t0)}"
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.wav = meetings._ClockWav(self.tmp / "audio.wav", self.t0)
        self.paused = False
        self.paused_total = 0.0
        self._paused_at = 0.0
        self.level = 0.0
        self.live: list[str] = []
        self.stream = None
        self._stop = threading.Event()

    def start(self):
        import aec3
        import meetings

        def _mic(blk, *_):
            if self.paused:
                self.level = 0.0
                return
            quiet = meetings._delilah_speaking(0.6)          # her voice isn't part of your memo
            self.wav.write(bytes(len(blk)) if quiet else blk)
            self.level = 0.0 if quiet else meetings.Recorder._level(blk)

        self.stream = aec3.Aec3Stream(_mic, blocksize=1600, noise_suppression=True)
        self.stream.start()
        threading.Thread(target=self._live_loop, daemon=True, name="memo-live").start()

    def elapsed(self) -> float:
        now = self._paused_at if self.paused else time.time()
        return max(0.0, now - self.t0 - self.paused_total)

    def pause(self, on: bool):
        if on and not self.paused:
            self._paused_at = time.time()
            self.paused = True
        elif not on and self.paused:
            self.paused_total += time.time() - self._paused_at
            self.paused = False
            self.wav.t0 += time.time() - self._paused_at    # no silence gap for the paused stretch

    def close(self):
        self._stop.set()
        if self.stream:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
        self.wav.close()

    def _live_loop(self):
        """A rough preview of your words every ~6 s (the saved transcript is redone more carefully)."""
        import numpy as np
        import meetings
        model = None
        while not self._stop.wait(6):
            if self.elapsed() > MAX_SECONDS:
                threading.Thread(target=stop, daemon=True).start()
                return
            try:
                data, _ = self.wav.take_recent()
                if len(data) < SR:
                    continue
                a = np.frombuffer(data, dtype=np.int16).astype("float32") / 32768.0
                if float(np.sqrt(np.mean(a * a))) < 0.004:
                    continue
                if model is None:
                    from faster_whisper import WhisperModel
                    model = WhisperModel(LIVE_MODEL, device="cpu", compute_type="int8", cpu_threads=2,
                                         download_root=str(config.WHISPER_DIR))
                segs, _ = model.transcribe(a, beam_size=1, vad_filter=True, language="en",
                                           condition_on_previous_text=False)
                words = " ".join(" ".join(s.text.split()) for s in segs
                                 if not meetings._HALLUCINATION.match(s.text.strip()))
                if words.strip():
                    self.live.append(words.strip())
                    _push()
            except Exception as e:
                print(f"[memo] live preview: {e}", flush=True)


def recording() -> bool:
    return _current is not None


def level() -> float:
    r = _current
    return float(r.level) if r is not None else 0.0


def status_info() -> dict | None:
    r = _current
    if r is None:
        return None
    return {"state": "recording", "started": time.time() - r.elapsed(), "elapsed": r.elapsed(),
            "paused": r.paused, "live": " ".join(r.live)[-400:]}


_on_update = None


def _push(info: dict | None = None):
    if _on_update:
        try:
            _on_update(info if info is not None else status_info())
        except Exception:
            pass


def start(on_update=None) -> bool:
    """Start recording a memo. False if one is already recording."""
    global _current, _on_update
    with _lock:
        if _current is not None:
            return False
        if on_update is not None:
            _on_update = on_update
        rec = MemoRecorder()
        rec.start()
        _current = rec
    _push()
    return True


def pause(on: bool = True):
    r = _current
    if r is not None:
        r.pause(on)
        _push()


def discard():
    """Stop and throw the recording away."""
    global _current
    with _lock:
        r, _current = _current, None
    if r is None:
        return
    r.close()
    shutil.rmtree(r.tmp, ignore_errors=True)
    _push(None)


def stop(brain=None, on_done=None):
    """Stop recording; transcribe, title and save in the background. on_done(result dict | None)."""
    global _current
    with _lock:
        r, _current = _current, None
    if r is None:
        return
    r.close()
    dur = r.elapsed()
    _push({"state": "saving", "stage": "Writing the transcript…", "elapsed": dur})

    def work():
        try:
            res = _finish(r, dur, brain)
        except Exception as e:
            print(f"[memo] save failed: {e}", flush=True)
            res = {"state": "failed", "error": str(e), "folder": str(r.tmp)}
        _push(res)
        if on_done:
            on_done(res)

    threading.Thread(target=work, daemon=True, name="memo-save").start()


# ---------------------------------------------------------------- saving
def _transcribe(path: Path) -> list[tuple[float, str]]:
    import numpy as np
    import meetings
    from faster_whisper import WhisperModel
    with open(path, "rb") as f:
        f.seek(44)
        a = np.frombuffer(f.read(), dtype=np.int16).astype("float32") / 32768.0
    if a.size < SR // 2 or float(np.sqrt(np.mean(a * a))) < 0.002:
        return []
    prompt = None
    try:
        import speech_fixes
        import store
        words = [w.strip() for w in (store.get_setting("meeting_vocab", "") or "").split(",") if w.strip()]
        words += speech_fixes.vocab(15)
        prompt = (", ".join(dict.fromkeys(words)) + ".")[:400] if words else None
    except Exception:
        pass
    model = WhisperModel(FINAL_MODEL, device="cpu", compute_type="int8",
                         cpu_threads=1, download_root=str(config.WHISPER_DIR))
    segs, _ = model.transcribe(a, beam_size=3, vad_filter=True, language="en", initial_prompt=prompt,
                               condition_on_previous_text=True, vad_parameters={"min_silence_duration_ms": 600})
    out = []
    import cpu_governor
    cpu_governor.reset_throttle_window()
    for s in segs:
        cpu_governor.throttle()
        t = " ".join(s.text.split())
        if t and not meetings._HALLUCINATION.match(t):
            try:
                import speech_fixes
                t, _ = speech_fixes.apply(t)
            except Exception:
                pass
            out.append((float(s.start), t))
    del model
    return out


_FILLER = re.compile(r"^(?:(?:so|okay|ok|um+|uh+|right|well|alright|hey|hi|yeah|and|like)[,.]?\s+)+", re.I)


def _heuristic_title(text: str) -> str:
    t = _FILLER.sub("", text.strip())
    t = re.split(r"[.!?]\s", t, maxsplit=1)[0]
    words = t.split()[:7]
    return " ".join(words).strip(" ,.;:-") if words else ""


def _title(text: str, brain=None) -> str:
    """A 3-6 word title from what you said (local model), else the first words."""
    if brain is not None and len(text.split()) >= 4:
        try:
            msgs = [{"role": "system", "content": "You name voice memos. Reply with only a short title of 3 to 6 "
                                                  "words, in Title Case, no quotes, no punctuation at the end."},
                    {"role": "user", "content": text[:1500]}]
            with brain._acquire_lock(None, timeout=20):
                brain._ensure(silent=True)
                out = brain.llm.create_chat_completion(messages=msgs, temperature=0.2, max_tokens=20)
                brain.last_used = time.time()
            raw = re.sub(r"<think>.*?</think>", "", out["choices"][0]["message"]["content"] or "", flags=re.S)
            raw = raw.strip().splitlines()[0].strip(" \"'*#.:") if raw.strip() else ""
            raw = re.sub(r"^(?:title|memo)\s*:\s*", "", raw, flags=re.I)
            if 1 <= len(raw.split()) <= 9:
                return raw
        except Exception as e:
            print(f"[memo] title: {e}", flush=True)
    return _heuristic_title(text)


def _safe(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", name).strip(" .")
    return re.sub(r"\s+", " ", name)[:60].strip() or "Voice memo"


def _fmt(t: float) -> str:
    t = int(t)
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60:02d}:{t % 60:02d}"


def _finish(r: MemoRecorder, dur: float, brain=None) -> dict:
    wav = r.tmp / "audio.wav"
    segs = _transcribe(wav)
    text = " ".join(t for _, t in segs)
    _push({"state": "saving", "stage": "Choosing a title…", "elapsed": dur})
    when = time.localtime(r.t0)
    title = _safe(_title(text, brain) if text else "") if text else ""
    if not title or title == "Voice memo":
        title = f"Voice memo {time.strftime('%d %b %H.%M', when)}"
    folder = MEMO_DIR / title
    n = 2
    while folder.exists():
        folder = MEMO_DIR / f"{title} ({n})"
        n += 1
    folder.mkdir(parents=True)
    base = folder.name
    # audio: AAC in .m4a plays everywhere; keep the WAV if the conversion fails
    audio = folder / f"{base}.m4a"
    ok = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-c:a", "aac", "-b:a", "64k",
                         "-metadata", f"title={base}", "-metadata", "artist=Voice memo", str(audio)],
                        capture_output=True).returncode == 0 and audio.exists() and audio.stat().st_size > 1000
    if not ok:
        audio = folder / f"{base}.wav"
        shutil.move(str(wav), audio)
    # transcript: a header, then what you said with timestamps
    lines = [base, "=" * len(base), "",
             f"Recorded: {time.strftime('%A %d %B %Y, %H:%M', when)}",
             f"Length:   {_fmt(dur)}", f"Audio:    {audio.name}", "", "Transcript", "----------", ""]
    if segs:
        para, para_t0, prev_end = [], 0.0, 0.0
        for t0, t in segs:
            if para and (t0 - para_t0 > 30 or t0 - prev_end > 3):   # new paragraph: every ~30 s or after a pause
                lines += [" ".join(para), ""]
                para = []
            if not para:
                para, para_t0 = [f"[{_fmt(t0)}]"], t0
            para.append(t)
            prev_end = t0 + 0.4 * len(t.split())                    # rough end of this sentence
        if para:
            lines += [" ".join(para), ""]
    else:
        lines += ["(No speech was detected in this recording.)", ""]
    tx = folder / f"{base} - transcript.txt"
    tx.write_text("\n".join(lines), encoding="utf-8")
    shutil.rmtree(r.tmp, ignore_errors=True)
    return {"state": "saved", "title": base, "folder": str(folder), "audio": str(audio), "transcript": str(tx),
            "elapsed": dur, "preview": text[:220], "words": len(text.split())}


def cleanup_stale():
    """Leftover temp folders from a crash: save what's there as a plain WAV so nothing is lost."""
    if not MEMO_DIR.exists():
        return
    for d in MEMO_DIR.glob(".recording-*"):
        if _current is not None and d == _current.tmp:
            continue
        w = d / "audio.wav"
        if w.exists() and w.stat().st_size > SR:
            dest = MEMO_DIR / f"Unsaved memo {time.strftime('%d %b %H.%M', time.localtime(w.stat().st_mtime))}"
            dest.mkdir(parents=True, exist_ok=True)
            shutil.move(str(w), dest / f"{dest.name}.wav")
        shutil.rmtree(d, ignore_errors=True)
