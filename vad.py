"""Stateful streaming Silero VAD v6 (ONNX, 16 kHz, 32 ms / 512-sample frames).

Replaces raw RMS energy thresholds with neural voice-activity probabilities:
- ~0.18 ms per 32 ms frame on CPU (single-threaded ONNX Runtime).
- Stateful LSTM (h, c) + 64-sample context window for rock-solid onset/offset detection.
- Used for <250 ms end-of-speech endpointing and natural mid-sentence barge-in.
"""
from __future__ import annotations

from pathlib import Path
import threading
import numpy as np

import config

FRAME_SAMPLES = 512       # 32 ms @ 16 kHz
FRAME_BYTES = FRAME_SAMPLES * 2
CONTEXT_SAMPLES = 64

_SESSION = None
_SESSION_LOCK = threading.Lock()


def _resolve_model_path() -> Path | None:
    p = getattr(config, "SILERO_VAD_MODEL", config.MODELS / "vad" / "silero_vad_v6.onnx")
    if Path(p).is_file():
        return Path(p)
    try:
        import faster_whisper
        fallback = Path(faster_whisper.__file__).parent / "assets" / "silero_vad_v6.onnx"
        if fallback.is_file():
            return fallback
    except Exception:
        pass
    return None


def get_session():
    global _SESSION
    if _SESSION is not None:
        return _SESSION
    with _SESSION_LOCK:
        if _SESSION is not None:
            return _SESSION
        model_path = _resolve_model_path()
        if model_path is None:
            return None
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        opts.log_severity_level = 3
        _SESSION = ort.InferenceSession(str(model_path), sess_options=opts, providers=["CPUExecutionProvider"])
        return _SESSION


class SileroStream:
    """Per-stream stateful Silero VAD v6 evaluator over arbitrary PCM byte chunks."""

    def __init__(self):
        self.session = get_session()
        self.reset()

    def reset(self):
        self._h = np.zeros((1, 1, 128), dtype=np.float32)
        self._c = np.zeros((1, 1, 128), dtype=np.float32)
        self._ctx = np.zeros(CONTEXT_SAMPLES, dtype=np.float32)
        self._rem = np.empty(0, dtype=np.float32)

    def feed_pcm(self, pcm_bytes: bytes) -> list[tuple[float, float, bytes]]:
        """Feed int16 PCM bytes; return list of (speech_prob, frame_rms, frame_pcm_bytes) per 32 ms frame."""
        if not pcm_bytes:
            return []
        samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) * (1.0 / 32768.0)
        if self._rem.size:
            samples = np.concatenate([self._rem, samples])
        n_frames = samples.size // FRAME_SAMPLES
        if n_frames == 0:
            self._rem = samples
            return []

        used = n_frames * FRAME_SAMPLES
        self._rem = samples[used:]
        frames = samples[:used].reshape(n_frames, FRAME_SAMPLES)

        out: list[tuple[float, float, bytes]] = []
        sess = self.session
        for i in range(n_frames):
            frm = frames[i]
            rms = float(np.sqrt(np.mean(frm * frm)))
            raw_frame = np.clip(frm * 32768.0, -32768, 32767).astype(np.int16).tobytes()
            if sess is None:
                # Fallback if ONNX missing
                prob = 1.0 if rms >= 0.015 else 0.0
            else:
                inp = np.concatenate([self._ctx, frm])[None, :]  # (1, 576)
                probs, self._h, self._c = sess.run(None, {"input": inp, "h": self._h, "c": self._c})
                prob = float(np.asarray(probs).reshape(-1)[0])
                self._ctx = frm[-CONTEXT_SAMPLES:].copy()
            out.append((prob, rms, raw_frame))
        return out


def has_speech(pcm_bytes: bytes, threshold: float = 0.45, min_voiced_frames: int = 2) -> bool:
    """Batch check whether a PCM buffer contains human speech according to Silero VAD."""
    if not pcm_bytes:
        return False
    sess = get_session()
    samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) * (1.0 / 32768.0)
    if samples.size < FRAME_SAMPLES:
        return False
    if sess is None:
        return float(np.sqrt(np.mean(samples * samples))) >= float(getattr(config, "MIC_MIN_RMS", 0.004))

    n_frames = samples.size // FRAME_SAMPLES
    frames = samples[: n_frames * FRAME_SAMPLES].reshape(n_frames, FRAME_SAMPLES)
    ctx = np.zeros((n_frames, CONTEXT_SAMPLES), dtype=np.float32)
    if n_frames > 1:
        ctx[1:] = frames[:-1, -CONTEXT_SAMPLES:]
    batched = np.concatenate([ctx, frames], axis=1)  # (N, 576)
    h = np.zeros((1, 1, 128), dtype=np.float32)
    c = np.zeros((1, 1, 128), dtype=np.float32)
    probs, _, _ = sess.run(None, {"input": batched, "h": h, "c": c})
    probs_1d = np.asarray(probs).reshape(-1)
    return int(np.sum(probs_1d >= threshold)) >= min_voiced_frames

