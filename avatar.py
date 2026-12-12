"""Delilah 2D talking avatar: audio-locked lip-sync, emotion faces, blinking and 2.5D depth.

Assets come from tools/build_avatar_rig.py (assets/avatar/rig/):
  base.png, expr_<key>.png, talk_<key>.png, mouth_<NN>.png, depth.png, rig.json

Rendering pipeline (per frame):
  1. pick face: neutral base / expression (crossfaded 220 ms); "talk_" variant while speaking
  2. paste the mouth patch for the viseme at the current *playback* time (lipsync.TIMELINE)
  3. synthesize blinks over the eyes
  4. floating head only: depth-based parallax warp + normal-mapped lighting + rim light + shadow
"""
from __future__ import annotations

import paths
import json
import math
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import threading
import time

import numpy as np
from PyQt6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QAction, QBrush, QColor, QConicalGradient, QCursor, QImage, QLinearGradient, QPainter, QPainterPath,
    QPen, QRadialGradient, QTransform,
)
from PyQt6.QtWidgets import QApplication, QMenu, QWidget

import config
import lipsync

RIG_DIR = Path(__file__).resolve().parent / "assets" / "avatar" / "rig"
POS_FILE = paths.config("avatar_pos.json")

_SAD_RE = re.compile(r"\b(?:sorry|sad|breakup|broke up|hurt|pain|grief|stranded|died|loss|tough|hard time|apologi[sz]e)\b", re.I)
_SURPRISE_RE = re.compile(r"\b(?:urgent|heads up|spiked|alert|alarm|whoa|wow|emergency|warning)\b", re.I)
_HAPPY_RE = re.compile(r"\b(?:done|sent|copied|ready|saved|played|playing|awesome|great|happy|welcome|sure|got it|here you go|hello|hi|hey)\b", re.I)

STATE_COLORS = {
    "idle": "#38bdf8", "listening": "#38bdf8", "searching": "#60a5fa", "thinking": "#818cf8",
    "warming": "#fbbf24", "alarm": "#f97316", "countdown": "#5ab8f0", "done": "#34d399",
    "speaking": "#34d399", "error": "#fb7185", "paused": "#64748b",
}
ACTIVE_STATES = {"listening", "searching", "thinking", "warming", "alarm", "countdown", "speaking"}

FACE_FADE = 0.22
MOUTH_FADE = 0.022


def _load_qimage(path: Path) -> QImage | None:
    img = QImage(str(path))
    if img.isNull():
        return None
    return img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


