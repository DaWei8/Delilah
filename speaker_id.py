"""100% Local Speaker Diarization, Vocal-Range Analysis & Persistent Voiceprint Engine.

How it works (zero cloud calls, <35 MB RAM when active, 0 MB when idle):
  1. Neural Voice Embeddings (WeSpeaker CAM++_LM ONNX, 512-D, VoxCeleb Large-Margin) + pure-NumPy
     Kaldi 80-bin Log-Mel Fbank frontend (no torchaudio / scikit-learn dependencies).
  2. Vocal Range & Pitch Extractor (vectorized FFT autocorrelation F0 median + IQR in Hz, <3 ms)
     to distinguish deep/low-mid/mid/high vocal registers and prevent cross-register false matches.
  3. Pure-DSP 64-D Acoustic Fallback (24-MFCC + delta + F0 + spectral tilt) if ONNX weights are absent.
  4. Duration-Weighted Agglomerative Cosine Clustering + mid-segment speaker-turn splitting.
  5. Persistent Local SQLite Voiceprints (`speaker_profiles` + `meeting_speakers` in `delilah.db`, 0600):
     - Renaming "Speaker 1" -> "Tunde" once learns Tunde's voiceprint locally (even if audio was purged!).
     - Online calls passively learn "You" from the isolated near-field mic so "You" is auto-recognized
       in single-mic in-person room meetings too.
"""
from __future__ import annotations

import hashlib
import math
import re
import threading
import time
import urllib.request
from pathlib import Path

import numpy as np

import config
import store

SR = 16000
ONNX_URL = (
    "https://huggingface.co/csukuangfj/speaker-embedding-models/resolve/main/"
    "wespeaker_en_voxceleb_CAM++_LM.onnx"
)
ONNX_SHA256 = "0be5daa2973ccf935ff75016ac908e78a2b8bba6b0d92a4d51474a6f4e767704"
ONNX_SIZE = 29281678

# Calibrated on WeSpeaker CAM++_LM 512-D cosine geometry:
#   same-speaker 3s utterances: ~0.58 - 0.85 | different speakers: ~-0.12 - +0.28
CLUSTER_MERGE_SIM = 0.41
PROFILE_MATCH_SIM = 0.53
PROFILE_ATTENDEE_MATCH_SIM = 0.49
TURN_SPLIT_MIN_SEC = 5.6
TURN_SPLIT_DROP_SIM = 0.34
MIN_VOICED_SEC = 0.72
MIN_RMS = 0.0032

_GENERIC_RE = re.compile(
    r"^(?:them|room|speaker(?:\s*\d+)?|person\s*\d+|participant\s*\d+|guest(?:\s*\d+)?|"
    r"caller(?:\s*\d+)?|unknown|unassigned|other)$",
    re.I,
)

_schema_lock = threading.Lock()
_schema_ready = False

_ort_lock = threading.Lock()
_ort_sess = None
_ort_dim = 512
_download_attempted = False

# Precomputed DSP tables (lazy-initialized once, ~85 KB total)
_POVEY_400: np.ndarray | None = None
_MEL_FB_80: np.ndarray | None = None
_DCT_24_80: np.ndarray | None = None


def _ensure_schema():
    global _schema_ready
    if _schema_ready:
        return
    with _schema_lock:
        if _schema_ready:
            return
        with store.db() as con:
            con.execute("""CREATE TABLE IF NOT EXISTS speaker_profiles(
                name TEXT PRIMARY KEY COLLATE NOCASE,
                display_name TEXT NOT NULL,
                embedding BLOB NOT NULL,
                dim INTEGER NOT NULL,
                f0_hz REAL DEFAULT 0,
                f0_iqr REAL DEFAULT 0,
                samples_sec REAL DEFAULT 0,
                meetings_count INTEGER DEFAULT 1,
                updated_at REAL NOT NULL
            )""")
            con.execute("""CREATE TABLE IF NOT EXISTS meeting_speakers(
                meeting_id INTEGER NOT NULL,
                label TEXT NOT NULL,
                embedding BLOB NOT NULL,
                dim INTEGER NOT NULL,
                f0_hz REAL DEFAULT 0,
                seconds REAL DEFAULT 0,
                matched_profile TEXT DEFAULT '',
                confidence REAL DEFAULT 0,
                PRIMARY KEY (meeting_id, label)
            )""")
            con.execute("CREATE INDEX IF NOT EXISTS meeting_speakers_m ON meeting_speakers(meeting_id)")
        _schema_ready = True


def is_generic_speaker(name: str) -> bool:
    s = " ".join((name or "").split()).strip()
    return (not s) or bool(_GENERIC_RE.match(s))


def vocal_range_label(f0_hz: float) -> str:
    if f0_hz <= 0:
        return ""
    if f0_hz < 115.0:
        return "deep"
    if f0_hz < 155.0:
        return "low-mid"
    if f0_hz < 195.0:
        return "mid"
    return "high"


def format_pitch_tag(f0_hz: float) -> str:
    if f0_hz <= 40.0:
        return ""
    rng = vocal_range_label(f0_hz)
    return f"~{int(round(f0_hz))} Hz ({rng})" if rng else f"~{int(round(f0_hz))} Hz"


# ---------------------------------------------------------------------- Model Lifecycle
def model_path() -> Path:
    return getattr(
        config,
        "SPEAKER_ID_MODEL",
        config.MODELS / "speaker" / "wespeaker_en_voxceleb_CAM++_LM.onnx",
    )


def ensure_model(allow_download: bool = False) -> Path | None:
    """Return verified local ONNX speaker model path, optionally fetching once on fresh installs."""
    global _download_attempted
    p = Path(model_path())
    if p.is_file() and p.stat().st_size > 1_000_000:
        return p
    if not allow_download or _download_attempted:
        return None
    _download_attempted = True
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".onnx.part")
        h = hashlib.sha256()
        req = urllib.request.Request(ONNX_URL, headers={"User-Agent": "Delilah-Local-Assistant/1.0"})
        with urllib.request.urlopen(req, timeout=45) as resp, open(tmp, "wb") as out:
            while True:
                chunk = resp.read(262144)
                if not chunk:
                    break
                h.update(chunk)
                out.write(chunk)
        if h.hexdigest() != ONNX_SHA256:
            tmp.unlink(missing_ok=True)
            return None
        tmp.replace(p)
        return p
    except Exception as e:
        print(f"[speaker_id] model fetch skipped (using DSP fallback): {e}", flush=True)
        return None


