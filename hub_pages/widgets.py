"""Animated shell widgets: Delilah's state orb and the voice waveform."""
import math

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QRadialGradient
from PyQt6.QtWidgets import QWidget

from ui_kit import ACCENT, C


class OrbGroup:
    """Drives several StateOrbs (sidebar + Overview hero) as one."""

    def __init__(self, *orbs):
        self.orbs = list(orbs)

    def add(self, orb):
        orb.set_state(self._state)
        self.orbs.append(orb)

    @property
    def _state(self):
        return self.orbs[0]._state

    def set_state(self, state: str):
        for o in self.orbs:
            o.set_state(state)


class StateOrb(QWidget):
    """Animated radial glowing orb reflecting Delilah's live voice/agent state (0% idle CPU)."""

    _COLORS = {
        "idle": ACCENT,
        "done": C["good"],
        "speaking": C["good"],
        "listening": C["info"],
        "searching": C["info"],
        "thinking": "#c084fc",
        "alarm": C["alarm"],
        "error": C["bad"],
        "off": C["mute"],
    }

    def __init__(self, size: int = 40):
        super().__init__()
        self.setFixedSize(size, size)
        self._state = "idle"
        self._phase = 0.0
        self._anim = QTimer(self)
        self._anim.setInterval(40)
        self._anim.timeout.connect(self._step)
        self._revert = QTimer(self)
        self._revert.setSingleShot(True)
        self._revert.timeout.connect(lambda: self.set_state("idle"))

    def set_state(self, state: str):
        self._COLORS.update({
            "idle": C["accent"], "done": C["good"], "speaking": C["good"],
            "listening": C["info"], "searching": C["info"], "thinking": "#60a5fa",
            "alarm": C["alarm"], "error": C["bad"], "off": C["mute"],
        })
        st = state if state in self._COLORS else "idle"
        self._state = st
        active = st in ("listening", "speaking", "searching", "thinking", "alarm")
        if active:
            if not self._anim.isActive():
                self._anim.start()
            self._revert.start(8000)
        elif st in ("done", "error"):
            self._anim.stop()
            self._phase = 0.0
            self._revert.start(5000)
        else:
            self._anim.stop()
            self._revert.stop()
            self._phase = 0.0
        self.update()

    def _step(self):
        self._phase = (self._phase + 0.18) % (2 * math.pi)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0
        col = QColor(self._COLORS.get(self._state, ACCENT))
        pulse = 0.5 + 0.5 * math.sin(self._phase) if self._anim.isActive() else 0.25

        halo_r = min(w, h) * (0.40 + 0.09 * pulse)
        halo = QRadialGradient(QPointF(cx, cy), halo_r)
        c1 = QColor(col)
        c1.setAlpha(int(95 + 75 * pulse))
        c2 = QColor(col)
        c2.setAlpha(0)
        halo.setColorAt(0.0, c1)
        halo.setColorAt(1.0, c2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(QPointF(cx, cy), halo_r, halo_r)

        core_r = min(w, h) * (0.27 + 0.03 * pulse)
        core = QRadialGradient(QPointF(cx - core_r * 0.28, cy - core_r * 0.28), core_r * 1.35)
        hi = QColor(col).lighter(145)
        lo = QColor(col).darker(125)
        core.setColorAt(0.0, hi)
        core.setColorAt(0.7, col)
        core.setColorAt(1.0, lo)
        p.setBrush(core)
        p.drawEllipse(QPointF(cx, cy), core_r, core_r)


class AudioWaveform(QWidget):
    """7-bar live waveform synced to Delilah's mic ('listening') and Kokoro TTS ('speaking').

    ink: colour key for the idle dots (e.g. "primary_ink" on the dark sidebar heading)."""
    mode_changed = pyqtSignal(str)
    clicked = pyqtSignal()

    def __init__(self, ink: str = "mute"):
        super().__init__()
        self.setFixedSize(48, 24)
        self._ink = ink
        self._mode = "idle"
        self._phase = 0.0
        self._anim = QTimer(self)
        self._anim.setInterval(45)
        self._anim.timeout.connect(self._step)
        self._safety = QTimer(self)
        self._safety.setSingleShot(True)
        self._safety.timeout.connect(lambda: self.set_mode("idle"))

    def set_mode(self, mode: str):
        m = mode if mode in ("idle", "listening", "speaking") else "idle"
        changed = m != self._mode
        self._mode = m
        if m in ("listening", "speaking"):
            if not self._anim.isActive():
                self._anim.start()
            self._safety.start(12000)
        else:
            self._anim.stop()
            self._safety.stop()
            self._phase = 0.0
        self.update()
        if changed:
            self.mode_changed.emit(m)

    @property
    def active(self) -> bool:
        return self._mode != "idle"

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(e)

    def _step(self):
        self._phase = (self._phase + 0.28) % (2 * math.pi)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        if self._mode == "idle":
            dot = QColor(C.get(self._ink, C["mute"]))
            if self._ink != "mute":
                dot.setAlpha(110)
            p.setBrush(dot)
            cy = self.height() / 2.0
            for i in range(7):
                x = 4.0 + i * 6.0
                p.drawRoundedRect(QRectF(x, cy - 1.5, 3.0, 3.0), 1.5, 1.5)
            return
        col = QColor(C["good"] if self._mode == "speaking" else C["info"])
        p.setBrush(col)
        cy = self.height() / 2.0
        for i in range(7):
            env = 1.0 - abs(i - 3) * 0.14
            h = 4.0 + 16.0 * env * abs(math.sin(self._phase * (1.1 + i * 0.15) + i * 0.7))
            x = 4.0 + i * 6.0
            p.drawRoundedRect(QRectF(x, cy - h / 2.0, 3.2, h), 1.6, 1.6)
