"""Local neural feminine voice replies & speech via Kyutai Pocket TTS (Kokoro / Piper fallback).

- Wake/status/cancel clips are pre-rendered to WAV files once (0 ms latency).
- Dynamic replies & summaries use Pocket TTS (100M CPU-native) with warm, natural prosody,
  with stop_speaking() and is_speaking() for instant barge-in and echo immunity.
"""
import paths
import hashlib
import itertools
import os
import queue
import random
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from collections import deque
from pathlib import Path

import config

SOUNDS_DIR = config.BASE / "sounds"
CLIPS_DIR = paths.cache("clips")          # greetings rendered in the chosen voice: rebuilt when missing
TTS_CACHE_DIR = paths.cache("tts_cache")
_PW_PLAY = shutil.which("pw-play")

_lock = threading.Lock()
_synth_lock = threading.Lock()
_kokoro = None
_kokoro_voice_cache = {}
_pocket = None
_pocket_state_cache = {}
_pocket_available = None
_piper = None
_proc = None
_playback_started_at = 0.0
_speaking_until = 0.0
_ui_until = 0.0
_synthesizing = 0
VOICE_STATE_CB = None
VOICE_CLAUSE_CB = None
RECENT_SPOKEN: deque[tuple[float, str]] = deque(maxlen=8)


def _record_spoken(txt: str):
    clean = " ".join((txt or "").split()).strip()
    if clean:
        RECENT_SPOKEN.append((time.time(), clean))
_SPEECH_HOLD_CB = None
_speech_q: queue.PriorityQueue = queue.PriorityQueue()
_speech_seq = itertools.count()
_speech_worker_started = False
_speech_worker_lock = threading.Lock()
_stream_abort_ev = threading.Event()
_audio_levels = [0.0, 0.0, 0.0, 0.0]


_level_q: list[tuple[float, list[float]]] = []     # (time it is heard, levels): speech is written ahead of the speaker


def get_audio_levels() -> list[float]:
    """Return 4 normalized (0..1) live audio-bar levels for the overlay."""
    global _audio_levels
    if _level_q:
        now = time.monotonic()
        while _level_q and _level_q[0][0] <= now:
            _audio_levels = _level_q.pop(0)[1]
    return list(_audio_levels)


def set_audio_levels(levels: list[float]):
    global _audio_levels
    _level_q.clear()
    _audio_levels = [max(0.0, min(1.0, float(v))) for v in levels[:4]]


def _queue_levels(levels: list[float], heard_at: float):
    _level_q.append((heard_at, [max(0.0, min(1.0, float(v))) for v in levels[:4]]))
    del _level_q[:-200]


def _levels_from_samples(arr, scale: float = 3.2) -> list[float]:
    """Compute 4 reactive bar levels (low, low-mid, high-mid, high) from float32 samples."""
    import numpy as np
    if arr.size < 16:
        return [0.0, 0.0, 0.0, 0.0]
    # Fast time-domain band-splitting via running averages & differences (zero FFT overhead)
    d1 = np.diff(arr)
    d2 = np.diff(d1)
    low = float(np.sqrt(np.mean((arr[:-1] + arr[1:]) ** 2))) * 0.5
    mid1 = float(np.sqrt(np.mean(arr * arr)))
    mid2 = float(np.sqrt(np.mean(d1 * d1))) * 1.35
    high = float(np.sqrt(np.mean(d2 * d2))) * 1.15
    return [min(1.0, max(0.0, v * scale)) for v in (low, mid1, mid2, high)]


def update_levels_from_pcm(pcm: bytes):
    """Update live mic levels from 16-bit signed PCM bytes."""
    import numpy as np
    if not pcm:
        return
    arr = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) * (1.0 / 32768.0)
    set_audio_levels(_levels_from_samples(arr, scale=5.5))


def _track_wav_levels(wav_path: str, proc: subprocess.Popen, text: str = ""):
    """Stream 30 fps amplitude levels from a playing WAV file until proc exits (+ avatar lip-sync)."""
    t_start = time.monotonic()

    def _run():
        sid = None
        try:
            import soundfile as sf
            data, sr = sf.read(wav_path, dtype="float32")
            if data.ndim > 1:
                data = data.mean(axis=1)
            try:
                import lipsync
                sid = lipsync.TIMELINE.play_buffer(data, sr, t_start, text)
            except Exception:
                sid = None
            win = max(64, int(sr * 0.033))
            t0 = t_start
            while proc.poll() is None:
                idx = int((time.monotonic() - t0) * sr)
                if idx >= len(data):
                    break
                seg = data[idx:idx + win]
                set_audio_levels(_levels_from_samples(seg, scale=2.2))
                time.sleep(0.03)
        except Exception:
            pass
        finally:
            set_audio_levels([0.0, 0.0, 0.0, 0.0])
            if sid is not None and proc.poll() not in (None, 0):
                try:
                    import lipsync
                    lipsync.TIMELINE.clear(sid)
                except Exception:
                    pass

    threading.Thread(target=_run, daemon=True).start()


def set_speech_hold(cb):
    """Register a callable returning True while proactive/queued speech should wait (e.g. mic listening)."""
    global _SPEECH_HOLD_CB
    _SPEECH_HOLD_CB = cb


def _play_cmd(wav_path: str) -> list[str]:
    return [_PW_PLAY, wav_path] if _PW_PLAY else ["paplay", wav_path]


# ---- media gate: pause other audio while Delilah talks (mixing streams makes the speaker crackle)
_media_lock = threading.Lock()
_media_paused: list[str] = []
_media_idle_gen = 0


def _media_on_speaking():
    global _media_idle_gen
    import config
    if not getattr(config, "PAUSE_MEDIA_WHILE_SPEAKING", True):
        return
    with _media_lock:
        _media_idle_gen += 1          # cancels any pending resume
        try:
            import media
            for p in media.pause_all_playing():
                if p not in _media_paused:
                    _media_paused.append(p)
        except Exception:
            pass


def _media_on_idle():
    """Resume what we paused once she has been quiet for MEDIA_RESUME_DELAY_SEC and isn't listening."""
    global _media_idle_gen
    import config
    with _media_lock:
        if not _media_paused:
            return
        _media_idle_gen += 1
        gen = _media_idle_gen

    def _later():
        time.sleep(max(0.0, float(getattr(config, "MEDIA_RESUME_DELAY_SEC", 2.0))))
        deadline = time.time() + 30
        # hold while she speaks again or the mic is open for a follow-up
        while time.time() < deadline:
            if gen != _media_idle_gen:
                return
            held = False
            try:
                held = bool(_SPEECH_HOLD_CB and _SPEECH_HOLD_CB())
            except Exception:
                pass
            if not is_speaking() and not held:
                break
            time.sleep(0.5)
        with _media_lock:
            if gen != _media_idle_gen:
                return
            players = list(_media_paused)
            _media_paused.clear()
        try:
            import media
            media.resume(players)
        except Exception:
            pass

    threading.Thread(target=_later, daemon=True).start()


def _notify_voice(state: str, text: str = ""):
    if state == "speaking":
        _media_on_speaking()
    elif state == "idle":
        _media_on_idle()
    if VOICE_STATE_CB:
        try:
            VOICE_STATE_CB(state, text)
        except Exception:
            pass
    try:
        import browser_client
        browser_client.push_voice_state(state, text)
    except Exception:
        pass


def _notify_clause(text: str):
    if VOICE_CLAUSE_CB and text:
        try:
            VOICE_CLAUSE_CB(text)
        except Exception:
            pass


def _use_pocket() -> bool:
    global _pocket_available
    if getattr(config, "TTS_ENGINE", "pocket") != "pocket":
        return False
    if _pocket_available is None:
        import importlib.util
        _pocket_available = importlib.util.find_spec("pocket_tts") is not None
    return _pocket_available


def _get_pocket():
    global _pocket
    if _pocket is None and _use_pocket():
        from tts_worker import PocketTTSProxy
        _pocket = PocketTTSProxy()
    return _pocket


def prewarm_tts_async():
    """Ensure the TTS worker is warm in the background while the user speaks after wake."""
    p = _get_pocket()
    if p is not None and hasattr(p, "warm_async"):
        p.warm_async()


_TTS_MAX_WORDS = 14
_TTS_BREAK_WORDS = r"(?:and|but|so|or|because|which|who|that|where|while|when|including|with|after|before|then|until)"