def _qimage_to_np(img: QImage) -> np.ndarray:
    ptr = img.constBits()
    ptr.setsize(img.sizeInBytes())
    arr = np.frombuffer(ptr, np.uint8).reshape(img.height(), img.bytesPerLine() // 4, 4)
    return arr[:, : img.width()].copy()


def _np_to_qimage(arr: np.ndarray) -> QImage:
    arr = np.ascontiguousarray(arr)
    h, w = arr.shape[:2]
    img = QImage(arr.data, w, h, w * 4, QImage.Format.Format_ARGB32_Premultiplied)
    return img.copy()  # detach from numpy buffer


class _Spring:
    def __init__(self, omega=7.0):
        self.x = 0.0
        self.v = 0.0
        self.omega = omega

    def step(self, target, dt):
        w = self.omega
        a = w * w * (target - self.x) - 2.0 * w * self.v
        self.v += a * dt
        self.x += self.v * dt
        return self.x


class AvatarEngine:
    """Shared avatar state + face compositor (used by the pill portrait and the floating head)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._loaded = False
        try:
            lipsync.TIMELINE.av_offset = float(getattr(config, "AVATAR_SYNC_OFFSET_MS", 60)) / 1000.0
        except Exception:
            pass
        self.rig: dict = {}
        self.base: QImage | None = None
        self.expr: dict[str, QImage] = {}
        self.talk: dict[str, QImage] = {}
        self.mouths: dict[int, QImage] = {}
        self.depth: np.ndarray | None = None
        self.state = "idle"
        self._expr_key = "neutral"
        self._prev_expr_key = "neutral"
        self._expr_changed_at = 0.0
        self._mouth_cur = lipsync.REST
        self._mouth_prev = lipsync.REST
        self._mouth_changed_at = 0.0
        self._level = 0.0
        self._speaking = False
        self._jaw_spring = _Spring(26.0)
        self._wide_spring = _Spring(20.0)
        self._last_upd = time.monotonic()
        self._emote_kind = ""
        self._emote_start = 0.0
        self._emote_dur = 0.0
        self._next_blink = time.monotonic() + 2.5
        self._blink_start = -1.0
        self._double_blink = False
        self._idle_since = time.monotonic()
        self._sleep_blink = 0.0
        self._sleep_pitch = 0.0
        self._sleep_opacity = 1.0
        self._slept_hidden = False
        self._lid_colors: list[QColor] = []
        self._lid_shadow_colors: list[QColor] = []
        self._scaled: dict[tuple[int, int], QImage] = {}
        self._compose_cache: dict[int, tuple] = {}

    # ---- assets ----------------------------------------------------------------
    def available(self) -> bool:
        return (RIG_DIR / "rig.json").exists() and (RIG_DIR / "base.png").exists()

    def ensure_loaded(self) -> bool:
        if self._loaded:
            return self.base is not None
        self._loaded = True
        if not self.available():
            return False
        try:
            self.rig = json.loads((RIG_DIR / "rig.json").read_text())
        except Exception:
            return False
        self.base = _load_qimage(RIG_DIR / "base.png")
        for key in self.rig.get("expressions", []):
            e = _load_qimage(RIG_DIR / f"expr_{key}.png")
            t = _load_qimage(RIG_DIR / f"talk_{key}.png")
            if e is not None:
                self.expr[key] = e
            if t is not None:
                self.talk[key] = t
        for i in range(1, 45):
            m = _load_qimage(RIG_DIR / f"mouth_{i:02d}.png")
            if m is not None:
                self.mouths[i] = m
        try:
            import cv2
            d = cv2.imread(str(RIG_DIR / "depth.png"), cv2.IMREAD_GRAYSCALE)
            if d is not None:
                self.depth = d.astype(np.float32) / 255.0
        except Exception:
            self.depth = None
        if self.base is not None:
            self._sample_lid_colors()
            self._load_blink_patch()
        return self.base is not None

    def _sample_lid_colors(self):
        """Sample natural upper-eyelid skin & crease colors directly from base.png."""
        self._lid_colors = []
        self._lid_shadow_colors = []
        if self.base is None:
            return
        w, h = self.base.width(), self.base.height()
        for e in self.rig.get("eyes", []):
            sx = max(0, min(w - 1, int(round(e["cx"]))))
            sy = max(0, min(h - 1, int(round(e["cy"] + e["ry"] * 1.45))))
            c = self.base.pixelColor(sx, sy)
            if c.alpha() < 128 or c.red() < 120:
                c = QColor(192, 126, 86)
            self._lid_colors.append(c)
            self._lid_shadow_colors.append(QColor(
                max(0, int(c.red() * 0.80)),
                max(0, int(c.green() * 0.76)),
                max(0, int(c.blue() * 0.74)),
            ))

    def _load_blink_patch(self):
        """Optional rig/eyes_closed.png (same framing as base) -> feathered eye-region patch for real blinks."""
        p = RIG_DIR / "eyes_closed.png"
        self._blink_patch = None
        if not p.exists() or not self.rig.get("eyes"):
            return
        try:
            import cv2
            img = cv2.imread(str(p), cv2.IMREAD_UNCHANGED)
            if img is None:
                return
            size = int(self.rig.get("canvas", 256))
            img = cv2.resize(img, (size, size), interpolation=cv2.INTER_AREA)
            if img.shape[2] == 3:
                img = np.dstack([img, np.full(img.shape[:2], 255, np.uint8)])
            mask = np.zeros((size, size), np.float32)
            for e in self.rig["eyes"]:
                cv2.ellipse(mask, (int(e["cx"]), int(e["cy"])), (int(e["rx"] * 1.6), int(e["ry"] * 2.0)),
                            0, 0, 360, 1.0, -1)
            mask = cv2.GaussianBlur(mask, (0, 0), 4.0)
            out = img.astype(np.float32)
            out[:, :, 3] *= mask
            out[:, :, :3] *= (out[:, :, 3:4] / 255.0)   # premultiply
            self._blink_patch = _np_to_qimage(np.clip(out, 0, 255).astype(np.uint8))
        except Exception:
            self._blink_patch = None

    # ---- state -----------------------------------------------------------------
    def _set_expr_locked(self, key: str):
        if key != self._expr_key:
            self._prev_expr_key = self._expr_key
            self._expr_key = key
            self._expr_changed_at = time.monotonic()

    def on_clause_start(self, text: str):
        """Sentiment cue from each spoken clause (timing comes from lipsync, not text)."""
        with self._lock:
            if _SAD_RE.search(text or ""):
                self._set_expr_locked("sad")
            elif _SURPRISE_RE.search(text or ""):
                self._set_expr_locked("surprised")
            elif _HAPPY_RE.search(text or ""):
                self._set_expr_locked("happy")

    def wake_activity(self):
        """Reset idle sleep timer and wake the avatar immediately."""
        now = time.monotonic()
        with self._lock:
            self._idle_since = now
            self._sleep_blink = 0.0
            self._sleep_pitch = 0.0
            self._sleep_opacity = 1.0
            self._slept_hidden = False

    def set_state(self, state: str, text: str = ""):
        now = time.monotonic()
        active_wake = state in ("listening", "thinking", "searching", "warming", "alarm", "countdown", "speaking")
        with self._lock:
            self.state = state
            if active_wake:
                self._idle_since = now
                self._sleep_blink = 0.0
                self._sleep_pitch = 0.0
                self._sleep_opacity = 1.0
                self._slept_hidden = False
            if state == "error":
                self._set_expr_locked("sad")
            elif state in ("alarm", "countdown"):
                self._set_expr_locked("surprised")
            else:
                if state in ("idle", "paused") and not self._speaking:
                    lipsync.TIMELINE.clear()
                if not self._emote_kind:
                    self._set_expr_locked("neutral")

    def trigger_emote(self, kind: str, duration: float = 0.0):
        """Trigger a visible facial emote ('smile' | 'chuckle' | 'laugh') with spring motion."""
        k = (kind or "smile").strip().lower()
        defaults = {"smile": 4.5, "chuckle": 2.4, "laugh": 3.2}
        dur = float(duration) if duration > 0 else defaults.get(k, 3.0)
        now = time.monotonic()
        with self._lock:
            self._idle_since = now
            self._sleep_blink = 0.0
            self._sleep_pitch = 0.0
            self._sleep_opacity = 1.0
            self._slept_hidden = False
            self._emote_kind = k
            self._emote_start = now
            self._emote_dur = dur
            self._set_expr_locked("happy")

    def emote_state(self, now: float) -> tuple[str, float, float, float, float]:
        """Return (kind, jaw_boost, wide_boost, pitch_off, roll_off) for any active emote."""
        with self._lock:
            k = self._emote_kind
            t0 = self._emote_start
            dur = self._emote_dur
        if not k:
            return "", 0.0, 0.0, 0.0, 0.0
        el = now - t0
        if el >= dur:
            with self._lock:
                if self._emote_kind == k and self._emote_start == t0:
                    self._emote_kind = ""
                    if not self._speaking and self.state in ("idle", "done"):
                        self._set_expr_locked("neutral")
            return "", 0.0, 0.0, 0.0, 0.0
        env = min(1.0, el / 0.18) * min(1.0, (dur - el) / 0.35)
        if k == "smile":
            return k, 0.04 * env, 0.55 * env, 0.02 * env, 0.04 * env
        if k == "chuckle":
            pulse = max(0.0, math.sin(el * math.pi * 2.5))  # ~3 gentle pulses
            return k, (0.18 + 0.32 * pulse) * env, 0.65 * env, (0.05 * pulse) * env, (0.07 * math.sin(el * 4.5)) * env
        # laugh
        pulse = max(0.0, math.sin(el * math.pi * 3.1))      # ~5 lively laugh pulses
        return k, (0.35 + 0.55 * pulse) * env, 0.85 * env, (-0.06 + 0.11 * pulse) * env, (0.09 * math.sin(el * 5.2)) * env

    # ---- per-frame update --------------------------------------------------------
    def update(self, now: float):
        """Advance lip-sync + spring articulators + emote state. Call once per rendered frame."""
        smp = lipsync.TIMELINE.sample_rich(now)
        ek, jaw_em, wide_em, _, _ = self.emote_state(now)
        dt = min(0.05, max(0.001, now - self._last_upd))
        self._last_upd = now
        with self._lock:
            if smp is None:
                target, jaw_tgt, wide_tgt, lvl, speaking = lipsync.REST, 0.0, 0.0, 0.0, False
                if ek == "chuckle":
                    target = 9 if jaw_em < 0.32 else 1
                elif ek == "laugh":
                    target = 8 if jaw_em > 0.65 else (1 if jaw_em > 0.42 else 9)
                    self._set_expr_locked("happily_surprised" if jaw_em > 0.65 else "happy")
            else:
                target, jaw_tgt, wide_tgt, lvl = smp
                speaking = True
            jaw_tgt = min(1.0, max(jaw_tgt, jaw_em))
            wide_tgt = max(-1.0, min(1.0, wide_tgt + wide_em * (0.5 if speaking else 1.0)))
            self._jaw_spring.step(jaw_tgt, dt)
            self._wide_spring.step(wide_tgt, dt)
            if not speaking and not ek:
                if abs(self._jaw_spring.x) < 0.015:
                    self._jaw_spring.x = 0.0
                    self._jaw_spring.v = 0.0
                if abs(self._wide_spring.x) < 0.015:
                    self._wide_spring.x = 0.0
                    self._wide_spring.v = 0.0
            if target not in self.mouths:
                target = lipsync.REST
            if target != self._mouth_cur:
                self._mouth_prev = self._mouth_cur
                self._mouth_cur = target
                self._mouth_changed_at = now
            self._level += (lvl - self._level) * 0.35
            if speaking or ek or self.state in ("listening", "thinking", "searching", "warming", "alarm", "countdown"):
                self._idle_since = now
                self._sleep_blink = 0.0
                self._sleep_pitch = 0.0
                self._sleep_opacity = 1.0
                self._slept_hidden = False
            if speaking != self._speaking:
                self._speaking = speaking
                # swap neutral/talk face smoothly when speech starts/stops
                self._prev_expr_key = self._expr_key
                self._expr_changed_at = now

        # Natural blinking while awake
        if self._blink_start < 0 and now >= self._next_blink:
            self._blink_start = now
            self._double_blink = random.random() < 0.18
        if self._blink_start >= 0 and now - self._blink_start > (0.42 if self._double_blink else 0.16):
            self._blink_start = -1.0
            self._next_blink = now + random.uniform(2.4, 5.6)

        # Idle auto-sleep: after 30s idle, eyes close slowly 4 times then avatar fades off screen totally
        idle_el = now - self._idle_since
        if idle_el < 30.0:
            self._sleep_blink = 0.0
            self._sleep_pitch = 0.0
            self._sleep_opacity = 1.0
        else:
            t_sleep = idle_el - 30.0
            cycle_len = 2.0  # 4 slow closes = 8.0s total
            total_sleep = 4.0 * cycle_len
            if t_sleep >= total_sleep:
                self._sleep_blink = 1.0
                self._sleep_pitch = 0.16
                self._sleep_opacity = 0.0
                self._slept_hidden = True
            else:
                idx = int(t_sleep // cycle_len)
                u = (t_sleep - idx * cycle_len) / cycle_len
                if idx < 3:
                    if u < 0.55:
                        k = u / 0.55
                        self._sleep_blink = 0.15 * idx + (0.88 - 0.15 * idx) * (k * k * (3.0 - 2.0 * k))
                    else:
                        k = (u - 0.55) / 0.45
                        self._sleep_blink = 0.88 - (0.88 - 0.15 * (idx + 1)) * (k * k * (3.0 - 2.0 * k))
                    self._sleep_pitch = 0.03 * (idx + u)
                    self._sleep_opacity = 1.0
                else:
                    k = min(1.0, u / 0.48)
                    self._sleep_blink = 0.45 + 0.55 * (k * k * (3.0 - 2.0 * k))
                    self._sleep_pitch = 0.09 + 0.07 * min(1.0, u)
                    fade_u = max(0.0, (u - 0.35) / 0.65)
                    self._sleep_opacity = max(0.0, 1.0 - (fade_u * fade_u * (3.0 - 2.0 * fade_u)))

    @property
    def level(self) -> float:
        return self._level

    @property
    def jaw_open(self) -> float:
        return max(0.0, min(1.0, self._jaw_spring.x))

    @property
    def lip_wide(self) -> float:
        return max(-1.0, min(1.0, self._wide_spring.x))

    @property
    def speaking(self) -> bool:
        return self._speaking

    def _blink_amount(self, now: float) -> float:
        if self._blink_start < 0:
            return 0.0
        t = now - self._blink_start
        if self._double_blink and t > 0.21:
            t -= 0.21

        def one(tt):
            if tt < 0.06:
                return tt / 0.06
            if tt < 0.09:
                return 1.0
            if tt < 0.16:
                return 1.0 - (tt - 0.09) / 0.07
            return 0.0
        return max(0.0, min(1.0, one(t)))

    def _face_image(self, key: str, speaking: bool) -> QImage | None:
        if key == "neutral" or key not in self.expr:
            return self.base
        return (self.talk.get(key) if speaking else self.expr.get(key)) or self.base

    def _sc(self, img: QImage | None, size: int, canvas: int) -> QImage | None:
        """Asset pre-scaled to the output size (cached once, no per-frame resampling)."""
        if img is None or size == canvas:
            return img
        k = (img.cacheKey(), size)
        out = self._scaled.get(k)
        if out is None:
            s = size / canvas
            out = img.scaled(max(1, round(img.width() * s)), max(1, round(img.height() * s)),
                             Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self._scaled[k] = out
        return out

    # ---- compositor ----------------------------------------------------------------
    def compose(self, now: float | None = None, size: int | None = None) -> QImage | None:
        """Full face frame (premultiplied ARGB, `size` px square) for the current instant.

        Returns the *same* QImage object when nothing visible changed (cheap to detect upstream).
        """
        if not self.ensure_loaded():
            return None
        now = time.monotonic() if now is None else now
        with self._lock:
            key, pkey, e_at = self._expr_key, self._prev_expr_key, self._expr_changed_at
            m_cur, m_prev, m_at = self._mouth_cur, self._mouth_prev, self._mouth_changed_at
            speaking = self._speaking
            em_active = bool(self._emote_kind)
        canvas = int(self.rig.get("canvas", 256))
        size = canvas if size is None else int(size)
        fade = min(1.0, max(0.0, (now - e_at) / FACE_FADE))
        mf = min(1.0, max(0.0, (now - m_at) / MOUTH_FADE))
        blink = max(self._blink_amount(now), self._sleep_blink)
        show_mouth = speaking or em_active or m_cur != lipsync.REST or mf < 1.0
        ck = (size, key, speaking, pkey if fade < 1 else None, int(fade * 12),
              m_cur if show_mouth else None, m_prev if mf < 1 else None, int(mf * 6), int(round(blink * 24)))
        cached = self._compose_cache.get(size)
        if cached is not None and cached[0] == ck:
            return cached[1]
        s = size / canvas
        out = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
        out.fill(0)
        p = QPainter(out)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        cur_face = self._sc(self._face_image(key, speaking), size, canvas)
        if fade < 1.0:
            prev_face = self._sc(self._face_image(pkey, speaking), size, canvas)
            if prev_face is not None:
                p.drawImage(0, 0, prev_face)
            p.setOpacity(fade)
        if cur_face is not None:
            p.drawImage(0, 0, cur_face)
        p.setOpacity(1.0)

        if show_mouth:
            bx, by, _bw, _bh = self.rig["mouth"]["box"]
            ox, oy = int(round(bx * s)), int(round(by * s))
            prev_m = self._sc(self.mouths.get(m_prev), size, canvas)
            cur_m = self._sc(self.mouths.get(m_cur), size, canvas)
            if prev_m is not None and mf < 1.0:
                p.setOpacity(1.0 - mf)
                p.drawImage(ox, oy, prev_m)
            if cur_m is not None:
                p.setOpacity(mf if (prev_m is not None and mf < 1.0) else 1.0)
                p.drawImage(ox, oy, cur_m)
            p.setOpacity(1.0)

        if blink > 0.01:
            if getattr(self, "_blink_patch", None) is not None:
                p.setOpacity(blink)
                p.drawImage(0, 0, self._sc(self._blink_patch, size, canvas))
                p.setOpacity(1.0)
            else:
                p.save()
                p.scale(s, s)
                self._draw_lids(p, blink)
                p.restore()
        p.end()
        self._compose_cache[size] = (ck, out)
        return out

    def _draw_lids(self, p: QPainter, amount: float):
        """Natural anime eyelid close constrained strictly to the iris/sclera opening."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        amt = max(0.0, min(1.0, float(amount)))
        for i, e in enumerate(self.rig.get("eyes", [])):
            cx = float(e["cx"])
            cy = float(e["cy"]) + float(e["ry"]) * 0.08
            rx = float(e["rx"]) * 0.94
            ry = float(e["ry"]) * 0.86
            top = cy - ry
            lid_y = top + amt * (ry * 1.72)
            col = self._lid_colors[i] if i < len(self._lid_colors) else QColor(186, 122, 82)
            crease = self._lid_shadow_colors[i] if i < len(self._lid_shadow_colors) else QColor(145, 92, 62)

            clip = QPainterPath()
            clip.addEllipse(QPointF(cx, cy), rx, ry)
            p.save()
            p.setClipPath(clip)
            p.setPen(Qt.PenStyle.NoPen)
            grad = QLinearGradient(QPointF(cx, top), QPointF(cx, lid_y + 1.0))
            grad.setColorAt(0.0, col)
            grad.setColorAt(0.75, col)
            grad.setColorAt(1.0, crease)
            p.setBrush(grad)
            lid = QPainterPath()
            lid.moveTo(cx - rx - 2, top - 2)
            lid.lineTo(cx + rx + 2, top - 2)
            lid.lineTo(cx + rx + 2, lid_y)
            lid.quadTo(cx, lid_y + ry * 0.28 * amt, cx - rx - 2, lid_y)
            lid.closeSubpath()
            p.drawPath(lid)
            p.restore()

            lash = QColor(30, 18, 14, int(255 * min(1.0, amt * 1.45)))
            w = 1.3 + 1.5 * amt
            p.setPen(QPen(lash, w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            path = QPainterPath()
            path.moveTo(cx - rx * 0.96, lid_y - ry * 0.06)
            path.quadTo(cx, lid_y + ry * 0.28 * amt, cx + rx * 0.98, lid_y - ry * 0.10)
            p.drawPath(path)
        p.restore()


_ENGINE: AvatarEngine | None = None


def get_engine() -> AvatarEngine:
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = AvatarEngine()
    return _ENGINE


# =============================================================================
# Pill portrait (small circle inside the overlay)
# =============================================================================
_last_pill_update = [0.0]


def draw_avatar_portrait(p: QPainter, cx: float, cy: float, radius: float, state: str,
                         phase: float, rms: float = 0.0) -> bool:
    eng = get_engine()
    now = time.monotonic()
    if now - _last_pill_update[0] > 0.012:
        eng.update(now)
        _last_pill_update[0] = now
    face = eng.compose(now, size=96)
    if face is None:
        return False
    col = QColor(STATE_COLORS.get(state, "#38bdf8"))
    active = state in ACTIVE_STATES
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    halo_r = radius * (1.42 if active else 1.25)
    halo = QRadialGradient(QPointF(cx, cy), halo_r)
    hc = QColor(col)
    hc.setAlpha(110 if active else 55)
    halo.setColorAt(0.0, hc)
    halo.setColorAt(0.65, QColor(col.red(), col.green(), col.blue(), 24))
    halo.setColorAt(1.0, QColor(0, 0, 0, 0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(halo)
    p.drawEllipse(QPointF(cx, cy), halo_r, halo_r)

    clip = QPainterPath()
    clip.addEllipse(QPointF(cx, cy), radius, radius)
    p.save()
    p.setClipPath(clip)
    bg = QRadialGradient(QPointF(cx, cy - radius * 0.3), radius * 1.3)
    bg.setColorAt(0.0, QColor(48, 38, 82))
    bg.setColorAt(1.0, QColor(14, 16, 30))
    p.fillPath(clip, bg)
    nod = eng.level * radius * 0.04
    yaw = math.sin(phase * 0.7) * 5.0
    p.translate(cx, cy + nod)
    t = QTransform()
    t.rotate(yaw, Qt.Axis.YAxis)
    p.setTransform(t, True)
    sz = radius * 2.25
    p.drawImage(QRectF(-sz / 2, -sz * 0.47, sz, sz), face)
    p.resetTransform()
    # soft key light from upper left
    shade = QRadialGradient(QPointF(cx - radius * 0.45, cy - radius * 0.55), radius * 2.0)
    shade.setColorAt(0.0, QColor(255, 240, 220, 38))
    shade.setColorAt(0.55, QColor(0, 0, 0, 0))
    shade.setColorAt(1.0, QColor(0, 0, 0, 90))
    p.fillPath(clip, shade)
    p.restore()

    if active:
        ring = QConicalGradient(QPointF(cx, cy), -math.degrees(phase * 1.8))
        ring.setColorAt(0.0, col)
        ring.setColorAt(0.5, QColor(168, 85, 247))
        ring.setColorAt(1.0, col)
        p.setPen(QPen(ring, max(1.6, radius * 0.06)))
    else:
        rim = QColor(col)
        rim.setAlpha(150)
        p.setPen(QPen(rim, max(1.2, radius * 0.045)))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QPointF(cx, cy), radius, radius)
    p.restore()
    return True


# =============================================================================
# 2.5D renderer for the floating head
# =============================================================================
class DepthRenderer:
    """Depth-map parallax + elastic 2.5D jaw/cheek/lip-pucker + normal-mapped lighting."""

    PARALLAX = 30.0  # px on a 256 canvas at 1 rad

    def __init__(self, depth: np.ndarray, size: int, mouth_meta: dict | None = None):
        import cv2
        self.cv2 = cv2
        self.size = size
        d = cv2.resize(depth, (size, size), interpolation=cv2.INTER_LINEAR)
        self.d = d - float(np.median(d[d > 0.05])) if (d > 0.05).any() else d - 0.5
        yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
        self.xx, self.yy = xx, yy
        scale = size / 256.0
        self.scale = scale
        gy, gx = np.gradient(cv2.GaussianBlur(d, (0, 0), 5.0) * 26.0 * scale)
        nz = np.ones_like(d)
        n = np.sqrt(gx * gx + gy * gy + nz * nz)
        self.nx, self.ny, self.nz = -gx / n, -gy / n, nz / n
        self.k = self.PARALLAX * scale
        # Preserve full natural hair silhouette; only soften the very bottom neck edge
        bottom_fade = np.clip((size - 1.0 - yy) / max(4.0, size * 0.06), 0.0, 1.0).astype(np.float32)
        self.vignette = bottom_fade

        # Elastic 2.5D lower-face articulation weight maps (strictly below upper nose)
        mm = mouth_meta or {"cx": 127.0, "cy": 173.0, "rx": 29.5, "ry": 15.5}
        mcx = float(mm.get("cx", 127.0)) * scale
        mcy = float(mm.get("cy", 173.0)) * scale
        mrx = float(mm.get("rx", 29.5)) * scale
        mry = float(mm.get("ry", 15.5)) * scale
        dx = xx - mcx
        dy_jaw = yy - (mcy + mry * 1.1)
        g_jaw = np.exp(-((dx / (mrx * 1.7)) ** 2 + (dy_jaw / (mry * 2.2)) ** 2))
        upper_guard = np.clip((yy - (mcy - mry * 0.65)) / max(2.0, mry * 0.45), 0.0, 1.0)
        self.w_jaw = (g_jaw * upper_guard).astype(np.float32)

        dy_lip = yy - mcy
        g_lip = np.exp(-((dx / (mrx * 1.45)) ** 2 + (dy_lip / (mry * 1.45)) ** 2))
        self.w_corner_x = ((dx / max(4.0, mrx * 1.4)) * g_lip * upper_guard).astype(np.float32)
        self.w_cheek_y = (np.exp(-((np.abs(dx) - mrx * 0.9) / max(4.0, mrx * 0.8)) ** 2) * g_lip * upper_guard).astype(np.float32)

    def render(self, face_rgba: np.ndarray, yaw: float, pitch: float,
               jaw_open: float = 0.0, lip_wide: float = 0.0,
               light_tint=(1.0, 0.97, 0.93)) -> np.ndarray:
        cv2 = self.cv2
        if face_rgba.shape[0] != self.size:
            face_rgba = cv2.resize(face_rgba, (self.size, self.size), interpolation=cv2.INTER_AREA)
        sy, sp = math.sin(yaw), math.sin(pitch)
        mx = self.xx - self.k * self.d * sy
        my = self.yy - self.k * self.d * sp
        if abs(jaw_open) > 0.008 or abs(lip_wide) > 0.008:
            sc = self.scale
            mx = mx - self.w_corner_x * (lip_wide * 2.2 * sc)
            my = my - self.w_jaw * (jaw_open * 2.8 * sc) + self.w_cheek_y * (max(0.0, lip_wide) * 1.4 * sc)
        warped = cv2.remap(face_rgba, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        # rotate normals with the head, light stays fixed (upper-left, toward viewer)
        cy_ = math.cos(yaw)
        nx = self.nx * cy_ + self.nz * sy
        nz = -self.nx * sy + self.nz * cy_
        ny = self.ny * math.cos(pitch) - nz * sp
        lx, ly, lz = -0.42, -0.55, 0.72
        ndl = np.clip(nx * lx + ny * ly + nz * lz, 0.0, 1.0)
        hx, hy, hz = lx, ly, lz + 1.0
        hn = math.sqrt(hx * hx + hy * hy + hz * hz)
        h = np.clip((nx * hx + ny * hy + nz * hz) / hn, 0.0, 1.0)
        h *= h; h *= h; h *= h; h *= h; h *= h   # ^32 without pow()
        spec = h * (0.10 * 255.0)
        shade = 0.82 + 0.26 * ndl
        if jaw_open > 0.02:
            shade = shade * (1.0 - 0.08 * jaw_open * self.w_jaw)
        a = warped[:, :, 3].astype(np.float32) * (1.0 / 255.0)
        rgb = warped[:, :, :3].astype(np.float32)
        rgb *= (shade[:, :, None] * self._tint(light_tint))
        rgb += (spec * a)[:, :, None]
        np.clip(rgb, 0, 255, out=rgb)
        warped[:, :, :3] = rgb.astype(np.uint8)
        return warped

    def _tint(self, light_tint):
        return np.array([light_tint[2], light_tint[1], light_tint[0]], np.float32)  # BGR

    def prepare(self, face_rgba: np.ndarray) -> np.ndarray:
        """Apply the oval vignette once per distinct composed face."""
        if face_rgba.shape[0] != self.size:
            face_rgba = self.cv2.resize(face_rgba, (self.size, self.size), interpolation=self.cv2.INTER_AREA)
        return (face_rgba.astype(np.float32) * self.vignette[:, :, None]).astype(np.uint8)


class FloatingAvatar(QWidget):
    """Draggable 2.5D floating head pinned across all workspaces (immune to Win+D)."""

    mode_changed = pyqtSignal(str)
    hub_requested = pyqtSignal()
    wake_requested = pyqtSignal()

    W, H = 228, 238
    R = 86              # radius of the round portrait
    CY = 112            # its centre (the glow needs room all round)
    HEAD = 190          # rendered head size in px
    RENDER = 192        # internal render resolution for warp/lighting

    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        if sys.platform == "darwin":
            self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setFixedSize(self.W, self.H)
        self.state = "idle"
        self.phase = 0.0
        self._drag_offset: QPoint | None = None
        self._yaw = _Spring(6.5)
        self._pitch = _Spring(6.5)
        self._roll = _Spring(5.0)
        self._last_t = time.monotonic()
        self._last_cursor = QCursor.pos()
        self._cursor_moved_at = 0.0
        self._prev_level = 0.0
        self._nod = 0.0
        self._glow = 0.0            # smoothed voice level that drives the ring
        self._state_changed_at = time.monotonic()
        self._frame: QImage | None = None
        self._shadow: QImage | None = None
        self._renderer: DepthRenderer | None = None
        self._load_pos()
        self._anim = QTimer(self, interval=33, timeout=self._tick)
        self._anim.start()

    # ---- window plumbing -----------------------------------------------------------
    def _load_pos(self):
        try:
            if POS_FILE.exists():
                d = json.loads(POS_FILE.read_text(encoding="utf-8"))
                self.move(int(d["x"]), int(d["y"]))
                return
        except Exception:
            pass
        scr = QApplication.primaryScreen()
        if scr:
            r = scr.availableGeometry()
            self.move(r.right() - self.W - 24, r.bottom() - self.H - 24)

    def _save_pos(self):
        try:
            POS_FILE.parent.mkdir(parents=True, exist_ok=True)
            POS_FILE.write_text(json.dumps({"x": self.x(), "y": self.y()}), encoding="utf-8")
        except Exception:
            pass

    def ensure_on_screen(self):
        scr = QApplication.primaryScreen()
        if not scr:
            return
        r = scr.availableGeometry()
        cx, cy = self.x() + self.W // 2, self.y() + self.H // 2
        if not r.contains(QPoint(cx, cy)):
            self.move(r.right() - self.W - 24, r.bottom() - self.H - 24)
            self._save_pos()

    def _pin_all_desktops(self):
        if sys.platform == "darwin":
            import mac_platform
            mac_platform.pin_window_all_spaces(int(self.winId()))
            return
        xprop = shutil.which("xprop")
        if not xprop:
            return
        try:
            wid = str(int(self.winId()))
            for args in (
                ["-id", wid, "-f", "_NET_WM_WINDOW_TYPE", "32a", "-set", "_NET_WM_WINDOW_TYPE", "_NET_WM_WINDOW_TYPE_DOCK"],
                ["-id", wid, "-f", "_NET_WM_DESKTOP", "32c", "-set", "_NET_WM_DESKTOP", "4294967295"],
                ["-id", wid, "-f", "_NET_WM_STATE", "32a", "-set", "_NET_WM_STATE",
                 "_NET_WM_STATE_STICKY,_NET_WM_STATE_ABOVE,_NET_WM_STATE_SKIP_TASKBAR,_NET_WM_STATE_SKIP_PAGER"],
            ):
                subprocess.run([xprop, *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.5)
        except Exception:
            pass

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(40, self._pin_all_desktops)

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.Type.WindowStateChange and (self.windowState() & Qt.WindowState.WindowMinimized):
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
            self.showNormal()
            self.raise_()
            QTimer.singleShot(40, self._pin_all_desktops)

    def set_state(self, state: str, text: str = ""):
        if state != self.state:
            self._state_changed_at = time.monotonic()
            if self._anim.interval() != 33:
                self._anim.setInterval(33)
        self.state = state
        eng = get_engine()
        eng.set_state(state, text)
        if state in ("listening", "thinking", "searching", "warming", "alarm", "countdown", "speaking"):
            if getattr(config, "AVATAR_MODE", "both") in ("both", "floating") and eng.available():
                self.setWindowOpacity(1.0)
                if not self.isVisible():
                    self.show()

    # ---- animation --------------------------------------------------------------------
    def _pose_targets(self, now: float, level: float):
        t = now
        # idle life: slow layered drift
        yaw = 0.07 * math.sin(t * 0.37) + 0.035 * math.sin(t * 0.91 + 1.3)
        pitch = 0.04 * math.sin(t * 0.29 + 0.7) + 0.02 * math.sin(t * 1.13)
        roll = 0.025 * math.sin(t * 0.23 + 2.1)
        st = self.state
        since = now - self._state_changed_at
        if st == "thinking" or st == "searching" or st == "warming":
            yaw += -0.16
            pitch += -0.13
            roll += 0.05
        elif st == "listening":
            pitch += 0.06
            roll += -0.06
        elif st == "error":
            yaw += 0.16 * math.sin(since * 16.0) * math.exp(-since * 2.4)
        elif st == "done":
            roll += 0.07 * math.exp(-since * 0.8)
        # speech: nods on loudness onsets + gentle sway
        onset = max(0.0, level - self._prev_level)
        self._prev_level = level
        self._nod = max(self._nod * 0.86, onset * 2.2)
        pitch += 0.09 * self._nod + 0.03 * level
        roll += 0.03 * math.sin(t * 2.3) * level
        _ek, _j_em, _w_em, p_em, r_em = get_engine().emote_state(now)
        pitch += p_em + get_engine()._sleep_pitch
        roll += r_em
        # look toward the cursor when the user is moving it
        cur = QCursor.pos()
        if cur != self._last_cursor:
            self._last_cursor = cur
            self._cursor_moved_at = now
        if now - self._cursor_moved_at < 2.5:
            c = self.mapToGlobal(QPoint(self.W // 2, self.CY))
            dx, dy = cur.x() - c.x(), cur.y() - c.y()
            w = min(1.0, (2.5 - (now - self._cursor_moved_at)) / 0.8)
            yaw += w * max(-0.26, min(0.26, dx / 900.0))
            pitch += w * max(-0.16, min(0.16, dy / 900.0))
        return yaw, pitch, roll

    def _tick(self):
        if not self.isVisible():
            return
        now = time.monotonic()
        eng = get_engine()
        # Adaptive FPS: 30 fps when speaking/emoting/active/blinking/sleeping/tracking cursor, 12 fps when idle
        idle_el = now - eng._idle_since
        sleeping_now = idle_el >= 30.0
        blinking_now = eng._blink_start >= 0
        busy = (eng.speaking or bool(eng._emote_kind) or blinking_now
                or (now - self._cursor_moved_at) < 2.0
                or self.state in ACTIVE_STATES or lipsync.TIMELINE.sample(now) is not None)
        target_ms = 33 if busy else (160 if idle_el < 6.0 else 1200)
        if self._anim.interval() != target_ms:
            self._anim.setInterval(target_ms)
        self._last_full = now
        dt = min(0.05, max(0.001, now - self._last_t))
        self._last_t = now
        self.phase = (self.phase + 0.065) % (2 * math.pi)
        eng.update(now)
        if eng._slept_hidden or eng._sleep_opacity <= 0.01:
            self.setWindowOpacity(0.0)
            self.hide()
            return
        if abs(self.windowOpacity() - eng._sleep_opacity) > 0.01:
            self.setWindowOpacity(eng._sleep_opacity)
        lv = max(0.0, min(1.0, float(eng.level)))
        self._glow += (lv - self._glow) * (0.5 if lv > self._glow else 0.18)     # quick up, slow down
        ty, tp, tr = self._pose_targets(now, eng.level)
        yaw = self._yaw.step(ty, dt)
        pitch = self._pitch.step(tp, dt)
        self._roll.step(tr, dt)
        face = eng.compose(now, size=self.RENDER)
        if face is None:
            self._frame = None
            self.update()
            return
        if self._renderer is None and eng.depth is not None:
            try:
                self._renderer = DepthRenderer(eng.depth, self.RENDER, eng.rig.get("mouth"))
            except Exception:
                self._renderer = None
        if self._renderer is not None:
            fk = face.cacheKey()
            if fk != getattr(self, "_face_key", None):
                self._face_key = fk
                self._face_np = self._renderer.prepare(_qimage_to_np(face))
                self._pose_drawn = None
            jaw_o, lip_w = eng.jaw_open, eng.lip_wide
            pose = (round(yaw / 0.0025), round(pitch / 0.0025),
                    round(jaw_o * 40), round(lip_w * 30), self.state)
            if pose != getattr(self, "_pose_drawn", None) or self._frame is None:
                self._pose_drawn = pose
                out = self._renderer.render(self._face_np.copy(), yaw, pitch, jaw_open=jaw_o, lip_wide=lip_w)
                self._frame = _np_to_qimage(out)
        else:
            self._frame = face
            self._shadow = None
        self.update()

    def _make_shadow(self, alpha: np.ndarray) -> QImage | None:
        try:
            import cv2
            sig = max(4.0, alpha.shape[0] * 0.042)
            blur = cv2.GaussianBlur(alpha.astype(np.float32), (0, 0), sig)
            sa = np.clip(blur * 0.58, 0, 155).astype(np.uint8)
            rgba = np.zeros(alpha.shape + (4,), np.uint8)
            rgba[:, :, 3] = sa
            return _np_to_qimage(rgba)
        except Exception:
            return None

    def paintEvent(self, _):
        """A round portrait: the head moves in 2.5D behind a porthole, and the ring round it shows
        what Delilah is doing (colour = state, brightness and ripples = her voice)."""
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        if self._frame is None:
            p.end()
            return
        now = time.monotonic()
        yaw, pitch, roll = self._yaw.x, self._pitch.x, self._roll.x
        st = self.state
        col = QColor(STATE_COLORS.get(st, "#38bdf8"))
        cr, cg, cb = col.red(), col.green(), col.blue()
        active = st in ACTIVE_STATES
        lvl = self._glow
        since = now - self._state_changed_at
        flash = math.exp(-since * 3.2)                       # brief flare whenever the state changes
        pulse = 0.5 + 0.5 * math.sin(now * (4.4 if st == "listening" else 2.7))
        if st == "speaking":
            energy = 0.25 + 0.75 * min(1.0, lvl * 1.6)
        elif active:
            energy = 0.35 + 0.4 * pulse
        else:
            energy = 0.0
        energy = min(1.0, energy + 0.55 * flash * (1.0 if active or st in ("done", "error") else 0.0))
        breathe = 1.0 + 0.007 * math.sin(now * 1.55)
        bob = math.sin(now * 1.55) * 1.8
        R = float(self.R)
        cx, cy = self.W / 2.0, self.CY + bob
        c = QPointF(cx, cy)
        p.setPen(Qt.PenStyle.NoPen)

        # ground shadow: tightens as she rises
        gw = R * (0.62 - bob * 0.012)
        gs = QRadialGradient(QPointF(0, 0), gw)
        gs.setColorAt(0.0, QColor(0, 0, 0, 62))
        gs.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.save()
        p.translate(cx, self.H - 11)
        p.scale(1.0, 0.2)
        p.setBrush(gs)
        p.drawEllipse(QPointF(0, 0), gw, gw)
        p.restore()

        # soft drop shadow under the disc
        dr = R * 1.17
        ds = QRadialGradient(QPointF(cx, cy + 6), dr)
        ds.setColorAt(0.0, QColor(0, 0, 0, 0))
        ds.setColorAt(0.78, QColor(0, 0, 0, 78))
        ds.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setBrush(ds)
        p.drawEllipse(QPointF(cx, cy + 6), dr, dr)

        # state glow
        hr = R * (1.14 + 0.13 * energy)
        halo = QRadialGradient(c, hr)
        edge = R / hr
        halo.setColorAt(0.0, QColor(cr, cg, cb, 0))
        halo.setColorAt(max(0.0, edge - 0.08), QColor(cr, cg, cb, 0))
        halo.setColorAt(edge, QColor(cr, cg, cb, int(46 + 150 * energy)))
        halo.setColorAt(1.0, QColor(cr, cg, cb, 0))
        p.setBrush(halo)
        p.drawEllipse(c, hr, hr)

        # the porthole
        clip = QPainterPath()
        clip.addEllipse(c, R, R)
        p.save()
        p.setClipPath(clip)
        bg = QLinearGradient(cx, cy - R, cx, cy + R)
        bg.setColorAt(0.0, QColor(74, 62, 132))
        bg.setColorAt(1.0, QColor(22, 20, 46))
        p.fillPath(clip, bg)
        hs = R * 2.06
        t = QTransform()
        t.translate(cx - yaw * 9.0, cy + R * 0.02 - pitch * 6.0)     # the head shifts behind the frame
        t.rotate(math.degrees(yaw) * 0.55, Qt.Axis.YAxis)
        t.rotate(-math.degrees(pitch) * 0.45, Qt.Axis.XAxis)
        t.rotate(math.degrees(roll))
        t.scale(breathe, breathe)
        p.setTransform(t)
        p.drawImage(QRectF(-hs / 2, -hs / 2, hs, hs), self._frame)
        p.resetTransform()
        vg = QRadialGradient(c, R)                                    # feathered edge
        vg.setColorAt(0.0, QColor(0, 0, 0, 0))
        vg.setColorAt(0.8, QColor(0, 0, 0, 0))
        vg.setColorAt(1.0, QColor(12, 10, 30, 115))
        p.fillPath(clip, vg)
        key = QRadialGradient(QPointF(cx - R * 0.5, cy - R * 0.62), R * 1.25)    # key light, upper left
        key.setColorAt(0.0, QColor(255, 244, 226, 44))
        key.setColorAt(0.6, QColor(255, 244, 226, 0))
        p.fillPath(clip, key)
        if energy > 0.01:                                             # state colour washes up from below
            wash = QLinearGradient(cx, cy + R * 0.25, cx, cy + R)
            wash.setColorAt(0.0, QColor(cr, cg, cb, 0))
            wash.setColorAt(1.0, QColor(cr, cg, cb, int(70 * energy)))
            p.fillPath(clip, wash)
        p.restore()

        # ripples: sound leaving her when she speaks, arriving when she listens
        p.setBrush(Qt.BrushStyle.NoBrush)
        if st == "speaking" and lvl > 0.02:
            for k in range(2):
                f = (now * 0.9 + k * 0.5) % 1.0
                p.setPen(QPen(QColor(cr, cg, cb, int(170 * (1.0 - f) * min(1.0, lvl * 2.2))), 1.6))
                p.drawEllipse(c, R + 3 + f * 15, R + 3 + f * 15)
        elif st == "listening":
            f = 1.0 - (now * 0.7) % 1.0
            p.setPen(QPen(QColor(cr, cg, cb, int(120 * (1.0 - f))), 1.4))
            p.drawEllipse(c, R + 3 + f * 15, R + 3 + f * 15)

        # the ring: state colour, sweeping while she is busy
        w = 2.2 + 2.0 * energy
        if active:
            ring = QConicalGradient(c, -math.degrees(now * (3.4 if st in ("thinking", "searching", "warming") else 1.5)))
            ring.setColorAt(0.0, col)
            ring.setColorAt(0.5, QColor(196, 150, 255))
            ring.setColorAt(1.0, col)
            p.setPen(QPen(QBrush(ring), w))
        else:
            p.setPen(QPen(QColor(cr, cg, cb, 150 + int(100 * energy)), w))
        p.drawEllipse(c, R, R)
        p.setPen(QPen(QColor(0, 0, 0, 46), 1.0))                      # hairline keeps it crisp on light wallpapers
        p.drawEllipse(c, R + w / 2 + 0.5, R + w / 2 + 0.5)
        gl = QLinearGradient(cx - R, cy - R, cx + R * 0.3, cy + R * 0.3)   # glass highlight, upper left
        gl.setColorAt(0.0, QColor(255, 255, 255, 190))
        gl.setColorAt(0.55, QColor(255, 255, 255, 0))
        p.setPen(QPen(QBrush(gl), 1.2))
        p.drawEllipse(c, R - w / 2 - 0.6, R - w / 2 - 0.6)
        p.end()

    # ---- input -----------------------------------------------------------------------
    def mousePressEvent(self, e):
        get_engine().wake_activity()
        self.setWindowOpacity(1.0)
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self._drag_offset is not None and (e.buttons() & Qt.MouseButton.LeftButton):
            self.move(e.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._drag_offset is not None:
            self._drag_offset = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self._save_pos()

    def mouseDoubleClickEvent(self, _):
        self.wake_requested.emit()

    def contextMenuEvent(self, e):
        m = QMenu(self)
        cur = getattr(config, "AVATAR_MODE", "both")
        for key, lbl in (("both", "Avatar: Floating + Pill"), ("floating", "Avatar: Floating Head Only"),
                         ("pill", "Avatar: Inside Pill Only"), ("orb", "Avatar: Classic Orb Only")):
            act = QAction(("✓ " if cur == key else "   ") + lbl, m)
            act.triggered.connect(lambda _=False, k=key: self.mode_changed.emit(k))
            m.addAction(act)
        m.addSeparator()
        a_hub = QAction("Open Delilah Hub", m)
        a_hub.triggered.connect(self.hub_requested.emit)
        m.addAction(a_hub)
        m.exec(e.globalPos())