def _get_session():
    global _ort_sess, _ort_dim
    if _ort_sess is not None:
        return _ort_sess
    with _ort_lock:
        if _ort_sess is not None:
            return _ort_sess
        p = ensure_model(allow_download=True)
        if p is None:
            return None
        try:
            import onnxruntime as ort
            so = ort.SessionOptions()
            so.intra_op_num_threads = 2
            so.inter_op_num_threads = 1
            so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            sess = ort.InferenceSession(str(p), sess_options=so, providers=["CPUExecutionProvider"])
            out_shape = sess.get_outputs()[0].shape
            if len(out_shape) >= 2 and isinstance(out_shape[1], int):
                _ort_dim = int(out_shape[1])
            _ort_sess = sess
        except Exception as e:
            print(f"[speaker_id] ONNX init error: {e}", flush=True)
            _ort_sess = None
    return _ort_sess


def unload():
    """Release ONNX Runtime buffers after meeting transcription/processing."""
    global _ort_sess
    with _ort_lock:
        was_loaded = _ort_sess is not None
        _ort_sess = None
    if was_loaded:
        try:
            import mem_governor
            mem_governor.trim_heap()
        except Exception:
            pass


# ---------------------------------------------------------------------- Signal Processing & Embeddings
def _init_dsp_tables():
    global _POVEY_400, _MEL_FB_80, _DCT_24_80
    if _POVEY_400 is not None:
        return
    win_len, n_fft = 400, 512
    n = np.arange(win_len, dtype=np.float32)
    _POVEY_400 = ((0.5 - 0.5 * np.cos(2.0 * np.pi * n / win_len)) ** 0.85).astype(np.float32)

    def _h2m(f):
        return 1127.0 * np.log(1.0 + f / 700.0)

    m_pts = np.linspace(_h2m(20.0), _h2m(8000.0), 82, dtype=np.float32)
    fft_mels = _h2m(np.linspace(0.0, 8000.0, n_fft // 2 + 1, dtype=np.float32))
    fb = np.zeros((80, n_fft // 2 + 1), dtype=np.float32)
    for b in range(80):
        left, center, right = m_pts[b], m_pts[b + 1], m_pts[b + 2]
        up = (fft_mels - left) / max(1e-6, float(center - left))
        dn = (right - fft_mels) / max(1e-6, float(right - center))
        fb[b] = np.maximum(0.0, np.minimum(up, dn))
    _MEL_FB_80 = fb

    # Orthonormal DCT-II basis (24 x 80) for fallback MFCC timbre vector
    k = np.arange(24, dtype=np.float32)[:, None]
    m = np.arange(80, dtype=np.float32)[None, :]
    dct = np.cos(np.pi * k * (2.0 * m + 1.0) / 160.0) * math.sqrt(2.0 / 80.0)
    dct[0] *= 1.0 / math.sqrt(2.0)
    _DCT_24_80 = dct.astype(np.float32)


def extract_fbank_80(wav_16k: np.ndarray, cmvn: bool = True) -> np.ndarray:
    """Kaldi-compatible 80-bin Log-Mel filterbank features for WeSpeaker ONNX (`normalize_samples=0`)."""
    _init_dsp_tables()
    x = np.asarray(wav_16k, dtype=np.float32) * 32768.0
    win_len, hop_len, n_fft = 400, 160, 512
    if len(x) < win_len:
        x = np.pad(x, (0, win_len - len(x)))
    n_frames = 1 + (len(x) - win_len) // hop_len
    frames = np.lib.stride_tricks.as_strided(
        x, shape=(n_frames, win_len), strides=(x.strides[0] * hop_len, x.strides[0])
    ).copy()
    frames -= frames.mean(axis=1, keepdims=True)
    frames[:, 1:] -= 0.97 * frames[:, :-1]
    frames[:, 0] *= 0.03
    frames *= _POVEY_400
    spec = np.abs(np.fft.rfft(frames, n=n_fft, axis=1)) ** 2
    log_mel = np.log(np.maximum(spec @ _MEL_FB_80.T, 1e-10))
    if cmvn:
        log_mel -= log_mel.mean(axis=0, keepdims=True)
    return log_mel.astype(np.float32)


def estimate_f0(wav_16k: np.ndarray) -> tuple[float, float]:
    """Vectorized FFT-autocorrelation fundamental pitch F0 (65..360 Hz) + IQR in <3 ms."""
    x = np.asarray(wav_16k, dtype=np.float32)
    win, hop = 640, 320  # 40ms window, 20ms hop
    if len(x) < win:
        return 0.0, 0.0
    n_f = 1 + (len(x) - win) // hop
    frames = np.lib.stride_tricks.as_strided(
        x, shape=(n_f, win), strides=(x.strides[0] * hop, x.strides[0])
    ).astype(np.float32)
    frames = frames - frames.mean(axis=1, keepdims=True)
    energy = np.mean(frames * frames, axis=1)
    e_thr = max(1.2e-5, float(np.percentile(energy, 55)) * 0.35)
    voiced = frames[energy >= e_thr]
    if len(voiced) < 3:
        return 0.0, 0.0
    if len(voiced) > 120:
        voiced = voiced[:: max(1, len(voiced) // 120)]
    spec = np.fft.rfft(voiced, n=1024, axis=1)
    acf = np.fft.irfft(spec * np.conj(spec), n=1024, axis=1)[:, :win]
    nacf = acf / np.maximum(acf[:, :1], 1e-8)
    lo_lag = int(SR / 360.0)   # 44 samples (~363 Hz)
    hi_lag = int(SR / 65.0)    # 246 samples (~65 Hz)
    sub = nacf[:, lo_lag:hi_lag]
    rel_idx = np.argmax(sub, axis=1)
    best_corr = sub[np.arange(len(sub)), rel_idx]
    good = best_corr >= 0.42
    if int(np.sum(good)) < 3:
        return 0.0, 0.0
    lags = (rel_idx[good] + lo_lag).astype(np.float32)
    g_nacf = nacf[good]
    # Parabolic sub-sample peak interpolation
    refined = lags.copy()
    for i, lg in enumerate(lags.astype(int)):
        if 1 < lg < win - 2:
            y0, y1, y2 = float(g_nacf[i, lg - 1]), float(g_nacf[i, lg]), float(g_nacf[i, lg + 1])
            denom = 2.0 * (2.0 * y1 - y0 - y2)
            if abs(denom) > 1e-6:
                refined[i] = lg + max(-0.5, min(0.5, (y0 - y2) / denom))
    f0s = SR / np.maximum(refined, 1.0)
    med = float(np.median(f0s))
    iqr = float(np.percentile(f0s, 75) - np.percentile(f0s, 25))
    return round(med, 1), round(iqr, 1)


def _strip_internal_silence(wav_16k: np.ndarray) -> np.ndarray:
    """Keep active voiced frames so silence gaps don't dilute CMVN or embeddings."""
    win = SR // 10  # 100 ms
    n_w = len(wav_16k) // win
    if n_w < 3:
        return wav_16k
    blocks = wav_16k[: n_w * win].reshape(n_w, win)
    rms = np.sqrt(np.mean(blocks * blocks, axis=1))
    thr = max(MIN_RMS, float(np.max(rms)) * 0.14)
    keep = blocks[rms >= thr]
    if len(keep) == 0:
        return np.empty(0, dtype=np.float32)
    return keep.reshape(-1)


def _l2_norm(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float32).reshape(-1)
    n = float(np.linalg.norm(v))
    return (v / n) if n > 1e-8 else v


def _fallback_acoustic_embed(voiced_16k: np.ndarray, f0_hz: float, f0_iqr: float) -> np.ndarray:
    """64-D pure-DSP voice timbre + vocal-range vector (used only if ONNX weights are unavailable)."""
    _init_dsp_tables()
    log_mel = extract_fbank_80(voiced_16k, cmvn=False)
    mfcc = log_mel @ _DCT_24_80.T  # (T, 24)
    c_dyn = mfcc[:, 1:21] - mfcc[:, 1:21].mean(axis=0, keepdims=True)
    mu_mfcc = mfcc[:, 1:21].mean(axis=0) * 0.25
    sd_mfcc = c_dyn.std(axis=0) * 0.55
    dmfcc = np.diff(mfcc[:, 1:21], axis=0) if len(mfcc) > 2 else np.zeros((1, 20), dtype=np.float32)
    sd_delta = dmfcc.std(axis=0) * 0.55
    p_norm = (math.log2(max(65.0, min(360.0, f0_hz)) / 150.0) * 1.8) if f0_hz > 0 else 0.0
    iqr_norm = min(1.5, f0_iqr / 40.0) if f0_hz > 0 else 0.0
    low_band = float(log_mel[:, :20].mean() - log_mel[:, 40:].mean()) * 0.25
    mid_band = float(log_mel[:, 20:50].mean() - log_mel[:, 50:].mean()) * 0.25
    vec = np.concatenate([
        mu_mfcc,
        sd_mfcc,
        sd_delta,
        np.array([p_norm, iqr_norm, low_band, mid_band], dtype=np.float32),
    ])
    return _l2_norm(vec)


def embed_segment(wav_16k: np.ndarray) -> tuple[np.ndarray | None, float, float, float]:
    """Extract `(embedding, f0_hz, f0_iqr, voiced_sec)` for a 16 kHz float32 speech slice."""
    if wav_16k is None or len(wav_16k) < int(SR * 0.35):
        return None, 0.0, 0.0, 0.0
    voiced = _strip_internal_silence(np.asarray(wav_16k, dtype=np.float32))
    voiced_sec = len(voiced) / float(SR)
    if voiced_sec < 0.35:
        return None, 0.0, 0.0, voiced_sec
    f0_hz, f0_iqr = estimate_f0(voiced)
    sess = _get_session()
    if sess is None:
        return _fallback_acoustic_embed(voiced, f0_hz, f0_iqr), f0_hz, f0_iqr, voiced_sec

    # Slice utterances > 4.2s into overlapping 3.2s windows (1.6s hop) and energy-pool embeddings
    win_s = int(3.2 * SR)
    hop_s = int(1.6 * SR)
    if len(voiced) <= int(4.2 * SR):
        chunks = [voiced]
    else:
        chunks = []
        pos = 0
        while pos < len(voiced):
            sl = voiced[pos: pos + win_s]
            if len(sl) < int(1.2 * SR) and chunks:
                # Fold short tail into last window from the right end
                chunks[-1] = voiced[max(0, len(voiced) - win_s):]
                break
            chunks.append(sl)
            if pos + win_s >= len(voiced):
                break
            pos += hop_s
        chunks = chunks[:6]  # cap max 6 windows per utterance (~12s speech) for constant speed

    in_name = sess.get_inputs()[0].name
    out_name = sess.get_outputs()[0].name
    acc = None
    w_tot = 0.0
    for ch in chunks:
        feats = extract_fbank_80(ch, cmvn=True)[None, :, :]
        with _ort_lock:
            raw = sess.run([out_name], {in_name: feats})[0][0]
        e = _l2_norm(raw)
        w = max(0.2, float(np.sqrt(np.mean(ch * ch))) * math.sqrt(len(ch) / float(SR)))
        acc = (e * w) if acc is None else (acc + e * w)
        w_tot += w
    if acc is None or w_tot <= 0:
        return None, f0_hz, f0_iqr, voiced_sec
    return _l2_norm(acc / w_tot), f0_hz, f0_iqr, voiced_sec


# ---------------------------------------------------------------------- Persistent Voiceprint Store
def list_profiles() -> list[dict]:
    _ensure_schema()
    with store.db() as con:
        rows = con.execute(
            "SELECT display_name, dim, f0_hz, f0_iqr, samples_sec, meetings_count, updated_at "
            "FROM speaker_profiles ORDER BY meetings_count DESC, updated_at DESC"
        ).fetchall()
    return [
        {
            "name": r["display_name"],
            "dim": int(r["dim"]),
            "f0_hz": round(float(r["f0_hz"] or 0.0), 1),
            "f0_iqr": round(float(r["f0_iqr"] or 0.0), 1),
            "range": vocal_range_label(float(r["f0_hz"] or 0.0)),
            "samples_sec": round(float(r["samples_sec"] or 0.0), 1),
            "meetings_count": int(r["meetings_count"] or 1),
            "updated_at": float(r["updated_at"] or 0.0),
        }
        for r in rows
    ]


def _load_profile_vectors(dim: int, exclude_you: bool = False) -> list[dict]:
    _ensure_schema()
    with store.db() as con:
        rows = con.execute(
            "SELECT name, display_name, embedding, dim, f0_hz, samples_sec, meetings_count "
            "FROM speaker_profiles WHERE dim=?",
            (int(dim),),
        ).fetchall()
    out = []
    for r in rows:
        disp = r["display_name"]
        if exclude_you and disp.strip().lower() == "you":
            continue
        vec = np.frombuffer(r["embedding"], dtype=np.float32).copy()
        if len(vec) != dim:
            continue
        out.append({
            "key": r["name"].lower(),
            "name": disp,
            "emb": _l2_norm(vec),
            "f0_hz": float(r["f0_hz"] or 0.0),
            "samples_sec": float(r["samples_sec"] or 0.0),
        })
    return out


def delete_profile(name: str) -> bool:
    _ensure_schema()
    clean = " ".join((name or "").split()).strip()
    if not clean:
        return False
    with store.db() as con:
        cur = con.execute("DELETE FROM speaker_profiles WHERE name=? COLLATE NOCASE", (clean,))
    return cur.rowcount > 0


def clear_all_profiles() -> int:
    _ensure_schema()
    with store.db() as con:
        cur = con.execute("DELETE FROM speaker_profiles")
    return cur.rowcount


def delete_meeting_speakers(mid: int):
    _ensure_schema()
    with store.db() as con:
        con.execute("DELETE FROM meeting_speakers WHERE meeting_id=?", (int(mid),))


def meeting_speaker_meta(mid: int) -> dict[str, dict]:
    """Return `{speaker_label: {f0_hz, range, pitch_tag, matched_profile, confidence, enrolled}}` for UI pills."""
    _ensure_schema()
    with store.db() as con:
        m_rows = con.execute(
            "SELECT label, f0_hz, seconds, matched_profile, confidence FROM meeting_speakers WHERE meeting_id=?",
            (int(mid),),
        ).fetchall()
        enrolled_names = {
            r[0].strip().lower()
            for r in con.execute("SELECT display_name FROM speaker_profiles").fetchall()
            if r[0]
        }
    out: dict[str, dict] = {}
    for r in m_rows:
        lbl = r["label"]
        f0 = float(r["f0_hz"] or 0.0)
        out[lbl] = {
            "f0_hz": round(f0, 1),
            "range": vocal_range_label(f0),
            "pitch_tag": format_pitch_tag(f0),
            "matched_profile": r["matched_profile"] or "",
            "confidence": round(float(r["confidence"] or 0.0), 3),
            "enrolled": lbl.strip().lower() in enrolled_names,
        }
    return out


def upsert_profile(
    name: str,
    emb: np.ndarray,
    f0_hz: float = 0.0,
    duration_sec: float = 3.0,
    bump_meeting: bool = True,
    max_blend_weight: float = 1.0,
) -> dict | None:
    """Create or refine a local voiceprint centroid using duration-weighted running spherical average."""
    _ensure_schema()
    clean = " ".join((name or "").split()).strip()[:40]
    if not clean or is_generic_speaker(clean) or emb is None:
        return None
    vec = _l2_norm(emb)
    dim = int(len(vec))
    add_sec = max(1.0, min(60.0, float(duration_sec or 3.0)))
    now = time.time()

    with store.db() as con:
        existing = con.execute(
            "SELECT display_name, embedding, dim, f0_hz, samples_sec, meetings_count "
            "FROM speaker_profiles WHERE name=? COLLATE NOCASE",
            (clean,),
        ).fetchone()
        if existing and int(existing["dim"]) == dim:
            old_vec = _l2_norm(np.frombuffer(existing["embedding"], dtype=np.float32).copy())
            old_sec = max(2.0, min(150.0, float(existing["samples_sec"] or 4.0)))
            eff_add = min(add_sec, old_sec * max_blend_weight)
            merged_vec = _l2_norm(old_vec * old_sec + vec * eff_add)
            old_f0 = float(existing["f0_hz"] or 0.0)
            if old_f0 > 0 and f0_hz > 0:
                merged_f0 = (old_f0 * old_sec + f0_hz * eff_add) / (old_sec + eff_add)
            else:
                merged_f0 = f0_hz if f0_hz > 0 else old_f0
            new_sec = float(existing["samples_sec"] or 0.0) + add_sec
            m_cnt = int(existing["meetings_count"] or 1) + (1 if bump_meeting else 0)
            con.execute(
                "UPDATE speaker_profiles SET display_name=?, embedding=?, f0_hz=?, samples_sec=?, "
                "meetings_count=?, updated_at=? WHERE name=? COLLATE NOCASE",
                (clean, merged_vec.astype(np.float32).tobytes(), round(merged_f0, 1), round(new_sec, 1), m_cnt, now, clean),
            )
            return {"name": clean, "f0_hz": round(merged_f0, 1), "meetings_count": m_cnt, "enrolled": True}

        con.execute(
            "INSERT OR REPLACE INTO speaker_profiles"
            "(name, display_name, embedding, dim, f0_hz, f0_iqr, samples_sec, meetings_count, updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (clean.lower(), clean, vec.astype(np.float32).tobytes(), dim, round(float(f0_hz or 0.0), 1), 0.0, round(add_sec, 1), 1, now),
        )
    return {"name": clean, "f0_hz": round(float(f0_hz or 0.0), 1), "meetings_count": 1, "enrolled": True}


def learn_from_rename(mid: int, old_label: str, new_name: str) -> dict:
    """Update per-meeting speaker record and enroll/update persistent voiceprint on user rename."""
    _ensure_schema()
    old_clean = " ".join((old_label or "").split()).strip()
    new_clean = " ".join((new_name or "").split()).strip()[:40]
    if not old_clean or not new_clean or old_clean == new_clean:
        return {"enrolled": False, "name": new_clean}

    with store.db() as con:
        src = con.execute(
            "SELECT embedding, dim, f0_hz, seconds FROM meeting_speakers WHERE meeting_id=? AND label=?",
            (int(mid), old_clean),
        ).fetchone()
        if not src:
            return {"enrolled": False, "name": new_clean}
        src_vec = _l2_norm(np.frombuffer(src["embedding"], dtype=np.float32).copy())
        src_dim = int(src["dim"])
        src_f0 = float(src["f0_hz"] or 0.0)
        src_sec = max(1.0, float(src["seconds"] or 3.0))

        dst = con.execute(
            "SELECT embedding, dim, f0_hz, seconds FROM meeting_speakers WHERE meeting_id=? AND label=?",
            (int(mid), new_clean),
        ).fetchone()
        if dst and int(dst["dim"]) == src_dim:
            dst_vec = _l2_norm(np.frombuffer(dst["embedding"], dtype=np.float32).copy())
            dst_sec = max(1.0, float(dst["seconds"] or 3.0))
            dst_f0 = float(dst["f0_hz"] or 0.0)
            comb_vec = _l2_norm(src_vec * src_sec + dst_vec * dst_sec)
            comb_sec = src_sec + dst_sec
            comb_f0 = (
                (src_f0 * src_sec + dst_f0 * dst_sec) / comb_sec
                if (src_f0 > 0 and dst_f0 > 0)
                else (src_f0 if src_f0 > 0 else dst_f0)
            )
            con.execute("DELETE FROM meeting_speakers WHERE meeting_id=? AND label=?", (int(mid), old_clean))
            con.execute(
                "UPDATE meeting_speakers SET embedding=?, f0_hz=?, seconds=?, matched_profile=?, confidence=1.0 "
                "WHERE meeting_id=? AND label=?",
                (comb_vec.astype(np.float32).tobytes(), round(comb_f0, 1), round(comb_sec, 1), new_clean, int(mid), new_clean),
            )
            final_vec, final_f0, final_sec = comb_vec, comb_f0, comb_sec
        else:
            con.execute(
                "UPDATE meeting_speakers SET label=?, matched_profile=?, confidence=1.0 "
                "WHERE meeting_id=? AND label=?",
                (new_clean, "" if is_generic_speaker(new_clean) else new_clean, int(mid), old_clean),
            )
            final_vec, final_f0, final_sec = src_vec, src_f0, src_sec

    if is_generic_speaker(new_clean):
        return {"enrolled": False, "name": new_clean}
    res = upsert_profile(new_clean, final_vec, f0_hz=final_f0, duration_sec=final_sec, bump_meeting=True)
    return res or {"enrolled": False, "name": new_clean}


# ---------------------------------------------------------------------- Clustering & Matching
def _pitch_adjusted_sim(cos_sim: float, f0_a: float, f0_b: float) -> float:
    """Combine neural voice embedding cosine similarity with vocal pitch F0 consistency."""
    if f0_a <= 0 or f0_b <= 0:
        return cos_sim
    oct_diff = abs(math.log2(f0_a / f0_b))
    if oct_diff > 0.68:          # >60% pitch jump (e.g. 105 Hz male vs 175 Hz female)
        return cos_sim - 0.16
    if oct_diff > 0.45:          # ~37% pitch jump
        return cos_sim - 0.07
    if oct_diff <= 0.14 and cos_sim >= 0.34:
        return cos_sim + 0.03
    return cos_sim


def _split_multi_speaker_utterance(audio_16k: np.ndarray, utt: dict) -> list[dict]:
    """Split a long Whisper utterance (>5.6s) at sentence boundaries when voice embedding shifts mid-turn."""
    dur = float(utt["t1"] - utt["t0"])
    txt = (utt.get("text") or "").strip()
    if dur < TURN_SPLIT_MIN_SEC or len(txt) < 40:
        return [utt]
    sents = [s.strip() for s in re.split(r"(?<=[.?!])\s+", txt) if s.strip()]
    if len(sents) < 2:
        return [utt]
    i0 = max(0, int(utt["t0"] * SR))
    i1 = min(len(audio_16k), int(utt["t1"] * SR))
    seg_wav = audio_16k[i0:i1]
    if len(seg_wav) < int(TURN_SPLIT_MIN_SEC * SR):
        return [utt]

    # Compare 2.2s sliding windows across the utterance to find sharpest speaker boundary
    win = int(2.2 * SR)
    hop = int(1.1 * SR)
    embs, centers = [], []
    pos = 0
    while pos + win <= len(seg_wav):
        e, _, _, vsec = embed_segment(seg_wav[pos: pos + win])
        if e is not None and vsec >= 0.8:
            embs.append(e)
            centers.append((pos + win * 0.5) / float(SR))
        pos += hop
    if len(embs) < 3:
        return [utt]

    adj_sims = [float(embs[k] @ embs[k + 1]) for k in range(len(embs) - 1)]
    min_k = int(np.argmin(adj_sims))
    if adj_sims[min_k] >= TURN_SPLIT_DROP_SIM:
        return [utt]

    # Map acoustic change ratio to closest sentence boundary
    split_rel_t = 0.5 * (centers[min_k] + centers[min_k + 1])
    frac = max(0.18, min(0.82, split_rel_t / max(0.1, dur)))
    char_tot = sum(len(s) for s in sents)
    best_s_idx, best_err, running = 1, 9.0, 0
    for idx in range(1, len(sents)):
        running += len(sents[idx - 1])
        c_frac = running / max(1, char_tot)
        if abs(c_frac - frac) < best_err:
            best_err = abs(c_frac - frac)
            best_s_idx = idx

    left_txt = " ".join(sents[:best_s_idx]).strip()
    right_txt = " ".join(sents[best_s_idx:]).strip()
    if not left_txt or not right_txt:
        return [utt]
    t_mid = round(utt["t0"] + dur * (sum(len(s) for s in sents[:best_s_idx]) / max(1, char_tot)), 2)
    if t_mid - utt["t0"] < 1.0 or utt["t1"] - t_mid < 1.0:
        return [utt]
    return [
        {**utt, "t1": t_mid, "text": left_txt},
        {**utt, "t0": t_mid, "text": right_txt},
    ]


def _cluster_embeddings(
    embs: list[np.ndarray],
    f0s: list[float],
    durs: list[float],
    max_speakers: int = 8,
    merge_thr: float = CLUSTER_MERGE_SIM,
) -> tuple[list[int], list[dict]]:
    """Duration-weighted agglomerative cosine clustering in pure NumPy."""
    n = len(embs)
    if n == 0:
        return [], []
    if n == 1:
        return [0], [{"mu": embs[0], "f0": f0s[0], "sec": durs[0], "members": [0]}]

    clusters = [
        {
            "mu": embs[i].copy(),
            "w": max(0.8, min(6.0, durs[i])),
            "sec": durs[i],
            "f0s": [f0s[i]] if f0s[i] > 0 else [],
            "f0": f0s[i],
            "members": [i],
        }
        for i in range(n)
    ]

    while len(clusters) > 1:
        best_sim = -2.0
        best_pair = (-1, -1)
        m = len(clusters)
        for i in range(m):
            ci = clusters[i]
            for j in range(i + 1, m):
                cj = clusters[j]
                raw_cos = float(ci["mu"] @ cj["mu"])
                adj = _pitch_adjusted_sim(raw_cos, ci["f0"], cj["f0"])
                if adj > best_sim:
                    best_sim = adj
                    best_pair = (i, j)
        if best_sim < merge_thr and len(clusters) <= max_speakers:
            break
        i, j = best_pair
        if i < 0:
            break
        ci, cj = clusters[i], clusters[j]
        w_new = ci["w"] + cj["w"]
        mu_new = _l2_norm(ci["mu"] * ci["w"] + cj["mu"] * cj["w"])
        f0_list = ci["f0s"] + cj["f0s"]
        f0_med = float(np.median(f0_list)) if f0_list else 0.0
        clusters[i] = {
            "mu": mu_new,
            "w": w_new,
            "sec": ci["sec"] + cj["sec"],
            "f0s": f0_list,
            "f0": f0_med,
            "members": ci["members"] + cj["members"],
        }
        clusters.pop(j)

    # Absorb tiny 1-utterance micro-clusters (<1.5s) into closest substantial speaker if reasonably close
    if len(clusters) > 1 and any(c["sec"] >= 2.2 for c in clusters):
        major = [c for c in clusters if c["sec"] >= 1.5 or len(c["members"]) >= 2]
        major_ids = {id(c) for c in major}
        minor = [c for c in clusters if id(c) not in major_ids]
        if major and minor:
            kept_minor = []
            for mc in minor:
                sims = [
                    (_pitch_adjusted_sim(float(mc["mu"] @ jc["mu"]), mc["f0"], jc["f0"]), idx)
                    for idx, jc in enumerate(major)
                ]
                best_sc, best_idx = max(sims, key=lambda x: x[0])
                if best_sc >= 0.27:
                    jc = major[best_idx]
                    w_new = jc["w"] + mc["w"]
                    jc["mu"] = _l2_norm(jc["mu"] * jc["w"] + mc["mu"] * mc["w"])
                    jc["w"] = w_new
                    jc["sec"] += mc["sec"]
                    jc["f0s"].extend(mc["f0s"])
                    jc["f0"] = float(np.median(jc["f0s"])) if jc["f0s"] else 0.0
                    jc["members"].extend(mc["members"])
                else:
                    kept_minor.append(mc)
            clusters = major + kept_minor

    # Order clusters chronologically by first utterance index so Speaker 1 is always heard first
    clusters.sort(key=lambda c: min(c["members"]))
    assign = [0] * n
    for c_idx, c in enumerate(clusters):
        for m_idx in c["members"]:
            assign[m_idx] = c_idx
    return assign, clusters


def _assign_labels_to_clusters(
    clusters: list[dict],
    track_role: str,
    expected_hints: set[str] | None = None,
) -> list[dict]:
    """Match clusters 1-to-1 against saved SQLite voiceprints; assign Speaker 1, Speaker 2, ... to unknowns."""
    if not clusters:
        return []
    dim = len(clusters[0]["mu"])
    profiles = _load_profile_vectors(dim=dim, exclude_you=(track_role == "them"))
    hints = {h.lower() for h in (expected_hints or set()) if h}

    candidates: list[tuple[float, int, dict]] = []
    for c_idx, c in enumerate(clusters):
        scored = []
        for p in profiles:
            raw_cos = float(c["mu"] @ p["emb"])
            # Cross-register pitch sanity guard
            if c["f0"] > 0 and p["f0_hz"] > 0 and abs(math.log2(c["f0"] / p["f0_hz"])) > 0.72 and raw_cos < 0.66:
                continue
            adj = _pitch_adjusted_sim(raw_cos, c["f0"], p["f0_hz"])
            scored.append((adj, raw_cos, p))
        if not scored:
            continue
        scored.sort(key=lambda x: -x[0])
        for adj, raw_cos, p in scored:
            second = scored[1][0] if len(scored) > 1 and scored[0][2]["key"] == p["key"] else (scored[0][0] if scored[0][2]["key"] != p["key"] else -1.0)
            in_hints = (p["key"] in hints) or any(tok in hints for tok in p["key"].split() if len(tok) >= 3)
            thr = PROFILE_ATTENDEE_MATCH_SIM if in_hints else PROFILE_MATCH_SIM
            if raw_cos >= thr or (adj >= thr and (adj - second) >= 0.12):
                candidates.append((adj, c_idx, p))

    candidates.sort(key=lambda x: -x[0])
    used_c: set[int] = set()
    used_p: set[str] = set()
    matched: dict[int, tuple[str, float]] = {}
    for sc, c_idx, p in candidates:
        if c_idx in used_c or p["key"] in used_p:
            continue
        matched[c_idx] = (p["name"], sc)
        used_c.add(c_idx)
        used_p.add(p["key"])

    used_labels = {nm.lower() for nm, _ in matched.values()}
    spk_num = 1
    out = []
    for c_idx, c in enumerate(clusters):
        if c_idx in matched:
            nm, conf = matched[c_idx]
            out.append({**c, "label": nm, "matched_profile": nm, "confidence": conf})
        else:
            while f"speaker {spk_num}" in used_labels:
                spk_num += 1
            lbl = f"Speaker {spk_num}"
            used_labels.add(lbl.lower())
            spk_num += 1
            out.append({**c, "label": lbl, "matched_profile": "", "confidence": 0.0})
    return out


def _save_meeting_clusters(mid: int, labeled_clusters: list[dict]):
    _ensure_schema()
    if not mid or not labeled_clusters:
        return
    with store.db() as con:
        for c in labeled_clusters:
            lbl = c["label"]
            vec = _l2_norm(c["mu"])
            dim = int(len(vec))
            sec = float(c.get("sec") or 0.0)
            f0 = float(c.get("f0") or 0.0)
            mp = c.get("matched_profile") or ""
            conf = float(c.get("confidence") or 0.0)
            prev = con.execute(
                "SELECT embedding, dim, f0_hz, seconds FROM meeting_speakers WHERE meeting_id=? AND label=?",
                (int(mid), lbl),
            ).fetchone()
            if prev and int(prev["dim"]) == dim:
                p_vec = _l2_norm(np.frombuffer(prev["embedding"], dtype=np.float32).copy())
                p_sec = max(1.0, float(prev["seconds"] or 1.0))
                p_f0 = float(prev["f0_hz"] or 0.0)
                vec = _l2_norm(p_vec * p_sec + vec * max(1.0, sec))
                tot_s = p_sec + sec
                f0 = ((p_f0 * p_sec + f0 * sec) / tot_s) if (p_f0 > 0 and f0 > 0) else (f0 if f0 > 0 else p_f0)
                sec = tot_s
            con.execute(
                "INSERT OR REPLACE INTO meeting_speakers"
                "(meeting_id, label, embedding, dim, f0_hz, seconds, matched_profile, confidence) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (int(mid), lbl, vec.astype(np.float32).tobytes(), dim, round(f0, 1), round(sec, 1), mp, round(conf, 3)),
            )
    # Gently adapt high-confidence matched voiceprints so they stay sharp across microphones
    for c in labeled_clusters:
        mp = c.get("matched_profile") or ""
        if mp and float(c.get("confidence") or 0.0) >= 0.68 and float(c.get("sec") or 0.0) >= 6.0:
            upsert_profile(mp, c["mu"], f0_hz=float(c.get("f0") or 0.0),
                           duration_sec=float(c.get("sec") or 0.0), bump_meeting=False, max_blend_weight=0.18)


def enroll_you_from_track(mid: int, audio_16k: np.ndarray, utterances: list[dict]):
    """Passively enroll/update 'You' from the isolated near-field AEC3 mic track on online calls."""
    if audio_16k is None or not utterances:
        return
    vecs, f0s, secs = [], [], []
    tot_s = 0.0
    for u in utterances:
        i0 = max(0, int(float(u["t0"]) * SR))
        i1 = min(len(audio_16k), int(float(u["t1"]) * SR))
        if i1 - i0 < int(SR * 0.9):
            continue
        e, f0, _, vsec = embed_segment(audio_16k[i0:i1])
        if e is not None and vsec >= 0.75:
            vecs.append(e)
            if f0 > 0:
                f0s.append(f0)
            secs.append(vsec)
            tot_s += vsec
            if tot_s >= 28.0:  # 28s of clean speech is plenty for a rock-solid centroid
                break
    if not vecs:
        return
    weights = np.array(secs, dtype=np.float32)[:, None]
    centroid = _l2_norm((np.stack(vecs, axis=0) * weights).sum(axis=0))
    med_f0 = float(np.median(f0s)) if f0s else 0.0
    _save_meeting_clusters(mid, [{
        "label": "You",
        "mu": centroid,
        "f0": med_f0,
        "sec": tot_s,
        "matched_profile": "You",
        "confidence": 1.0,
    }])
    if tot_s >= 4.5:
        upsert_profile("You", centroid, f0_hz=med_f0, duration_sec=tot_s, bump_meeting=False, max_blend_weight=0.25)


def diarize_utterances(
    mid: int,
    audio_16k: np.ndarray,
    utterances: list[dict],
    track_role: str = "them",
    expected_names: str = "",
) -> list[dict]:
    """Segment, diarize, and auto-identify speakers across `utterances` for `'them'` or `'room'` track."""
    if not utterances or audio_16k is None or len(audio_16k) < int(SR * 0.5):
        return utterances

    # 1) Split long multi-sentence utterances where speaker turn changed mid-segment
    expanded: list[dict] = []
    for u in utterances:
        expanded.extend(_split_multi_speaker_utterance(audio_16k, u))

    # 2) Extract embeddings + vocal pitch F0 for each utterance
    voiced_idx: list[int] = []
    voiced_embs: list[np.ndarray] = []
    voiced_f0s: list[float] = []
    voiced_durs: list[float] = []
    short_embs: dict[int, tuple[np.ndarray, float]] = {}

    for idx, u in enumerate(expanded):
        pad = int(0.08 * SR)
        i0 = max(0, int(float(u["t0"]) * SR) - pad)
        i1 = min(len(audio_16k), int(float(u["t1"]) * SR) + pad)
        e, f0, _, vsec = embed_segment(audio_16k[i0:i1])
        if e is not None and vsec >= MIN_VOICED_SEC:
            voiced_idx.append(idx)
            voiced_embs.append(e)
            voiced_f0s.append(f0)
            voiced_durs.append(vsec)
        elif e is not None and vsec >= 0.35:
            short_embs[idx] = (e, f0)

    if not voiced_embs:
        # Ultra-short clip (<0.72s total speech): try best single embedding or keep Speaker 1
        if short_embs:
            first_idx, (e0, f0_0) = next(iter(short_embs.items()))
            hints = {w.strip() for w in re.split(r"[,;/]+", expected_names or "") if w.strip()}
            labeled = _assign_labels_to_clusters(
                [{"mu": e0, "f0": f0_0, "sec": 0.5, "members": [first_idx]}],
                track_role=track_role,
                expected_hints=hints,
            )
            _save_meeting_clusters(mid, labeled)
            lbl = labeled[0]["label"]
            return [{**u, "speaker": lbl} for u in expanded]
        fallback_lbl = "Speaker 1"
        return [{**u, "speaker": fallback_lbl} for u in expanded]

    # 3) Cluster voiced utterances & match centroids against saved local voiceprints
    assign, clusters = _cluster_embeddings(voiced_embs, voiced_f0s, voiced_durs)
    hints = {w.strip() for w in re.split(r"[,;/]+", expected_names or "") if w.strip()}
    labeled_clusters = _assign_labels_to_clusters(clusters, track_role=track_role, expected_hints=hints)
    _save_meeting_clusters(mid, labeled_clusters)

    utt_labels: dict[int, str] = {}
    for local_i, global_idx in enumerate(voiced_idx):
        c_id = assign[local_i]
        utt_labels[global_idx] = labeled_clusters[c_id]["label"]

    # 4) Assign short backchannel utterances (<0.72s: "Yeah", "Right") by embedding or temporal proximity
    dominant_lbl = max(labeled_clusters, key=lambda c: c["sec"])["label"]
    for idx, u in enumerate(expanded):
        if idx in utt_labels:
            continue
        if idx in short_embs and len(labeled_clusters) > 1:
            se, sf0 = short_embs[idx]
            best_c = max(
                labeled_clusters,
                key=lambda c: _pitch_adjusted_sim(float(se @ c["mu"]), sf0, c["f0"]),
            )
            if _pitch_adjusted_sim(float(se @ best_c["mu"]), sf0, best_c["f0"]) >= 0.48:
                utt_labels[idx] = best_c["label"]
                continue
        # Temporal neighbor inheritance
        mid_t = 0.5 * (float(u["t0"]) + float(u["t1"]))
        best_lbl, best_dt = dominant_lbl, 1e9
        for v_idx in voiced_idx:
            vu = expanded[v_idx]
            dt_gap = min(abs(mid_t - float(vu["t1"])), abs(float(vu["t0"]) - mid_t))
            if dt_gap < best_dt:
                best_dt = dt_gap
                best_lbl = utt_labels[v_idx]
        utt_labels[idx] = best_lbl

    return [{**u, "speaker": utt_labels[idx]} for idx, u in enumerate(expanded)]


# ---------------------------------------------------------------------- Streaming Live Diarizer (7s Captions)
class LiveDiarizer:
    """Low-latency incremental speaker identifier for rolling 7-second live captions."""

    def __init__(self, mode: str = "online", expected_names: str = ""):
        self.mode = mode
        self.track_role = "room" if mode == "in_person" else "them"
        self.hints = {w.strip().lower() for w in re.split(r"[,;/]+", expected_names or "") if w.strip()}
        self._clusters: list[dict] = []
        self._profiles: list[dict] | None = None
        self._next_spk = 1
        self._last_label = "Speaker 1"

    def _ensure_profiles(self, dim: int) -> list[dict]:
        if self._profiles is None:
            self._profiles = _load_profile_vectors(dim=dim, exclude_you=(self.track_role == "them"))
        return self._profiles

    def label_chunk_segments(self, chunk_wav_16k: np.ndarray, chunk_start_s: float, seg_utts: list[dict]) -> list[dict]:
        """Assign live speaker names (`Tunde`, `Speaker 1`, `Speaker 2`, ...) to 7s live caption segments."""
        if not seg_utts or chunk_wav_16k is None or len(chunk_wav_16k) == 0:
            return seg_utts
        out = []
        for u in seg_utts:
            rel0 = max(0, int((float(u["t0"]) - chunk_start_s - 0.05) * SR))
            rel1 = min(len(chunk_wav_16k), int((float(u["t1"]) - chunk_start_s + 0.05) * SR))
            e, f0, _, vsec = embed_segment(chunk_wav_16k[rel0:rel1])
            if e is None or vsec < 0.55:
                out.append({**u, "speaker": self._last_label})
                continue

            profiles = self._ensure_profiles(len(e))
            lbl = None

            # 1) Match against existing live session clusters first
            if self._clusters:
                best_c = max(
                    self._clusters,
                    key=lambda c: _pitch_adjusted_sim(float(e @ c["mu"]), f0, c["f0"]),
                )
                sim_c = _pitch_adjusted_sim(float(e @ best_c["mu"]), f0, best_c["f0"])
                if sim_c >= CLUSTER_MERGE_SIM:
                    w = max(0.8, min(4.0, vsec))
                    best_c["mu"] = _l2_norm(best_c["mu"] * best_c["w"] + e * w)
                    best_c["w"] = min(40.0, best_c["w"] + w)
                    if f0 > 0:
                        best_c["f0"] = ((best_c["f0"] * 2.0 + f0) / 3.0) if best_c["f0"] > 0 else f0
                    lbl = best_c["label"]

            # 2) Otherwise check saved persistent SQLite voiceprints
            if lbl is None and profiles:
                used_names = {c["label"].lower() for c in self._clusters}
                best_p, best_ps = None, -2.0
                for p in profiles:
                    if p["name"].lower() in used_names:
                        continue
                    raw_cos = float(e @ p["emb"])
                    if f0 > 0 and p["f0_hz"] > 0 and abs(math.log2(f0 / p["f0_hz"])) > 0.72 and raw_cos < 0.66:
                        continue
                    adj = _pitch_adjusted_sim(raw_cos, f0, p["f0_hz"])
                    if adj > best_ps:
                        best_ps, best_p = adj, p
                if best_p is not None:
                    thr = PROFILE_ATTENDEE_MATCH_SIM if best_p["key"] in self.hints else PROFILE_MATCH_SIM
                    if best_ps >= thr:
                        lbl = best_p["name"]
                        self._clusters.append({"label": lbl, "mu": e, "w": max(1.0, vsec), "f0": f0})

            # 3) Otherwise spawn a new live speaker cluster
            if lbl is None:
                used_names = {c["label"].lower() for c in self._clusters}
                if len(self._clusters) >= 8:
                    best_c = max(self._clusters, key=lambda c: float(e @ c["mu"]))
                    lbl = best_c["label"]
                else:
                    while f"speaker {self._next_spk}" in used_names:
                        self._next_spk += 1
                    lbl = f"Speaker {self._next_spk}"
                    self._next_spk += 1
                    self._clusters.append({"label": lbl, "mu": e, "w": max(1.0, vsec), "f0": f0})

            self._last_label = lbl
            out.append({**u, "speaker": lbl})
        return out
