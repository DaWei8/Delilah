"""Synthesises Delilah's UI sound set into sounds/ui/*.wav (run once; ~1 s).

Everything is generated from sine partials with bell/marimba envelopes and a small
stereo room reverb, so the sounds are original, license-free and consistent.
    .venv/bin/python soundgen.py          # (re)generate all
"""
import wave
from pathlib import Path

import numpy as np

SR = 44100
OUT = Path(__file__).resolve().parent / "sounds" / "ui"

NOTE = {n: i for i, n in enumerate(["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"])}


def hz(note: str) -> float:
    name, octave = note[:-1], int(note[-1])
    return 440.0 * 2 ** ((NOTE[name] + 12 * (octave + 1) - 69) / 12)


def _t(dur):
    return np.arange(int(SR * dur)) / SR


def bell(freq, dur=1.2, decay=3.2, bright=1.0):
    """Soft glassy bell: inharmonic partials, fast attack, exponential decay."""
    t = _t(dur)
    partials = [(1.0, 1.0, 1.0), (2.0, 0.42 * bright, 1.6), (2.76, 0.22 * bright, 2.4),
                (5.4, 0.08 * bright, 4.0), (0.5, 0.12, 0.7)]
    y = sum(a * np.sin(2 * np.pi * freq * r * t) * np.exp(-decay * d * t) for r, a, d in partials)
    attack = np.minimum(1, t / 0.004)
    return y * attack


def marimba(freq, dur=0.6):
    t = _t(dur)
    y = np.sin(2 * np.pi * freq * t) * np.exp(-7 * t)
    y += 0.35 * np.sin(2 * np.pi * freq * 4 * t) * np.exp(-22 * t)
    y += 0.12 * np.sin(2 * np.pi * freq * 9.2 * t) * np.exp(-40 * t)
    return y * np.minimum(1, t / 0.002)


def pluck(freq, dur=0.35):
    t = _t(dur)
    y = np.sin(2 * np.pi * freq * t + 0.6 * np.sin(2 * np.pi * freq * 2 * t) * np.exp(-12 * t))
    return y * np.exp(-11 * t) * np.minimum(1, t / 0.003)


def pad(freqs, dur=1.4):
    t = _t(dur)
    env = np.sin(np.pi * np.minimum(1, t / dur)) ** 1.5
    y = sum(np.sin(2 * np.pi * f * t) + 0.3 * np.sin(2 * np.pi * f * 2.003 * t) for f in freqs)
    return y * env


def seq(events, total):
    """events: [(start_sec, signal, gain)] -> mono mix."""
    out = np.zeros(int(SR * total))
    for start, sig, gain in events:
        i = int(start * SR)
        n = min(len(sig), len(out) - i)
        if n > 0:
            out[i:i + n] += gain * sig[:n]
    return out


def reverb(x, mix=0.22):
    """Small stereo room: a few damped comb delays per channel."""
    def chan(delays):
        y = np.copy(x)
        for d_ms, g in delays:
            d = int(SR * d_ms / 1000)
            buf = np.zeros(len(x) + d)
            buf[d:] = x * g
            y += buf[:len(x)]
        return y
    left = chan([(23, 0.35), (41, 0.25), (67, 0.17), (97, 0.1)])
    right = chan([(29, 0.35), (47, 0.25), (73, 0.17), (109, 0.1)])
    return np.stack([(1 - mix) * x + mix * left, (1 - mix) * x + mix * right], axis=1)


def write(name, mono, peak=0.6, mix=0.22):
    st = reverb(mono, mix)
    fade = int(SR * 0.03)
    st[-fade:] *= np.linspace(1, 0, fade)[:, None]
    st = st / (np.max(np.abs(st)) + 1e-9) * peak
    OUT.mkdir(parents=True, exist_ok=True)
    with wave.open(str(OUT / f"{name}.wav"), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((st * 32767).astype("<i2").tobytes())


def generate():
    # Wake: bright rising fifth, airy and quick
    write("wake", seq([(0, bell(hz("E5"), 0.9, 4), 1), (0.085, bell(hz("B5"), 0.9, 4), 0.9)], 0.75), 0.5)
    # Heard you / stopped listening: soft downward tick
    write("listen_end", seq([(0, pluck(hz("B5"), 0.25), 0.8), (0.06, pluck(hz("F#5"), 0.3), 0.6)], 0.4), 0.38)
    # Success: crisp major sixth sparkle
    write("success", seq([(0, marimba(hz("C6"), 0.4), 1), (0.07, marimba(hz("A6"), 0.5), 0.8)], 0.6), 0.42)
    # Error / not understood: gentle low minor third, never harsh
    write("error", seq([(0, marimba(hz("A4"), 0.5), 1), (0.12, marimba(hz("F4"), 0.6), 0.9)], 0.8), 0.45)
    # Thinking (plays once when the LLM starts): tiny two-tone shimmer
    write("thinking", seq([(0, bell(hz("G6"), 0.6, 6, 0.6), 0.5), (0.11, bell(hz("D7"), 0.6, 6, 0.5), 0.35)], 0.6), 0.28)
    # Reminder: friendly marimba arpeggio
    write("reminder", seq([(0.00, marimba(hz("C5")), 1), (0.13, marimba(hz("E5")), 0.95),
                           (0.26, marimba(hz("G5")), 0.9), (0.39, marimba(hz("C6"), 0.9), 1)], 1.3), 0.6)
    # Timer done: three bright double-taps
    ev = []
    for i in range(3):
        ev += [(i * 0.42, marimba(hz("E6"), 0.3), 1), (i * 0.42 + 0.09, marimba(hz("E6"), 0.3), 0.8)]
    write("timer", seq(ev, 1.4), 0.6)
    # Alarm (loops): rising bell phrase that sounds urgent but warm
    ph = [("C5", 0.0), ("E5", 0.16), ("G5", 0.32), ("C6", 0.48), ("G5", 0.80), ("C6", 0.96), ("E6", 1.12)]
    write("alarm", seq([(s, bell(hz(n), 1.0, 2.6), 1) for n, s in ph], 2.2), 0.75, mix=0.18)
    # Calendar added: soft chord bloom + chime
    write("calendar", seq([(0, pad([hz("C5"), hz("E5"), hz("G5")], 0.9), 0.25),
                           (0.05, marimba(hz("G5")), 0.8), (0.16, marimba(hz("C6"), 0.7), 0.9)], 1.0), 0.5)
    # Startup: warm chord bloom when Delilah is ready
    write("startup", seq([(0, pad([hz("F4"), hz("A4"), hz("C5"), hz("E5")], 1.6), 0.35),
                          (0.25, bell(hz("C6"), 1.3, 2.5), 0.6), (0.45, bell(hz("G6"), 1.2, 3), 0.4)], 1.8), 0.5)
    # Question: rising "hm?" two-note, used before clarifying questions
    write("question", seq([(0, pluck(hz("G5"), 0.3), 0.9), (0.1, pluck(hz("D6"), 0.4), 0.9)], 0.55), 0.38)
    # Dismiss: quick descending glide to close a ringing alarm
    write("dismiss", seq([(0, marimba(hz("G5"), 0.3), 0.9), (0.07, marimba(hz("C5"), 0.4), 0.9)], 0.5), 0.42)


if __name__ == "__main__":
    generate()
    print("Wrote:", ", ".join(sorted(p.stem for p in OUT.glob("*.wav"))))