def _split_long_for_tts(clause: str, max_words: int = _TTS_MAX_WORDS) -> list[str]:
    """Pocket speaks short pieces cleanly but drifts on long ones: break anything over ~14 words at the
    most natural point near the middle (punctuation first, then joining words, then by count)."""
    import re
    words = clause.split()
    if len(words) <= max_words:
        return [clause] if clause.strip() else []
    mid = len(words) / 2
    best = None
    for i in range(4, len(words) - 3):                     # both halves keep at least 4 words
        w = words[i - 1]
        if re.search(r"[,;:\u2014\u2013]$", w) or w in ("-", "\u2014", "\u2013"):
            score = abs(i - mid)
        elif re.fullmatch(_TTS_BREAK_WORDS, words[i].lower().strip(",")):
            score = abs(i - mid) + 2.5                       # prefer punctuation slightly
        else:
            continue
        if best is None or score < best[0]:
            best = (score, i)
    i = best[1] if best else min(max_words, len(words) - 4) if len(words) - 4 >= 4 else max_words
    left, right = " ".join(words[:i]), " ".join(words[i:])
    if left and left[-1] not in ",;:.!?":
        left += ","                                         # a short breath between the pieces
    return _split_long_for_tts(left, max_words) + _split_long_for_tts(right, max_words)


def _voice_key(spec: str) -> str:
    """A voice spec plus its file's modification time, so re-exporting a voice never replays its old clips."""
    name = next((n for n, p in config.ALT_VOICES.items() if str(p) == spec), "delilah")
    tone = f"#{hashlib.md5(repr(VOICE_TONE[name]).encode()).hexdigest()[:6]}" if name in VOICE_TONE else ""
    try:
        return f"{spec}@{int(Path(spec).stat().st_mtime)}{tone}"
    except OSError:
        return spec + tone                                  # a built-in voice name like "alba"


def _tts_cache_path(spoken: str, emotion: str = "neutral") -> Path:
    import emotion_voice
    emo = emotion_voice.normalize_emotion(emotion)
    vspec_raw, _ = emotion_voice.resolve_voice_spec(
        config.pocket_voice(), emo, voice_name=str(getattr(config, "VOICE", "delilah"))
    )
    voice_spec = _voice_key(vspec_raw)
    # keyed on the words actually spoken + emotion, so clips saved before numbers/emotions aren't replayed
    key = hashlib.sha1(f"{voice_spec}|{emo}|{_say_numbers(spoken)}".encode("utf-8")).hexdigest()[:16]
    return TTS_CACHE_DIR / f"{key}.wav"


