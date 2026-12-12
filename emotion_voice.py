"""Adaptive emotional voice engine for Delilah (Pocket-TTS, Kokoro, Piper).

Combines two complementary layers:
1. Multi-emotion Pocket-TTS voice bank: automatically resolves per-emotion
   reference audio prompts (`<emotion>.wav`) when present in the user's or
   repo's `voices/emotions/` folder, letting Pocket-TTS clone both timbre and
   authentic emotional delivery with 0 ms extra latency once cached.
2. Tasteful real-time acoustic prosody & EQ shaping: applies subtle, stateful
   streaming pace/pitch, RBJ biquad tonal EQ, and energy shaping per emotion so
   curiosity, joviality, sternness/anger, calmness, and urgency are immediately
   audible even before custom reference clips are recorded.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

EMOTIONS = ("neutral", "jovial", "curious", "stern", "calm", "urgent")

EMOTION_ALIASES: dict[str, str] = {
    "neutral": "neutral",
    "normal": "neutral",
    "default": "neutral",
    "jovial": "jovial",
    "happy": "jovial",
    "cheerful": "jovial",
    "excited": "jovial",
    "playful": "jovial",
    "amused": "jovial",
    "upbeat": "jovial",
    "joyful": "jovial",
    "friendly": "jovial",
    "curious": "curious",
    "intrigued": "curious",
    "inquisitive": "curious",
    "wonder": "curious",
    "wondering": "curious",
    "thoughtful": "curious",
    "surprised": "curious",
    "stern": "stern",
    "angry": "stern",
    "firm": "stern",
    "serious": "stern",
    "frustrated": "stern",
    "annoyed": "stern",
    "strict": "stern",
    "sharp": "stern",
    "calm": "calm",
    "soft": "calm",
    "gentle": "calm",
    "empathetic": "calm",
    "soothing": "calm",
    "quiet": "calm",
    "reassuring": "calm",
    "warm": "calm",
    "sad": "calm",
    "sorry": "calm",
    "urgent": "urgent",
    "alert": "urgent",
    "warning": "urgent",
    "emergency": "urgent",
    "critical": "urgent",
    "important": "urgent",
}


@dataclass(frozen=True)
class EmotionProfile:
    name: str
    speed: float          # subtle streaming rate/pitch factor (1.0 = neutral)
    gain: float           # subtle loudness energy bias
    pause_scale: float    # inter-clause pause multiplier
    eq: tuple[tuple[str, float, float, float], ...]  # (kind, Hz, dB, Q)


PROFILES: dict[str, EmotionProfile] = {
    "neutral": EmotionProfile(
        name="neutral",
        speed=1.00,
        gain=1.00,
        pause_scale=1.00,
        eq=(),
    ),
    "jovial": EmotionProfile(
        name="jovial",
        speed=1.04,
        gain=1.06,
        pause_scale=0.90,
        eq=(("high_shelf", 3200.0, 2.0, 0.7), ("peak", 1450.0, 1.0, 1.0)),
    ),
    "curious": EmotionProfile(
        name="curious",
        speed=1.03,
        gain=1.00,
        pause_scale=1.08,
        eq=(("high_shelf", 3800.0, 1.6, 0.7), ("low_shelf", 180.0, -1.2, 0.7)),
    ),
    "stern": EmotionProfile(
        name="stern",
        speed=0.97,
        gain=1.10,
        pause_scale=0.84,
        eq=(("low_shelf", 210.0, 2.4, 0.7), ("peak", 2400.0, 2.2, 1.1)),
    ),
    "calm": EmotionProfile(
        name="calm",
        speed=0.95,
        gain=0.90,
        pause_scale=1.28,
        eq=(("low_shelf", 240.0, 1.8, 0.7), ("high_shelf", 3600.0, -2.4, 0.7)),
    ),
    "urgent": EmotionProfile(
        name="urgent",
        speed=1.06,
        gain=1.12,
        pause_scale=0.72,
        eq=(("peak", 2800.0, 2.6, 1.0), ("low_shelf", 160.0, -1.4, 0.7)),
    ),
}

_ALL_TAG_KEYS = "|".join(sorted(EMOTION_ALIASES.keys(), key=len, reverse=True))
_LEAD_TAG_RE = re.compile(rf"^\s*\[({_ALL_TAG_KEYS})\]\s*:?\s*", re.IGNORECASE)
_ANY_TAG_RE = re.compile(rf"\s*\[({_ALL_TAG_KEYS})\]\s*", re.IGNORECASE)


def normalize_emotion(raw: str | None) -> str:
    if not raw:
        return "neutral"
    return EMOTION_ALIASES.get(str(raw).strip().lower(), "neutral")


def is_enabled() -> bool:
    try:
        import config
        return bool(getattr(config, "EMOTIONAL_VOICE", True))
    except Exception:
        return True


def extract_emotion(text: str) -> tuple[str, str]:
    """Strip any `[emotion]` tag from `text` and return `(canonical_emotion, clean_text)`."""
    if not text:
        return "", ""
    emotion = ""
    m = _LEAD_TAG_RE.match(text)
    if m:
        emotion = normalize_emotion(m.group(1))
        text = text[m.end():]
    if "[" in text:
        def _strip(match: re.Match) -> str:
            nonlocal emotion
            if not emotion:
                emotion = normalize_emotion(match.group(1))
            return " "
        text = _ANY_TAG_RE.sub(_strip, text)
    return emotion, re.sub(r"[ \t]{2,}", " ", text).strip()


def strip_emotion_tags(text: str) -> str:
    """Remove any `[emotion]` tags from text (safe for UI display and transcripts)."""
    _, clean = extract_emotion(text)
    return clean


def infer_emotion(text: str) -> str:
    """Fast rule-based emotion detector for untagged replies, skills, and alerts."""
    if not text or not is_enabled():
        return "neutral"
    t = text.strip()
    low = t.lower()

    # 1. Urgent / alert cues
    if any(k in low for k in (
        "timer is up", "timer finished", "timer done", "alarm", "overdue",
        "battery critical", "battery is critically", "right now", "urgent",
        "emergency", "warning:", "watch out", "heads up!",
    )):
        return "urgent"

    # 2. Stern / firm / refusal / error cues
    if any(k in low for k in (
        "refused", "blocked", "access denied", "not allowed", "cannot do that",
        "can't do that", "stopped.", "stop that", "dangerous", "never share",
        "failed to", "couldn't verify", "wrong chat",
    )):
        return "stern"

    # 3. Calm / empathetic / late-night cues
    if any(k in low for k in (
        "i'm sorry", "sorry about", "sorry,", "apologize", "don't worry",
        "no worries", "take a breath", "take it easy", "good night",
        "sleep well", "rest well", "no problem at all", "it's okay",
    )):
        return "calm"

    # 4. Curious / inquisitive cues
    if t.endswith("?") or any(low.startswith(p) for p in (
        "hmm", "interesting", "wait,", "oh?", "really?", "curious", "i wonder",
        "want me to", "should i", "would you like", "which one", "what if",
    )):
        return "curious"

    # 5. Jovial / upbeat / warm cues
    if any(k in low for k in (
        "haha", "hehe", "awesome", "great job", "nice!", "brilliant",
        "good morning", "welcome back", "congrat", "cheers", "love that",
        "you're welcome", "happy to", "glad to", "all done!", "boom!",
    )) or (t.count("!") >= 1 and len(t) <= 120):
        return "jovial"

    return "neutral"


def resolve_emotion(text: str, explicit_emotion: str = "") -> tuple[str, str]:
    """Return `(emotion, clean_text)` honoring explicit emotion > `[tag]` > heuristic."""
    tag_emo, clean = extract_emotion(text)
    if not is_enabled():
        return "neutral", clean
    if explicit_emotion:
        return normalize_emotion(explicit_emotion), clean
    if tag_emo:
        return tag_emo, clean
    return infer_emotion(clean), clean


def emotion_bank_dirs(voice_name: str = "") -> list[Path]:
    """Ordered list of directories searched for per-emotion reference `.wav` clips."""
    dirs: list[Path] = []
    vname = (voice_name or "").strip().lower()
    try:
        import paths
        u_base = paths.data_dir() / "voices" / "emotions"
        if vname:
            dirs.append(u_base / vname)
        dirs.append(u_base)
    except Exception:
        pass
    repo_base = Path(__file__).resolve().parent / "assets" / "voices" / "emotions"
    if vname:
        dirs.append(repo_base / vname)
    dirs.append(repo_base)
    return dirs


def user_emotion_bank_dir(voice_name: str = "") -> Path:
    """Primary writable folder where users can drop custom `<emotion>.wav` clips."""
    try:
        import paths
        base = paths.data_dir() / "voices" / "emotions"
    except Exception:
        base = Path(__file__).resolve().parent / "assets" / "voices" / "emotions"
    vname = (voice_name or "").strip().lower()
    return (base / vname) if vname else base


def resolve_voice_spec(base_spec: str, emotion: str, voice_name: str = "") -> tuple[str, bool]:
    """Return `(voice_spec, has_custom_clip)` for Pocket-TTS.

    If a non-empty `<emotion>.wav` exists in the voice bank, returns its path
    and `True`; otherwise returns `(base_spec, False)`.
    """
    emo = normalize_emotion(emotion)
    if not is_enabled() or emo == "neutral":
        return base_spec, False
    for d in emotion_bank_dirs(voice_name):
        for ext in (".wav", ".flac", ".mp3"):
            cand = d / f"{emo}{ext}"
            try:
                if cand.is_file() and cand.stat().st_size > 1024:
                    return str(cand), True
            except OSError:
                continue
    return base_spec, False


def list_installed_emotion_clips(voice_name: str = "") -> dict[str, str]:
    """Map emotion name -> file path for every custom emotion clip currently installed."""
    found: dict[str, str] = {}
    for emo in EMOTIONS:
        if emo == "neutral":
            continue
        spec, custom = resolve_voice_spec("", emo, voice_name=voice_name)
        if custom:
            found[emo] = spec
    return found


def build_eq_sos(bands: list[tuple[str, float, float, float]], sr: int):
    """Build scipy-compatible second-order sections (RBJ Audio EQ Cookbook)."""
    if not bands:
        return None
    rows = []
    for kind, f0, db, q in bands:
        if abs(db) < 0.05:
            continue
        a = 10.0 ** (db / 40.0)
        w = 2.0 * np.pi * min(float(f0), sr * 0.45) / float(sr)
        cw, alpha = np.cos(w), np.sin(w) / (2.0 * max(0.1, float(q)))
        if kind == "peak":
            b = [1.0 + alpha * a, -2.0 * cw, 1.0 - alpha * a]
            d = [1.0 + alpha / a, -2.0 * cw, 1.0 - alpha / a]
        else:
            sq = 2.0 * np.sqrt(a) * alpha
            s = 1.0 if kind == "low_shelf" else -1.0
            b = [
                a * ((a + 1.0) - s * (a - 1.0) * cw + sq),
                s * 2.0 * a * ((a - 1.0) - s * (a + 1.0) * cw),
                a * ((a + 1.0) - s * (a - 1.0) * cw - sq),
            ]
            d = [
                (a + 1.0) + s * (a - 1.0) * cw + sq,
                -s * 2.0 * ((a - 1.0) + s * (a + 1.0) * cw),
                (a + 1.0) + s * (a - 1.0) * cw - sq,
            ]
        rows.append([*(x / d[0] for x in b), 1.0, d[1] / d[0], d[2] / d[0]])
    return np.array(rows, dtype=np.float64) if rows else None


class StreamingEmotionShaper:
    """Stateful, click-free streaming prosody + EQ shaper for float32 PCM chunks."""

    def __init__(self, sr: int, emotion: str = "neutral", has_custom_clip: bool = False):
        self.sr = int(sr)
        self.emotion = normalize_emotion(emotion)
        self.profile = PROFILES.get(self.emotion, PROFILES["neutral"])
        # When a real recorded emotional reference clip drives Pocket-TTS, keep DSP subtle (35%)
        scale = 0.35 if has_custom_clip else 1.0
        self.speed = 1.0 + (self.profile.speed - 1.0) * scale
        self.gain = 1.0 + (self.profile.gain - 1.0) * scale
        bands = [(k, f, db * scale, q) for (k, f, db, q) in self.profile.eq]
        self._sos = build_eq_sos(bands, self.sr) if bands else None
        self._zi = np.zeros((self._sos.shape[0], 2), dtype=np.float64) if self._sos is not None else None
        self._phase = 0.0
        self._last_sample = 0.0
        self._has_prev = False

    def process(self, chunk: np.ndarray) -> np.ndarray:
        arr = np.asarray(chunk, dtype=np.float32).reshape(-1)
        if arr.size == 0 or (self.emotion == "neutral" and not is_enabled()):
            return arr
        if self.emotion == "neutral":
            return arr

        # 1. Stateful RBJ biquad EQ
        if self._sos is not None:
            try:
                from scipy.signal import sosfilt
                arr, self._zi = sosfilt(self._sos, arr.astype(np.float64), zi=self._zi)
                arr = arr.astype(np.float32)
            except Exception:
                pass

        # 2. Continuous fractional resampling for subtle pace/pitch contour
        if abs(self.speed - 1.0) >= 0.005 and arr.size >= 2:
            if self._has_prev:
                work = np.concatenate(([np.float32(self._last_sample)], arr))
                pos = self._phase
            else:
                work = arr
                pos = 0.0
            n_max = float(work.size - 1)
            if pos < n_max:
                idx = np.arange(pos, n_max, self.speed, dtype=np.float64)
                if idx.size > 0:
                    out = np.interp(idx, np.arange(work.size, dtype=np.float64), work).astype(np.float32)
                    self._phase = float(idx[-1] + self.speed - n_max)
                    self._last_sample = float(work[-1])
                    self._has_prev = True
                    arr = out
                else:
                    self._phase = float(pos - n_max)
                    self._last_sample = float(work[-1])
                    self._has_prev = True
                    arr = np.empty(0, dtype=np.float32)
            else:
                self._phase = float(pos - n_max)
                self._last_sample = float(work[-1])
                self._has_prev = True
                arr = np.empty(0, dtype=np.float32)

        # 3. Energy bias + soft headroom limiter
        if arr.size > 0 and abs(self.gain - 1.0) >= 0.005:
            arr = arr * np.float32(self.gain)
            peak = float(np.max(np.abs(arr)))
            if peak > 0.92:
                arr = (0.95 * np.tanh(arr / 0.95)).astype(np.float32)
        return arr


class StreamEmotionParser:
    """Incrementally detects and strips a leading `[emotion]` tag from streamed LLM tokens."""

    def __init__(self, max_prefix_chars: int = 24):
        self.emotion: str = ""
        self._buf: str = ""
        self._decided: bool = False
        self._max_prefix = max_prefix_chars

    def feed(self, token: str) -> str:
        if not token:
            return ""
        if self._decided:
            return _ANY_TAG_RE.sub(" ", token) if "[" in token else token
        self._buf += token
        stripped = self._buf.lstrip()
        if not stripped:
            return ""
        if not stripped.startswith("["):
            self._decided = True
            out = self._buf
            self._buf = ""
            return out
        if "]" in stripped:
            m = _LEAD_TAG_RE.match(self._buf)
            if m:
                self.emotion = normalize_emotion(m.group(1))
                out = self._buf[m.end():]
            else:
                out = self._buf
            self._decided = True
            self._buf = ""
            return out
        if len(self._buf) >= self._max_prefix:
            self._decided = True
            out = self._buf
            self._buf = ""
            return out
        return ""

    def flush(self) -> str:
        if not self._buf:
            return ""
        out = self._buf
        self._buf = ""
        self._decided = True
        emo, clean = extract_emotion(out)
        if emo and not self.emotion:
            self.emotion = emo
        return clean

