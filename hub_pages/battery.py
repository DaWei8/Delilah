"""The "Battery & power" card: charge, time left, health and capacity, power mode, and the two
on-battery settings. Reads power.status() off the UI thread."""
from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

import ui_kit as ui
from ui_kit import C, Segmented, text

from hub_pages import kit
from hub_pages.common import run_bg
from hub_pages.kit import _color, _f, qc


def _short(minutes) -> str:
    if minutes is None:
        return "—"
    m = int(round(minutes))
    return f"{m} min" if m < 60 else f"{m // 60}h {m % 60:02d}m"


class CapacityBar(QWidget):
    """One bar the width of the capacity the battery was built for: what it has lost (hatched),
    what it can still hold (tinted) and the charge in it now (solid). A tick marks the charge limit."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(50)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.s: dict = {}

    def set(self, s: dict):
        self.s = s or {}
        self.update()

    def _fracs(self):
        s = self.s
        design = s.get("design_wh") or s.get("full_wh") or 0
        if not design:
            return 0.0, 0.0
        return min(1.0, (s.get("full_wh") or 0) / design), min(1.0, (s.get("now_wh") or 0) / design)

    def mouseMoveEvent(self, e):
        s = self.s
        if not s or not s.get("design_wh"):
            return
        full, now = self._fracs()
        x = e.position().x() / max(1, self.width())
        if x <= now:
            tip = f"In it now: {s['now_wh']:g} Wh ({s['percent']}%)"
        elif x <= full:
            tip = f"Can hold when full: {s['full_wh']:g} Wh"
        else:
            tip = f"Lost to wear: {s['design_wh'] - s['full_wh']:.1f} Wh of the {s['design_wh']:g} Wh it was built for"
        self.setToolTip(tip)

    def paintEvent(self, _):
        s = self.s
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, bar_h, top = float(self.width()), 18.0, 2.0
        full, now = self._fracs()
        col = qc(_color("good" if (s.get("percent") or 0) > 25 else "warn" if (s.get("percent") or 0) > 10 else "bad"))
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, top, w, bar_h), 6, 6)
        p.setClipPath(clip)
        p.fillRect(QRectF(0, top, w, bar_h), qc(C["line"]))
        lost = QColor(qc(C["dim"]))
        lost.setAlpha(70)
        p.fillRect(QRectF(full * w, top, w - full * w, bar_h), QBrush(lost, Qt.BrushStyle.BDiagPattern))
        tint = QColor(col)
        tint.setAlpha(64)
        p.fillRect(QRectF(0, top, full * w, bar_h), tint)
        p.fillRect(QRectF(0, top, now * w, bar_h), col)
        gap = qc(C["panel"])                                   # 2 px gaps between the parts
        for f in (now, full):
            if 0.004 < f < 0.996:
                p.fillRect(QRectF(f * w - 1, top, 2, bar_h), gap)
        p.setClipping(False)
        end = s.get("limit_end")
        if end and end < 100 and full:
            x = full * w * end / 100
            p.setPen(QPen(qc(C["text"]), 1.4))
            p.drawLine(int(x), int(top - 2), int(x), int(top + bar_h + 2))
        # legend: a swatch and plain text, never coloured text
        items = [(col, f"In it now  {s.get('now_wh', 0):g} Wh"),
                 (tint, f"Holds when full  {s.get('full_wh', 0):g} Wh"),
                 (lost, f"Built for  {s.get('design_wh', 0):g} Wh")]
        p.setFont(_f(self, 12))
        fm = p.fontMetrics()
        x, y = 0.0, top + bar_h + 16
        for c, lbl in items:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c if c is not lost else QBrush(lost, Qt.BrushStyle.BDiagPattern))
            p.drawRoundedRect(QRectF(x, y, 10, 10), 3, 3)
            p.setPen(qc(C["dim"]))
            p.drawText(QRectF(x + 16, y - 4, fm.horizontalAdvance(lbl) + 4, 18),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, lbl)
            x += fm.horizontalAdvance(lbl) + 40
        p.end()


class BatteryPanel(QWidget):
    """Hidden on a computer with no battery."""

    def __init__(self):
        super().__init__()
        import power
        self.power = power
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.modes = power.profiles()
        self.mode = Segmented([(m, power.PROFILE_NAMES[m]) for m in self.modes]) if self.modes else None
        if self.mode:
            self.mode.changed.connect(self._set_mode)
            self.mode.setToolTip("Power saver stretches the battery; performance uses more for speed.")
        box, v, self.note = kit.panel("Battery & power", *([self.mode] if self.mode else []))
        self.k_charge = kit.StatTile("Charge", "battery", "good")
        self.k_left = kit.StatTile("Time left", "timer", "info")
        self.k_health = kit.StatTile("Battery health", "heart", "accent")
        self.k_draw = kit.StatTile("Power draw", "bolt", "warn")
        v.addWidget(kit.tile_row(self.k_charge, self.k_left, self.k_health, self.k_draw, min_col=170))
        v.addSpacing(4)
        self.bar = CapacityBar()
        v.addWidget(self.bar)
        self.detail = text("", "faint")
        self.detail.setWordWrap(True)
        v.addWidget(self.detail)
        v.addSpacing(2)
        self.t_auto = self._toggle(v, power.AUTO, "Save power on battery",
                                   "Switch to power saver when unplugged, and back when plugged in.")
        self.t_defer = self._toggle(v, power.DEFER, "Pause Delilah's background work on battery",
                                    "Sorting windows with the local model and deep email checks wait for the charger.")
        lay.addWidget(box)
        self._busy = False
        self.hide()

    def _toggle(self, v, key: str, title: str, sub: str) -> ui.ToggleSwitch:
        row = QHBoxLayout()
        row.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addWidget(text(title))
        lbl = text(sub, "faint")
        lbl.setWordWrap(True)
        col.addWidget(lbl)
        row.addLayout(col, 1)
        sw = ui.ToggleSwitch(self.power.setting(key))
        sw.toggled.connect(lambda on, k=key: self.power.set_setting(k, on))
        row.addWidget(sw, 0, Qt.AlignmentFlag.AlignVCenter)
        v.addLayout(row)
        return sw

    def _set_mode(self, key: str):
        err = self.power.set_profile(key)
        if err:
            ui.toast(self, err)
        self.refresh()

    def refresh(self):
        if self._busy:
            return
        self._busy = True
        run_bg(self.power.status, self._show)

    def _show(self, s):
        self._busy = False
        if not isinstance(s, dict) or not s:
            self.hide()
            return
        self.show()
        pw = self.power
        pct, state = s["percent"], s["state"]
        word = {"discharging": "On battery", "charging": "Charging", "full": "Full, plugged in"}.get(state, "Plugged in")
        self.k_charge.color = "good" if pct > 25 else "warn" if pct > 10 else "bad"
        self.k_charge.set(f"{pct}%", word, value_color="" if pct > 25 or state != "discharging" else "bad")
        if state == "discharging":
            low = s["minutes"] is not None and s["minutes"] <= pw.warn_minutes()
            self.k_left.set(_short(s["minutes"]), "until it runs out", value_color="bad" if low else "",
                            tip="Estimated from how much power the laptop is drawing now.")
        elif state == "charging" and s["minutes"]:
            self.k_left.set(_short(s["minutes"]), f"until charged to {s['limit_end'] or 100}%")
        else:
            self.k_left.set("—", "Plugged in")
        h = s["health"]
        if h is None:
            self.k_health.set("—", "Not reported by this battery")
        else:
            self.k_health.set(f"{h}%", pw.health_word(h) + (" · worth replacing" if h < 40 else ""),
                              value_color="bad" if h < 40 else "warn" if h < 60 else "",
                              tip=f"It can hold {s['full_wh']:g} Wh of the {s['design_wh']:g} Wh it was built for.")
        self.k_draw.set(f"{s['watts']:g} W" if s["watts"] else "—",
                        "from the battery" if state == "discharging" else "into the battery" if state == "charging" else "")
        self.bar.set(s)
        self.bar.setVisible(bool(s.get("design_wh")))
        bits = [" ".join(x for x in (s["vendor"], s["model"]) if x), s["technology"]]
        if s["limit_end"] and s["limit_end"] < 100:
            bits.append(f"Charging stops at {s['limit_end']}% and resumes below {s['limit_start']}%"
                        if s["limit_start"] else f"Charging stops at {s['limit_end']}%")
        bits.append(f"{s['cycles']} charge cycles" if s["cycles"] else "Charge cycles not reported")
        self.detail.setText("  ·  ".join(b for b in bits if b))
        self.note.setText(word)
        if self.mode and s["profile"] in self.modes and self.mode.current != s["profile"]:
            for k, b in self.mode.buttons.items():
                b.setChecked(k == s["profile"])
            self.mode.current = s["profile"]
        for sw, key in ((self.t_auto, pw.AUTO), (self.t_defer, pw.DEFER)):
            if sw.isChecked() != pw.setting(key):
                sw.setChecked(pw.setting(key))