def _save_tts_cache(cache_path: Path, pcm_chunks: list[bytes], sr: int):
    def _write():
        try:
            TTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            raw = b"".join(pcm_chunks)
            if len(raw) < 1600:
                return
            with wave.open(str(cache_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(int(sr))
                wf.writeframes(raw)
            files = sorted(TTS_CACHE_DIR.glob("*.wav"), key=lambda p: p.stat().st_mtime)
            for old in files[:-240]:
                old.unlink(missing_ok=True)
        except Exception:
            pass
    threading.Thread(target=_write, daemon=True).start()


def _play_cached_wav(wav_path: Path, display_text: str, spoken: str, on_done=None, on_start=None, ui_sound: str = ""):
    global _proc, _speaking_until, _playback_started_at
    _stream_abort_ev.clear()
    aborted = False
    try:
        if ui_sound:
            play_ui(ui_sound, wait=True)
        rem_ui = _ui_until - time.time()
        if rem_ui > 0:
            time.sleep(min(rem_ui, 0.55))
        if on_start:
            try:
                on_start()
            except Exception:
                pass
        _speaking_until = time.time() + 30.0
        proc = subprocess.Popen(_play_cmd(str(wav_path)), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _proc = proc
        _playback_started_at = time.monotonic()
        _track_wav_levels(str(wav_path), proc, text=spoken or display_text)
        _record_spoken(display_text or spoken)
        _notify_voice("speaking", display_text or spoken)
        rc = proc.wait()
        _record_spoken(display_text or spoken)
        aborted = (rc != 0) or _stream_abort_ev.is_set()
        if not aborted:
            _speaking_until = time.time() + 0.30
            time.sleep(0.30)
        else:
            _speaking_until = 0.0
    except Exception:
        _speaking_until = 0.0
    finally:
        _playback_started_at = 0.0
        set_audio_levels([0.0, 0.0, 0.0, 0.0])
        if _synthesizing <= 0 and (_proc is None or _proc.poll() is not None):
            _notify_voice("idle", "")
        if on_done and not aborted and not _stream_abort_ev.is_set():
            try:
                on_done()
            except Exception:
                pass


def _get_pocket_voice_state_ex(model, emotion: str = "neutral") -> tuple[object, bool]:
    import emotion_voice
    voice_spec, has_custom = emotion_voice.resolve_voice_spec(
        config.pocket_voice(), emotion, voice_name=str(getattr(config, "VOICE", "delilah"))
    )
    if voice_spec not in _pocket_state_cache:
        _pocket_state_cache[voice_spec] = model.get_state_for_audio_prompt(voice_spec, truncate=True)
    return _pocket_state_cache[voice_spec], has_custom


def _get_pocket_voice_state(model, emotion: str = "neutral"):
    state, _ = _get_pocket_voice_state_ex(model, emotion=emotion)
    return state


def _engine() -> str:
    return str(getattr(config, "TTS_ENGINE", "pocket")).lower()


def _use_kokoro() -> bool:
    # an explicit choice of Piper or the computer's own voice is respected even when Kokoro is installed
    return _engine() not in ("piper", "system") and config.KOKORO_MODEL.exists() and config.KOKORO_VOICES.exists()


def system_voice_available() -> bool:
    """Can the computer's built-in speech write a sound file? (macOS say, Windows speech, espeak on Linux)"""
    import shutil as _sh
    import sys as _sys
    if _sys.platform == "darwin":
        return bool(_sh.which("say"))
    if os.name == "nt":
        return bool(_sh.which("powershell") or _sh.which("pwsh"))
    return bool(_sh.which("espeak-ng") or _sh.which("espeak"))


def _system_to_wav(text: str, out_path: str) -> bool:
    """Speak `text` into a wav file with the computer's built-in voice. False when it can't."""
    import shutil as _sh
    import sys as _sys
    try:
        rate = float(getattr(config, "VOICE_SPEED", 1.0))
        if _sys.platform == "darwin":
            cmd = ["say", "-r", str(int(175 * rate)), "-o", out_path, "--data-format=LEI16@22050", text]
        elif os.name == "nt":
            ps = _sh.which("powershell") or _sh.which("pwsh")
            script = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                      f"$s.Rate = {max(-10, min(10, int(round((rate - 1) * 10))))}; "
                      "$s.SetOutputToWaveFile($args[0]); $s.Speak($args[1]); $s.Dispose()")
            cmd = [ps, "-NoProfile", "-Command", script, out_path, text]
        else:
            exe = _sh.which("espeak-ng") or _sh.which("espeak")
            if not exe:
                return False
            cmd = [exe, "-s", str(int(165 * rate)), "-w", out_path, text]
        subprocess.run(cmd, check=True, timeout=60, capture_output=True)
        return os.path.getsize(out_path) > 44
    except Exception as e:
        print(f"[voice] system voice failed: {e}", flush=True)
        return False


def _get_kokoro():
    global _kokoro
    if _kokoro is None and _use_kokoro():
        from kokoro_onnx import Kokoro
        _kokoro = Kokoro(str(config.KOKORO_MODEL), str(config.KOKORO_VOICES))
    return _kokoro


def _get_piper():
    global _piper
    if _piper is None and config.PIPER_VOICE.exists():
        from piper import PiperVoice
        _piper = PiperVoice.load(str(config.PIPER_VOICE))
    return _piper


def _syn_config():
    from piper import SynthesisConfig
    return SynthesisConfig(
        length_scale=1.0 / max(0.5, float(config.VOICE_SPEED)),
        noise_scale=0.667,
        noise_w_scale=0.8,
    )


def _resolve_kokoro_voice(k, spec: str):
    """Resolve a single voice name or weighted blend ('af_nicole:0.6,af_bella:0.4')."""
    if spec in _kokoro_voice_cache:
        return _kokoro_voice_cache[spec]
    if "," not in spec and ":" not in spec:
        _kokoro_voice_cache[spec] = spec
        return spec

    import numpy as np
    available = set(k.get_voices())
    blended = None
    total_w = 0.0
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if ":" in part:
            name, w_str = part.split(":", 1)
            name = name.strip()
            try:
                w = max(0.0, float(w_str.strip()))
            except ValueError:
                w = 1.0
        else:
            name, w = part, 1.0
        if name not in available or w <= 0.0:
            continue
        style = k.get_voice_style(name)
        blended = style * w if blended is None else blended + style * w
        total_w += w

    if blended is None or total_w <= 0.0:
        fallback = "af_heart" if "af_heart" in available else next(iter(available))
        _kokoro_voice_cache[spec] = fallback
        return fallback

    result = (blended / total_w).astype(np.float32)
    _kokoro_voice_cache[spec] = result
    return result


def _lowpass_220(arr, sr: int, zi=None):
    """Fast 1st-order 220 Hz low-pass (scipy C-filter with pure-Python fallback)."""
    import numpy as np
    alpha = float(1.0 - np.exp(-2.0 * np.pi * 220.0 / max(1, sr)))
    try:
        from scipy.signal import lfilter
        if zi is None:
            out, _ = lfilter([alpha], [1.0, -(1.0 - alpha)], arr)
            return out.astype(np.float32), None
        out, zf = lfilter([alpha], [1.0, -(1.0 - alpha)], arr, zi=zi)
        return out.astype(np.float32), zf
    except Exception:
        low = np.empty_like(arr)
        acc = float(zi[0]) if zi is not None else 0.0
        for i, x in enumerate(arr):
            acc += alpha * (float(x) - acc)
            low[i] = acc
        return low, ([acc] if zi is not None else None)


# Loudness her speech is levelled to. It used to be 0.34 with a hard limiter that kicked in chunk by chunk:
# speech sat a few dB under full scale and laptop speakers crackled. 0.18 (about 4 dB quieter) leaves real headroom.
_VOICE_RMS = 0.18


def _soft_limit(x):
    """Untouched below 0.72; above it, eased smoothly toward 0.95. The same curve for every sample, so it
    never switches on and off between chunks (that switching was audible as clicks)."""
    import numpy as np
    knee, room = 0.72, 0.23
    a = np.abs(x)
    over = a > knee
    if not over.any():
        return x
    y = x.copy()
    y[over] = np.sign(x[over]) * (knee + room * np.tanh((a[over] - knee) / room))
    return y


# Per-voice tone, applied to what she says (the model only partly copies the tone of a voice sample).
# Each band: (kind, Hz, dB, Q), e.g. "samson": [("peak", 380, 1.5, 0.8)]. Empty: both voices sounded best
# untouched (Samson with EQ here was heard as cold, even when the numbers said warmer).
VOICE_TONE: dict[str, list] = {}


def _voice_tone_sos(sr: int):
    """Biquad sections (RBJ cookbook) for the current voice's tone, or None when it has none."""
    import numpy as np
    if not _use_pocket():
        return None
    bands = VOICE_TONE.get(str(getattr(config, "VOICE", "delilah")).lower())
    if not bands:
        return None
    rows = []
    for kind, f0, db, q in bands:
        a = 10 ** (db / 40)
        w = 2 * np.pi * f0 / sr
        cw, alpha = np.cos(w), np.sin(w) / (2 * q)
        if kind == "peak":
            b = [1 + alpha * a, -2 * cw, 1 - alpha * a]
            d = [1 + alpha / a, -2 * cw, 1 - alpha / a]
        else:
            sq = 2 * np.sqrt(a) * alpha
            s = 1 if kind == "low_shelf" else -1
            b = [a * ((a + 1) - s * (a - 1) * cw + sq), s * 2 * a * ((a - 1) - s * (a + 1) * cw),
                 a * ((a + 1) - s * (a - 1) * cw - sq)]
            d = [(a + 1) + s * (a - 1) * cw + sq, -s * 2 * ((a - 1) + s * (a + 1) * cw),
                 (a + 1) + s * (a - 1) * cw - sq]
        rows.append([*(x / d[0] for x in b), 1.0, d[1] / d[0], d[2] / d[0]])
    return np.array(rows, dtype=np.float64)


class _StreamWarmConditioner:
    """Stateful chunk-by-chunk proximity warmth + smooth voiced AGC. The gain glides across each chunk
    instead of stepping at its edge, so there is nothing at chunk boundaries to hear."""

    def __init__(self, sr: int):
        import numpy as np
        self.sr = sr
        self._zi = np.zeros(1, dtype=np.float64)
        self._gain = 2.1  # calibrated initial gain for Pocket TTS voices
        self._tone = _voice_tone_sos(sr)
        self._tone_zi = np.zeros((len(self._tone), 2)) if self._tone is not None else None

    def process(self, samples):
        import numpy as np
        arr = np.asarray(samples, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return arr
        if self._tone is not None:
            from scipy.signal import sosfilt
            arr, self._tone_zi = sosfilt(self._tone, arr, zi=self._tone_zi)
            arr = arr.astype(np.float32)
        low, self._zi = _lowpass_220(arr, self.sr, zi=self._zi)
        warmed = arr + 0.18 * low
        rms = float(np.sqrt(np.mean(warmed * warmed)))
        start = self._gain
        if rms > 0.014:
            target_g = max(0.8, min(6.0, _VOICE_RMS / rms))
            k = 0.35 if target_g < self._gain else 0.18
            self._gain += k * (target_g - self._gain)
        ramp = np.linspace(start, self._gain, arr.size, dtype=np.float32)
        return _soft_limit((warmed * ramp).astype(np.float32))


def _warm_voice(samples, sr: int):
    """Add subtle close-mic low-end warmth (~220 Hz) and gentle peak headroom."""
    import numpy as np
    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        return arr
    tone = _voice_tone_sos(sr)
    if tone is not None:
        from scipy.signal import sosfilt
        arr = sosfilt(tone, arr).astype(np.float32)
    low, _ = _lowpass_220(arr, sr)
    warmed = arr + 0.18 * low
    rms = float(np.sqrt(np.mean(warmed * warmed)))
    if rms > 1e-4:
        gain = min(_VOICE_RMS * 1.05 / rms, 30.0)
        warmed = warmed * gain
    return _soft_limit(warmed.astype(np.float32))


def _quiet_pauses(samples, sr: int, below_db: float = 34.0, max_cut_db: float = 14.0):
    """Gently turn down the hiss between words (a soft downward expander). Pocket copies the faint
    room noise of the voice sample, and the loudness boost makes it audible; this keeps words
    untouched (50 ms hold, smooth fades) and only lowers what sits far below the speech."""
    import numpy as np
    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    n = max(1, int(sr * 0.01))
    if arr.size < n * 20:
        return arr
    fr = arr[:arr.size // n * n].reshape(-1, n)
    e = 10 * np.log10((fr * fr).mean(1) + 1e-12)
    thr = np.percentile(e, 95) - below_db
    # how far below the threshold each 10 ms frame is -> cut (1 dB per dB below, capped)
    cut = np.clip(thr - e, 0, max_cut_db)
    hold = 5                                            # 50 ms: don't touch word tails
    keep = np.convolve((cut == 0).astype(float), np.ones(2 * hold + 1), "same") > 0
    cut[keep] = 0
    g = 10 ** (-cut / 20)
    for i in range(1, g.size):                          # slow fade down, fast back up
        g[i] = max(g[i], g[i - 1] * 0.82) if g[i] < g[i - 1] else g[i]
    gs = np.interp(np.arange(arr.size), np.arange(g.size) * n + n / 2, g).astype(np.float32)
    return arr * gs


def _pad_samples(samples, sr: int):
    """Prepend 240 ms of inaudible -78 dBFS dither to wake PipeWire/DAC before the first word."""
    import numpy as np
    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    lead = np.random.default_rng(42).uniform(-1.2e-4, 1.2e-4, size=int(sr * 0.24)).astype(np.float32)
    tail = np.zeros(int(sr * 0.08), dtype=np.float32)
    return np.concatenate([lead, arr, tail])


_KOKORO_PHONEME_OVERRIDES = {
    "Mm-hmm?": "məhˈm?",
    "Mm-hmm.": "məhˈm.",
    "Mm-hmm": "məhˈm",
}


def _synthesize_to_wav(text: str, out_path: str, emotion: str = ""):
    import emotion_voice
    emo, clean_text = emotion_voice.resolve_emotion(text, emotion)
    text = _say_numbers(clean_text or text)
    if _use_pocket():
        import soundfile as sf
        import numpy as np
        import re as _re
        model = _get_pocket()
        state, has_custom = _get_pocket_voice_state_ex(model, emotion=emo)
        pieces = [p for sent in _re.split(r"(?<=[.!?])\s+", text.strip()) for p in _split_long_for_tts(sent)]
        parts = []
        fade = int(model.sample_rate * 0.006)              # 6 ms in/out: no click where pieces join
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
        for p in pieces or [text]:
            x = model.generate_audio(state, p).detach().cpu().numpy().reshape(-1).astype(np.float32)
            if len(pieces) > 1 and x.size > 2 * fade:
                x[:fade] *= ramp
                x[-fade:] *= ramp[::-1]
            parts.append(x)
        samples = np.concatenate(parts) if parts else np.zeros(1, np.float32)
        warmed = _quiet_pauses(_warm_voice(samples, model.sample_rate), model.sample_rate)
        if emo != "neutral":
            warmed = emotion_voice.StreamingEmotionShaper(model.sample_rate, emo, has_custom_clip=has_custom).process(warmed)
        sf.write(out_path, _pad_samples(warmed, model.sample_rate), model.sample_rate, subtype="PCM_16")
        return
    if _use_kokoro():
        import soundfile as sf
        k = _get_kokoro()
        voice = _resolve_kokoro_voice(k, config.KOKORO_VOICE_NAME)
        stripped = text.strip()
        phonemes = _KOKORO_PHONEME_OVERRIDES.get(stripped)
        samples, sr = k.create(
            phonemes if phonemes else text,
            voice=voice,
            speed=float(config.VOICE_SPEED),
            lang="en-us",
            is_phonemes=bool(phonemes),
            sentence_pause=0.32,
            clause_pause=0.14,
        )
        warmed = _warm_voice(samples, sr)
        if emo != "neutral":
            warmed = emotion_voice.StreamingEmotionShaper(sr, emo, has_custom_clip=False).process(warmed)
        sf.write(out_path, _pad_samples(warmed, sr), sr, subtype="PCM_16")
        return
    if _engine() == "system" and _system_to_wav(text, out_path):
        return
    p = _get_piper()
    if p is not None:
        with wave.open(out_path, "wb") as wf:
            p.synthesize_wav(text, wf, syn_config=_syn_config())
        try:
            import soundfile as sf
            arr, sr = sf.read(out_path, dtype="float32")
            warmed = _warm_voice(arr, sr)
            if emo != "neutral":
                warmed = emotion_voice.StreamingEmotionShaper(sr, emo, has_custom_clip=False).process(warmed)
            sf.write(out_path, _pad_samples(warmed, sr), sr, subtype="PCM_16")
        except Exception:
            pass


def _wav_path(phrase: str, voice_spec: str | None = None) -> Path:
    if _use_pocket():
        engine = f"pocket:{_voice_key(voice_spec or config.pocket_voice())}"
    elif _use_kokoro():
        engine = f"kokoro:{config.KOKORO_VOICE_NAME}"
    elif _engine() == "system":
        engine = "system"
    else:
        engine = f"piper:{config.PIPER_VOICE.name}"
    key = f"v6:{engine}:{config.VOICE_SPEED}:{phrase}"
    h = hashlib.md5(key.encode()).hexdigest()[:8]
    return CLIPS_DIR / f"wake_{h}.wav"


def ensure_wake_clips():
    """Pre-render all static clips and prune stale WAVs from older engines/speeds."""
    CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    all_phrases = (
        list(config.WAKE_REPLIES)
        + list(config.WORKING_REPLIES)
        + list(config.LOCAL_SEARCH_REPLIES)
        + list(config.CANCEL_REPLIES)
        + [g for gs in config.GREETINGS.values() for g in gs]
        + [config.UNSURE_PROMPT, config.REFUSE_PROMPT, config.DICTATE_START_REPLY]
    )
    # keep every installed voice's clips, so answering to "Samson" then "Delilah" doesn't re-render them each time
    specs = {config.pocket_voice(), str(config.POCKET_VOICE)} | {str(p) for p in config.ALT_VOICES.values() if p.exists()}
    active_names = {_wav_path(p, s).name for p in all_phrases for s in specs}
    for old in CLIPS_DIR.glob("wake_*.wav"):
        if old.name not in active_names:
            old.unlink(missing_ok=True)

    missing = [p for p in all_phrases if not _wav_path(p).exists()]
    if not missing or (not _use_pocket() and not _use_kokoro() and not config.PIPER_VOICE.exists()):
        return
    with _lock:
        for phrase in missing:
            out = _wav_path(phrase)
            _synthesize_to_wav(phrase, str(out))


def set_voice(name: str) -> bool:
    """Speak as `name` ("delilah" or "samson") from now until another name is called; not saved to settings.
    Returns True if the voice changed."""
    name = name.lower()
    if name == str(getattr(config, "VOICE", "delilah")).lower():
        return False
    config.VOICE = name
    print(f"[voice] now speaking as {name}: {config.pocket_voice()}", flush=True)
    threading.Thread(target=ensure_wake_clips, daemon=True, name="wake-clips").start()   # this voice's replies
    return True


_last_playback_end_ts = 0.0


def time_since_playback_end() -> float:
    """Seconds elapsed since speaker playback most recently completed."""
    if _last_playback_end_ts <= 0.0:
        return 999.0
    return max(0.0, time.monotonic() - _last_playback_end_ts)


def is_speaking() -> bool:
    """True while Delilah is synthesizing, speaking, or within the room-echo tail window."""
    if _synthesizing > 0:
        return True
    if _proc is not None and _proc.poll() is None:
        return True
    return time.time() < _speaking_until


def playback_active_for() -> float:
    """Seconds of active sentence speech currently playing (>0 only while TTS audio is audible)."""
    if _proc is not None and _proc.poll() is None and _playback_started_at > 0.0:
        return max(0.0, time.monotonic() - _playback_started_at)
    return 0.0


def wait_until_silent(tail_sec: float = 0.45):
    """Block until any active synthesis + paplay process exits, plus room-reverb tail."""
    global _speaking_until
    deadline = time.time() + 15.0
    while time.time() < deadline:
        if _synthesizing <= 0 and (_proc is None or _proc.poll() is not None):
            break
        time.sleep(0.03)
    if tail_sec > 0:
        _speaking_until = max(_speaking_until, time.time() + tail_sec)
        time.sleep(tail_sec)


def stop_speaking(clear_queue: bool = False):
    """Immediately stop any active speech playback (and optionally clear queued items)."""
    global _proc, _speaking_until, _playback_started_at
    _stream_abort_ev.set()
    _playback_started_at = 0.0
    if clear_queue:
        while True:
            try:
                _speech_q.get_nowait()
                _speech_q.task_done()
            except queue.Empty:
                break
    _speaking_until = 0.0
    if _proc and _proc.poll() is None:
        try:
            _proc.terminate()
        except Exception:
            pass
    _proc = None
    set_audio_levels([0.0, 0.0, 0.0, 0.0])
    try:
        import lipsync
        lipsync.TIMELINE.clear()
    except Exception:
        pass
    _notify_voice("idle", "")


def _play_random_clip(phrases) -> float:
    global _proc, _speaking_until
    if _is_silent():
        return 0.0
    rem = _ui_until - time.time()
    if rem > 0:
        time.sleep(min(rem, 0.55))
    stop_speaking()
    pairs = [(p, _wav_path(p)) for p in phrases if _wav_path(p).exists()]
    if not pairs:
        return 0.0
    phrase, clip = random.choice(pairs)
    try:
        with wave.open(str(clip), "rb") as wf:
            dur = wf.getnframes() / float(wf.getframerate())
    except Exception:
        dur = 0.6
    _speaking_until = time.time() + dur + 0.55
    _proc = subprocess.Popen(_play_cmd(str(clip)),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _track_wav_levels(str(clip), _proc, text=str(phrase))
    return dur


UI_DIR = config.BASE / "sounds" / "ui"
_last_greeting = {"part": None, "date": None}


def play_ui(name: str, wait: bool = False):
    """Play a UI sound from sounds/ui (wake, success, error, reminder, alarm, ...)."""
    global _ui_until
    if not name or not config.UI_SOUNDS or _is_silent():
        return
    path = UI_DIR / f"{name}.wav"
    if not path.exists():
        return
    try:
        try:
            with wave.open(str(path), "rb") as wf:
                dur = wf.getnframes() / float(wf.getframerate())
        except Exception:
            dur = 0.45
        p = subprocess.Popen(["paplay", f"--volume={int(65536 * config.UI_SOUND_VOLUME)}", str(path)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if wait:
            p.wait(timeout=3)
            _ui_until = 0.0
        else:
            _ui_until = max(_ui_until, time.time() + min(dur * 0.78, 0.55))
    except Exception:
        pass


def _greeting_phrases():
    """Greeting for the first wake of each part of the day, else None."""
    import datetime as _dt
    now = _dt.datetime.now()
    part = "morning" if 5 <= now.hour < 12 else "afternoon" if 12 <= now.hour < 17 else "evening" if now.hour >= 17 else None
    if not part or (_last_greeting["part"] == part and _last_greeting["date"] == now.date()):
        return None
    _last_greeting.update(part=part, date=now.date())
    return config.GREETINGS.get(part)


def play_wake_reply() -> float:
    """Wake chime, then a random feminine wake reply (or a time-of-day greeting)."""
    global _speaking_until, _proc
    if getattr(config, "PAUSE_MEDIA_ON_WAKE", True):
        # Pause videos/music while the user gives the command, like a smart speaker: echo
        # cancelling can't fully separate a loud video from a voice talking over it.
        # _media_on_idle resumes it once she is done listening and speaking.
        def _pause_for_command():
            _media_on_speaking()
            _media_on_idle()
        threading.Thread(target=_pause_for_command, daemon=True).start()
    if config.UI_SOUNDS and config.BEEP_ON_WAKE:
        _speaking_until = time.time() + 0.65
        play_ui("wake")
    dur = _play_random_clip(_greeting_phrases() or config.WAKE_REPLIES)
    if dur > 0:
        return dur
    if config.BEEP_ON_WAKE and Path(config.WAKE_SOUND).exists():
        _speaking_until = time.time() + 0.45
        _proc = subprocess.Popen(_play_cmd(config.WAKE_SOUND),
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return 0.25
    return 0.0


def play_working_reply() -> float:
    return _play_random_clip(config.WORKING_REPLIES)


def play_local_search_reply() -> float:
    return _play_random_clip(config.LOCAL_SEARCH_REPLIES)


def play_unsure_reply() -> float:
    return _play_random_clip([config.UNSURE_PROMPT])


def play_refuse_reply() -> float:
    return _play_random_clip([config.REFUSE_PROMPT])


def play_cancel_reply() -> float:
    return _play_random_clip(config.CANCEL_REPLIES)


def play_dictate_start_reply() -> float:
    return _play_random_clip([config.DICTATE_START_REPLY])


_EMOJI_MAP = {
    "😂": "laughing", "🤣": "rolling laughing", "😭": "crying", "😢": "sad face",
    "😊": "smiling face", "😁": "grinning", "😄": "happy face", "😉": "winking face",
    "😍": "heart eyes", "🥰": "smiling with hearts", "😘": "blowing a kiss", "😎": "cool face",
    "🤔": "thinking", "🙄": "eye roll", "😴": "sleeping", "🥳": "partying",
    "🤯": "mind blown", "😱": "shocked", "😡": "angry", "🤬": "furious",
    "🥺": "pleading", "💔": "broken heart", "❤️": "heart", "❤": "heart",
    "🧡": "orange heart", "💛": "yellow heart", "💚": "green heart", "💙": "blue heart",
    "💜": "purple heart", "🖤": "black heart", "🔥": "fire", "✨": "sparkles",
    "💯": "one hundred", "👍": "thumbs up", "👎": "thumbs down", "👏": "clapping",
    "🙏": "praying hands", "🤝": "handshake", "💪": "flexing", "👀": "eyes",
    "💀": "skull", "🎉": "party popper", "🎊": "confetti", "🚀": "rocket",
    "⚡": "lightning", "☀️": "sun", "☀": "sun", "🌧️": "rain", "🌧": "rain",
    "✅": "check mark", "❌": "cross mark", "⚠️": "warning", "⚠": "warning",
    "⏰": "alarm", "📅": "calendar", "🎵": "music", "🎶": "music notes",
    "📩": "", "📌": "", "⏱": "", "✦": "",
}
_EMOJI_SKIP = {"\ufe0f", "\ufe0e", "\u200d", "\U0001f3fb", "\U0001f3fc", "\U0001f3fd", "\U0001f3fe", "\U0001f3ff"}


def _emoji_to_words(text: str) -> str:
    """Convert Unicode emojis into natural spoken words, collapsing repeats (e.g. '3 laughing emojis')."""
    import unicodedata

    def _is_emoji_cp(ch: str) -> bool:
        cp = ord(ch)
        return (
            0x1F300 <= cp <= 0x1FAFF
            or 0x2600 <= cp <= 0x27BF
            or 0x2300 <= cp <= 0x23FF
            or ch in _EMOJI_MAP
        )

    def _name_for(ch: str) -> str:
        if ch in _EMOJI_MAP:
            return _EMOJI_MAP[ch]
        try:
            nm = unicodedata.name(ch).lower()
        except ValueError:
            return ""
        for noise in ("heavy ", "black ", "white ", "medium ", " sign", " symbol", "face with "):
            nm = nm.replace(noise, " ")
        return " ".join(nm.split())

    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in _EMOJI_SKIP:
            i += 1
            continue
        if _is_emoji_cp(ch):
            base = ch
            count = 1
            j = i + 1
            while j < n:
                if text[j] in _EMOJI_SKIP:
                    j += 1
                    continue
                if text[j] == base:
                    count += 1
                    j += 1
                    continue
                break
            spoken = _name_for(base)
            if spoken:
                if count > 1:
                    phrase = f"{count} {spoken} emojis"
                else:
                    phrase = spoken
                out.append(f" {phrase} ")
            i = j
        else:
            out.append(ch)
            i += 1
    return " ".join("".join(out).split())


_URL_RE = None


def _urls_to_words(text: str) -> str:
    """Replace raw URLs with natural spoken descriptions instead of reading letter-by-letter."""
    import re
    import urllib.parse
    global _URL_RE
    if _URL_RE is None:
        _URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"')]+", re.I)

    _FRIENDLY = {
        "instagram.com": "an Instagram link",
        "youtube.com": "a YouTube link",
        "youtu.be": "a YouTube link",
        "github.com": "a GitHub link",
        "x.com": "an X link",
        "twitter.com": "a Twitter link",
        "reddit.com": "a Reddit link",
        "linkedin.com": "a LinkedIn link",
        "tiktok.com": "a TikTok link",
        "facebook.com": "a Facebook link",
        "whatsapp.com": "a WhatsApp link",
        "t.me": "a Telegram link",
        "docs.google.com": "a Google Docs link",
        "drive.google.com": "a Google Drive link",
    }

    def _sub(m):
        raw = m.group(0).rstrip(".,;:!?")
        u = raw if raw.lower().startswith(("http://", "https://")) else f"https://{raw}"
        host = (urllib.parse.urlparse(u).netloc or "").lower()
        if host.startswith("www."):
            host = host[4:]
        if host in _FRIENDLY:
            return _FRIENDLY[host]
        for dom, label in _FRIENDLY.items():
            if host.endswith("." + dom):
                return label
        return f"a link to {host}" if host else "a link"

    return _URL_RE.sub(_sub, text)


_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
         "seventeen eighteen nineteen").split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
_SCALES = ((10 ** 12, "trillion"), (10 ** 9, "billion"), (10 ** 6, "million"), (1000, "thousand"))
_UNIT_WORDS = {"₦": "naira", "$": "dollars", "£": "pounds", "€": "euros"}
_NUM_RE = None


def _int_words(n: int) -> str:
    """1658200 -> 'one million six hundred fifty-eight thousand two hundred'. No 'and' and no commas, so the
    piece splitter never breaks a number in two."""
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("-" + _ONES[n % 10] if n % 10 else "")
    if n < 1000:
        return _ONES[n // 100] + " hundred" + (" " + _int_words(n % 100) if n % 100 else "")
    for size, name in _SCALES:
        if n >= size:
            return _int_words(n // size) + " " + name + (" " + _int_words(n % size) if n % size else "")
    return str(n)


def _say_numbers(text: str) -> str:
    """Spell out the numbers a speech engine gets wrong, just before it speaks them: anything with thousands
    commas ('1,658,200'), money ('₦4,400', '₦950k', '$1.2m') and long plain numbers. The engine was reading
    '1,658,200' as 'one thousand ... two hundred'. Years, times, phone numbers and small numbers are left alone."""
    import re
    global _NUM_RE
    if _NUM_RE is None:
        _NUM_RE = re.compile(r"(?<![\w.,:/+\-])([₦$£€])?\s?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(k|m|bn|b)?(?![\w:/]|[.,]\d|-\d)",
                             re.I)

    def sub(m):
        sym, whole, frac, suffix = m.group(1), m.group(2), m.group(3), (m.group(4) or "").lower()
        digits = whole.replace(",", "")
        grouped = "," in whole
        if suffix and not sym:                       # '5m' could be minutes or metres: only money gets k/m read out
            return m.group(0)
        if not (sym or grouped or (5 <= len(digits) <= 9 and digits[0] != "0")):
            return m.group(0)
        if len(digits) > 15 or (digits[0] == "0" and len(digits) > 1):
            return m.group(0)
        words = _int_words(int(digits))
        if frac and frac.strip(".0"):
            words += " point " + " ".join(_ONES[int(d)] for d in frac[1:].rstrip("0"))
        if suffix:
            words += {"k": " thousand", "m": " million", "bn": " billion", "b": " billion"}[suffix]
        if sym:
            unit = _UNIT_WORDS[sym]
            if words == "one" and unit != "naira":
                unit = unit[:-1]
            if not re.match(r"\s*" + unit[:4], text[m.end():], re.I):      # '₦500 naira' -> not 'naira naira'
                words += " " + unit
        return words

    return _NUM_RE.sub(sub, text)


def _clean_for_speech(text: str) -> str:
    """Turn bulleted/multiline display text, URLs & emojis into natural spoken phrasing."""
    import re
    lines = [re.sub(r"^\s*(?:[•\-\*]|\d+[.)])\s+", "", ln.strip()) for ln in text.splitlines()]
    lines = [_emoji_to_words(_urls_to_words(ln)) for ln in lines]
    lines = [ln for ln in lines if ln]
    if not lines:
        return ""
    if len(lines) == 1:
        return lines[0]
    out = []
    for ln in lines:
        if ln[-1] not in ".!?:;":
            ln += ","
        out.append(ln)
    return " ".join(out).rstrip(",") + "."


def _split_clauses_text(text: str) -> list[str]:
    """Split cleaned spoken text into natural sentence/clause chunks for low-latency streaming."""
    import re
    s = _clean_for_speech(text)
    if not s:
        return []
    # Split after sentence-ending punctuation (avoiding decimals like 3.5 or initials)
    raw_sents = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'“])", s)
    out: list[str] = []
    for sent in raw_sents:
        sent = sent.strip()
        if not sent:
            continue
        # If the very first chunk is long (>55 chars), split once on a natural clause/phrase boundary
        if not out and len(sent) > 55:
            m = (
                re.search(r"^(.{22,65}?[,;—:])\s+(.+)$", sent)
                or re.search(r"^(.{24,65}?)\s+((?:that|which|because|while|where|when|and|but|so|with)\s+.+)$", sent, re.I)
            )
            if m:
                out.append(m.group(1).strip())
                out.append(m.group(2).strip())
                continue
        out.append(sent)
    return out


def _iter_stream_clauses(token_iter, on_text=None, emotion_box: dict | None = None):
    """Consume streamed LLM tokens, strip/capture [emotion] tags, update display via on_text, and yield speakable clauses early."""
    import re
    import emotion_voice
    full_buf = ""
    pending = ""
    first_emitted = False
    last_text_at = 0.0
    parser = emotion_voice.StreamEmotionParser()
    sent_re = re.compile(r"^(.*?[.!?])(?:\s+(.*)|$)", re.S)
    clause_re = re.compile(r"^(.{18,75}?[,;—:])\s+(.+)$", re.S)
    phrase_re = re.compile(
        r"^(.{20,68}?)\s+((?:that|which|because|while|where|when|although|though|and|but|so|with)\s+.+)$",
        re.S | re.I,
    )

    for raw_tok in token_iter:
        if _stream_abort_ev.is_set():
            return
        if not raw_tok:
            continue
        tok = parser.feed(raw_tok)
        if emotion_box is not None and parser.emotion and not emotion_box.get("emotion"):
            emotion_box["emotion"] = parser.emotion
        if not tok:
            continue
        full_buf += tok
        pending += tok
        now_t = time.monotonic()
        if on_text and (now_t - last_text_at >= 0.08):
            last_text_at = now_t
            try:
                on_text(full_buf.strip())
            except Exception:
                pass

        while True:
            # Newline boundary
            if "\n" in pending:
                head, tail = pending.split("\n", 1)
                cleaned = _clean_for_speech(head)
                pending = tail
                if cleaned:
                    first_emitted = True
                    yield cleaned
                continue
            # Immediate sentence boundary (. ! ?)
            m = sent_re.match(pending)
            if m and len(m.group(1).strip()) >= 6 and not re.search(r"(?:\b(?:Mr|Mrs|Ms|Dr|St|vs)|\d)\.$", m.group(1)):
                cleaned = _clean_for_speech(m.group(1))
                pending = m.group(2) or ""
                if cleaned:
                    first_emitted = True
                    yield cleaned
                continue
            # Early first-clause flush (, ; : — or natural conjunction) for sub-200ms speech trigger
            if not first_emitted and len(pending) >= 18:
                mc = clause_re.match(pending) or (phrase_re.match(pending) if len(pending) >= 28 else None)
                if mc:
                    cleaned = _clean_for_speech(mc.group(1))
                    pending = mc.group(2)
                    if cleaned:
                        first_emitted = True
                        yield cleaned
                    continue
            break

    tail_tok = parser.flush()
    if emotion_box is not None and parser.emotion and not emotion_box.get("emotion"):
        emotion_box["emotion"] = parser.emotion
    if tail_tok:
        full_buf += tail_tok
        pending += tail_tok
    if on_text and full_buf.strip() and not _stream_abort_ev.is_set():
        try:
            on_text(full_buf.strip())
        except Exception:
            pass
    rem = _clean_for_speech(pending)
    if rem and not _stream_abort_ev.is_set():
        yield rem


def _raw_pcm_cmd(sr: int) -> list[str]:
    """Low-latency raw s16le mono PipeWire/PulseAudio playback pipe."""
    if shutil.which("paplay"):
        # 120 ms at the sound server: enough to ride out a busy moment without running dry (which crackles)
        return ["paplay", "--raw", "--format=s16le", f"--rate={sr}", "--channels=1", "--latency-msec=120"]
    return ["pw-cat", "-p", "--format", "s16", "--rate", str(sr), "--channels", "1", "-"]


def _speak_pocket_stream(clauses_iter, display_text: str = "", on_done=None, on_start=None, ui_sound: str = "",
                         cache_path: Path | None = None, emotion: str = "", emotion_box: dict | None = None):
    """Stream Pocket TTS frames directly into a single raw PCM pipe (~225 ms TTFA, zero inter-clause gaps)."""
    import numpy as np
    import emotion_voice
    global _proc, _speaking_until, _synthesizing, _playback_started_at
    aborted = False
    proc = None
    synth_marked = True
    lip_sid = None
    pcm_record: list[bytes] | None = [] if cache_path is not None else None
    _stream_abort_ev.clear()
    with _synth_lock:
        _synthesizing += 1
    try:
        with _lock:
            model = _get_pocket()
        sr = int(model.sample_rate)
        cond = _StreamWarmConditioner(sr)
        state = None
        shaper = None
        active_emo = emotion_voice.normalize_emotion(emotion) if emotion else ""
        first_frame = True
        t_stream_start = 0.0
        samples_written = 0
        gen_speed = None          # seconds of voice made per second of work, learned as she goes

        def _emit(warm_f32) -> bool:
            """Send one piece to the speaker, staying at most 1.2 s ahead of it. False if she was stopped."""
            nonlocal samples_written, t_stream_start
            if proc is None or proc.poll() is not None or proc.stdin is None:
                return False
            audio_ahead = (samples_written / sr) - (time.monotonic() - t_stream_start)
            if audio_ahead < 0:
                # the speaker had run out (a deliberate pause between sentences): playback restarts now
                t_stream_start += -audio_ahead
            elif audio_ahead > 1.2:
                end_w = time.monotonic() + audio_ahead - 1.0
                while time.monotonic() < end_w:
                    if _stream_abort_ev.is_set() or proc.poll() is not None:
                        return False
                    time.sleep(max(0.0, min(0.03, end_w - time.monotonic())))
            pcm_i16 = np.clip(warm_f32 * 32767.0, -32768, 32767).astype(np.int16)
            pcm_bytes = pcm_i16.tobytes()
            if pcm_record is not None:
                pcm_record.append(pcm_bytes)
            if lip_sid is not None:
                try:
                    import lipsync
                    lipsync.TIMELINE.push(pcm_i16.astype(np.float32) / 32767.0, samples_written)
                except Exception:
                    pass
            try:
                proc.stdin.write(pcm_bytes)
                proc.stdin.flush()
            except (BrokenPipeError, OSError):
                return False
            _queue_levels(_levels_from_samples(warm_f32, scale=2.2), t_stream_start + samples_written / sr)
            samples_written += pcm_i16.size
            return True

        # Each piece is captioned as written ("1,658,200 naira") but spoken with its numbers spelt out; a piece
        # that grows too long once spelt out is spoken in parts under the one caption.
        pieces_iter = ((part, piece if j == 0 else None)
                       for c in clauses_iter for piece in _split_long_for_tts(c)
                       for j, part in enumerate(_split_long_for_tts(_say_numbers(piece)) or [piece]))
        for clause_idx, (clause, caption) in enumerate(pieces_iter):
            if _stream_abort_ev.is_set():
                aborted = True
                break
            if not clause.strip():
                continue
            if state is None:
                emo_pick = active_emo or (emotion_box.get("emotion", "") if emotion_box else "") or emotion_voice.infer_emotion(caption or clause)
                active_emo = emotion_voice.normalize_emotion(emo_pick)
                with _lock:
                    state, has_custom = _get_pocket_voice_state_ex(model, emotion=active_emo)
                shaper = emotion_voice.StreamingEmotionShaper(sr, active_emo, has_custom_clip=has_custom)
            # Estimate max tokens generously from clause length so long sentences never clip
            est_tokens = max(55, min(260, int(len(clause.split()) * 4.5) + 30))
            clause_stop = threading.Event()
            clause_started = False
            # Hold a sentence back until enough of it is made that the rest will arrive before the speaker
            # needs it. On a quiet machine that is at once; when the computer is busy she pauses briefly
            # between sentences instead of breaking up in the middle of a word.
            held: list = []
            released = False
            got = 0.0                          # seconds of this sentence made so far
            gen_t = 0.0                        # time spent making them, after the first piece
            est_total = max(1.0, len(clause.split()) * 0.40)
            t_req = time.monotonic()
            with _lock:
                try:
                    frame_iter = model.generate_audio_stream(
                        state, clause, max_tokens=est_tokens, copy_state=True, stop=clause_stop
                    )
                    for chunk_tensor in frame_iter:
                        took = time.monotonic() - t_req
                        if _stream_abort_ev.is_set():
                            clause_stop.set()
                            aborted = True
                            break
                        raw_f32 = chunk_tensor.detach().cpu().numpy()
                        if raw_f32.size == 0:
                            t_req = time.monotonic()
                            continue
                        if got > 0:
                            gen_t += took
                        got += raw_f32.size / sr
                        warm_f32 = cond.process(raw_f32)
                        if shaper is not None:
                            warm_f32 = shaper.process(warm_f32)

                        if first_frame:
                            first_frame = False
                            if ui_sound:
                                play_ui(ui_sound, wait=True)
                            rem_ui = _ui_until - time.time()
                            if rem_ui > 0:
                                time.sleep(min(rem_ui, 0.55))
                            if on_start:
                                try:
                                    on_start()
                                except Exception:
                                    pass
                            proc = subprocess.Popen(
                                _raw_pcm_cmd(sr),
                                stdin=subprocess.PIPE,
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                            )
                            _proc = proc
                            t_stream_start = time.monotonic()
                            _playback_started_at = t_stream_start
                            _speaking_until = time.time() + 45.0
                            try:
                                import lipsync
                                lip_sid = lipsync.TIMELINE.begin(sr, t_stream_start)
                            except Exception:
                                lip_sid = None
                            _notify_voice("speaking", display_text)
                            with _synth_lock:
                                _synthesizing = max(0, _synthesizing - 1)
                            synth_marked = False
                            # Prepend 25 ms inaudible DAC-wake dither once at start of stream (sub-200ms TTFA)
                            lead = np.random.default_rng(42).uniform(-1.2e-4, 1.2e-4, size=int(sr * 0.025)).astype(np.float32)
                            warm_f32 = np.concatenate([lead, warm_f32])

                        if not clause_started:
                            clause_started = True
                            if lip_sid is not None:
                                try:
                                    import lipsync
                                    lipsync.TIMELINE.begin_clause(clause)
                                except Exception:
                                    pass
                            if caption:
                                _notify_clause(caption)
                                _record_spoken(caption)

                        held.append(warm_f32)
                        if not released:
                            first_piece = held[0].size / sr
                            speed = gen_speed if gen_speed is not None else (
                                (got - first_piece) / gen_t if gen_t > 0.1 else None)
                            if speed is not None:
                                if speed >= 1.25:
                                    released = True        # comfortably faster than she speaks
                                else:
                                    spare = max(0.0, (samples_written / sr) - (time.monotonic() - t_stream_start))
                                    released = spare + got >= max(0.0, est_total - got) / max(speed, 0.2) + 0.25
                                    if released and spare < 0.05 and samples_written:
                                        print(f"[voice] computer busy (voice at {speed:.2f}x): short pause "
                                              f"before \"{clause[:30]}\"", flush=True)
                        if released:
                            for piece in held:
                                if not _emit(piece):
                                    clause_stop.set()
                                    aborted = True
                                    break
                            held.clear()
                            if aborted:
                                break
                        t_req = time.monotonic()
                    for piece in ([] if aborted else held):   # the end of a sentence that was held back
                        if not _emit(piece):
                            aborted = True
                            break
                    held.clear()
                    if gen_t > 0.2 and got > 0.3:
                        rate = got / gen_t
                        gen_speed = rate if gen_speed is None else 0.5 * gen_speed + 0.5 * rate
                finally:
                    clause_stop.set()

            if aborted:
                break
            # Brief 80 ms natural breath between clauses on the same open stream
            if proc is not None and proc.poll() is None and proc.stdin is not None:
                breath = np.zeros(int(sr * 0.08), dtype=np.int16)
                try:
                    proc.stdin.write(breath.tobytes())
                    samples_written += breath.size
                except (BrokenPipeError, OSError):
                    aborted = True
                    break

        if lip_sid is not None:
            try:
                import lipsync
                lipsync.TIMELINE.end()
            except Exception:
                pass

        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            if not aborted and not _stream_abort_ev.is_set():
                # Wait for remaining buffered samples in PipeWire + room-echo tail (never cap at 10s!)
                rem_play = (samples_written / sr) - (time.monotonic() - t_stream_start)
                if rem_play > 0:
                    end_p = time.monotonic() + min(rem_play, 180.0)
                    while time.monotonic() < end_p and proc.poll() is None and not _stream_abort_ev.is_set():
                        time.sleep(max(0.0, min(0.04, end_p - time.monotonic())))
                # Wait for paplay/pw-play to fully drain its hardware DAC buffer before releasing mic
                wait_end = time.monotonic() + 15.0
                while proc.poll() is None and not _stream_abort_ev.is_set() and time.monotonic() < wait_end:
                    time.sleep(0.03)
                if proc.poll() is None:
                    try:
                        proc.terminate()
                    except Exception:
                        pass
                set_audio_levels([0.0, 0.0, 0.0, 0.0])
                rc = proc.poll()
                _record_spoken(display_text)
                aborted = aborted or (rc not in (0, None)) or _stream_abort_ev.is_set()
            else:
                if proc.poll() is None:
                    try:
                        proc.terminate()
                    except Exception:
                        pass
                _record_spoken(display_text)
            global _last_playback_end_ts
            _last_playback_end_ts = time.monotonic()
            if not aborted:
                if pcm_record and cache_path is not None and not _stream_abort_ev.is_set():
                    _save_tts_cache(cache_path, pcm_record, sr)
                _speaking_until = time.time() + 0.65
                time.sleep(0.65)
            else:
                _speaking_until = time.time() + 0.35
    except Exception as e:
        print(f"[voice] stream error: {e}", flush=True)
        _record_spoken(display_text)
        _speaking_until = time.time() + 0.35
    finally:
        _playback_started_at = 0.0
        set_audio_levels([0.0, 0.0, 0.0, 0.0])
        if lip_sid is not None and (aborted or _stream_abort_ev.is_set()):
            try:
                import lipsync
                lipsync.TIMELINE.clear(lip_sid)
            except Exception:
                pass
        if synth_marked:
            with _synth_lock:
                _synthesizing = max(0, _synthesizing - 1)
        if _synthesizing <= 0 and (_proc is None or _proc.poll() is not None):
            _notify_voice("idle", "")
        if on_done and not aborted and not _stream_abort_ev.is_set():
            try:
                on_done()
            except Exception:
                pass


def _speak_blocking(text: str = "", spoken: str = "", on_done=None, on_start=None,
                    ui_sound: str = "", token_iter=None, on_text=None, emotion: str = ""):
    """Synthesize and play one utterance to completion (streams frames when Pocket TTS is active)."""
    import emotion_voice
    emotion_box = {"emotion": emotion_voice.normalize_emotion(emotion) if emotion else ""}
    if _use_pocket():
        cpath = None
        if token_iter is None and spoken and 0 < len(spoken) <= 72:
            emo_for_cache = emotion_box["emotion"] or emotion_voice.infer_emotion(text or spoken)
            cpath = _tts_cache_path(spoken, emotion=emo_for_cache)
            if cpath.is_file():
                _play_cached_wav(cpath, text or spoken, spoken, on_done=on_done, on_start=on_start, ui_sound=ui_sound)
                return
        clauses = (
            _iter_stream_clauses(token_iter, on_text=on_text, emotion_box=emotion_box)
            if token_iter is not None
            else _split_clauses_text(text or spoken)
        )
        _speak_pocket_stream(clauses, display_text=text, on_done=on_done, on_start=on_start,
                             ui_sound=ui_sound, cache_path=cpath, emotion=emotion_box["emotion"], emotion_box=emotion_box)
        return

    # Fallback (Kokoro / Piper): collect tokens if streamed, then synthesize WAV
    if token_iter is not None:
        buf = []
        parser = emotion_voice.StreamEmotionParser()
        for raw_tok in token_iter:
            if _stream_abort_ev.is_set():
                return
            tok = parser.feed(raw_tok)
            if parser.emotion and not emotion_box["emotion"]:
                emotion_box["emotion"] = parser.emotion
            if tok:
                buf.append(tok)
                if on_text:
                    try:
                        on_text("".join(buf).strip())
                    except Exception:
                        pass
        tail_tok = parser.flush()
        if parser.emotion and not emotion_box["emotion"]:
            emotion_box["emotion"] = parser.emotion
        if tail_tok:
            buf.append(tail_tok)
        text = "".join(buf).strip()
        spoken = _clean_for_speech(text)
        if not spoken:
            if on_done:
                on_done()
            return

    global _proc, _speaking_until, _synthesizing, _playback_started_at
    aborted = False
    tmp = None
    synth_done = False
    with _synth_lock:
        _synthesizing += 1
    try:
        with _lock:
            fd, tmp = tempfile.mkstemp(prefix="delilah_", suffix=".wav")
            os.close(fd)
            _synthesize_to_wav(spoken, tmp, emotion=emotion_box["emotion"])
        if ui_sound:
            play_ui(ui_sound, wait=True)
        rem_ui = _ui_until - time.time()
        if rem_ui > 0:
            time.sleep(min(rem_ui, 0.55))
        if on_start:
            try:
                on_start()
            except Exception:
                pass
        _speaking_until = time.time() + 30.0  # bounded until playback completes
        _notify_clause(text or spoken)
        proc = subprocess.Popen(_play_cmd(tmp),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _proc = proc
        _playback_started_at = time.monotonic()
        _track_wav_levels(tmp, proc, text=spoken)
        _record_spoken(text or spoken)
        _notify_voice("speaking", text)
        with _synth_lock:
            _synthesizing = max(0, _synthesizing - 1)
        synth_done = True
        rc = proc.wait()
        _record_spoken(text or spoken)
        aborted = (rc != 0)
        if not aborted:
            _speaking_until = time.time() + 0.65
            time.sleep(0.65)
        else:
            _speaking_until = 0.0
    except Exception:
        _speaking_until = 0.0
    finally:
        _playback_started_at = 0.0
        if not synth_done:
            with _synth_lock:
                _synthesizing = max(0, _synthesizing - 1)
        if _synthesizing <= 0 and (_proc is None or _proc.poll() is not None):
            _notify_voice("idle", "")
        if tmp:
            Path(tmp).unlink(missing_ok=True)
        if on_done and not aborted:
            try:
                on_done()
            except Exception:
                pass


def _speech_worker_loop():
    while True:
        priority, _seq, item = _speech_q.get()
        on_finish = item.pop("on_finish", None)
        try:
            # Wait if user is actively speaking/dictating (for lower-priority proactive items)
            if priority >= 3 and _SPEECH_HOLD_CB:
                while _SPEECH_HOLD_CB():
                    time.sleep(0.2)
            # Ensure any prior playback finished cleanly
            while _proc is not None and _proc.poll() is None:
                time.sleep(0.05)
            _speak_blocking(**item)
        except Exception as e:
            print(f"[voice] worker error: {e}", flush=True)
        finally:
            if on_finish:
                try:
                    on_finish()
                except Exception:
                    pass
            _speech_q.task_done()


def _ensure_speech_worker():
    global _speech_worker_started
    if _speech_worker_started:
        return
    with _speech_worker_lock:
        if not _speech_worker_started:
            threading.Thread(target=_speech_worker_loop, daemon=True).start()
            _speech_worker_started = True


_silent = threading.local()


def set_silent(on: bool):
    """Silence speech made from this thread (a request from your phone: the answer goes back to the phone,
    not out of the laptop's speakers). Callbacks still run, so captions and follow-ups behave the same."""
    _silent.on = bool(on)


def _is_silent() -> bool:
    return getattr(_silent, "on", False)


def carry_silence(fn):
    """Wrap a function that will run on another thread so it stays as silent as the thread that made it."""
    on = _is_silent()

    def run(*a, **k):
        set_silent(on)
        try:
            return fn(*a, **k)
        finally:
            set_silent(False)
    return run


def queue_speak(text: str, on_done=None, on_start=None, priority: int = 5, ui_sound: str = "", emotion: str = ""):
    """Enqueue speech so multiple events (notifications, alarms, replies) play in order without cutting off."""
    import emotion_voice
    emo, clean_text = emotion_voice.resolve_emotion(text, emotion)
    if _is_silent():
        for cb in (on_start, on_done):
            if cb:
                try:
                    cb()
                except Exception:
                    pass
        return
    spoken = _clean_for_speech(clean_text)
    if not spoken:
        if on_done:
            on_done()
        return
    _ensure_speech_worker()
    _speech_q.put((priority, next(_speech_seq), {
        "text": clean_text,
        "spoken": spoken,
        "on_done": on_done,
        "on_start": on_start,
        "ui_sound": ui_sound,
        "emotion": emo,
    }))


def speak_async(text: str, on_done=None, interrupt: bool = False, emotion: str = ""):
    """Synthesize and speak text in order (or interrupt current speech if interrupt=True)."""
    if interrupt:
        stop_speaking(clear_queue=True)
    queue_speak(text, on_done=on_done, priority=2, emotion=emotion)


def preview_emotion(emotion: str, text: str = ""):
    """Speak a short sample line in one of the 6 emotions (`neutral`, `jovial`, `curious`, `stern`, `calm`, `urgent`)."""
    import emotion_voice
    emo = emotion_voice.normalize_emotion(emotion)
    samples = {
        "neutral": "Ready whenever you are.",
        "jovial": "Awesome, that worked on the first try!",
        "curious": "Hmm, interesting — did you want me to look closer at that?",
        "stern": "Hold on. I blocked that because it didn't look safe.",
        "calm": "No worries at all. Take your time, I've got it handled.",
        "urgent": "Heads up! Your timer is up right now.",
    }
    speak_async(text or samples.get(emo, samples["neutral"]), interrupt=True, emotion=emo)


def speak_stream(token_iter, on_text=None, on_done=None, priority: int = 2, interrupt: bool = False,
                 return_status: bool = False, emotion: str = ""):
    """Stream an LLM token iterator into clause-by-clause TTS in real time and return full generated text.

    Producer (LLM token generation) runs in the caller's thread while the speech worker
    consumes tokens from a thread-safe queue and starts speaking the first clause within ~400 ms.
    """
    import emotion_voice
    if _is_silent():
        ans = emotion_voice.strip_emotion_tags("".join(t for t in token_iter if t).strip())
        for cb, arg in ((on_text, ans), (on_done, None)):
            if cb and (ans or arg is None):
                try:
                    cb(ans) if arg is not None else cb()
                except Exception:
                    pass
        return (ans, True) if return_status else ans
    if interrupt:
        stop_speaking(clear_queue=True)
    _stream_abort_ev.clear()
    tok_q: queue.Queue[str | None] = queue.Queue()
    collected: list[str] = []
    started_ev = threading.Event()
    finished_ev = threading.Event()

    def _q_iter():
        while True:
            item = tok_q.get()
            if item is None:
                break
            yield item

    _ensure_speech_worker()
    _speech_q.put((priority, next(_speech_seq), {
        "text": "",
        "spoken": "",
        "token_iter": _q_iter(),
        "on_text": on_text,
        "on_done": on_done,
        "on_start": started_ev.set,
        "on_finish": finished_ev.set,
        "ui_sound": "",
        "emotion": emotion,
    }))

    try:
        for tok in token_iter:
            if tok:
                collected.append(tok)
                tok_q.put(tok)
    finally:
        tok_q.put(None)

    ans = emotion_voice.strip_emotion_tags("".join(collected).strip())
    if ans and not (started_ev.is_set() or finished_ev.is_set() or _stream_abort_ev.is_set()):
        deadline = time.monotonic() + 18.0
        while time.monotonic() < deadline:
            if started_ev.is_set() or finished_ev.is_set() or _stream_abort_ev.is_set():
                break
            time.sleep(0.03)
    was_spoken = bool(started_ev.is_set() or _stream_abort_ev.is_set())
    return (ans, was_spoken) if return_status else ans


if __name__ == "__main__":
    ensure_wake_clips()
    print("Generated:", sorted(p.name for p in CLIPS_DIR.glob("wake_*.wav")))
