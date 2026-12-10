"""Delilah Hub: System Performance. Processor, memory, battery and storage in one place: what is
using them now, how they moved over time, what spiked or crashed, and what Delilah suggests.

Everything here is read-only. Delilah never closes an app, frees memory or deletes a file."""
import datetime as dt
import time

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QToolTip, QVBoxLayout, QWidget

import ui_kit as ui
from ui_kit import C, Segmented, text

from hub_pages import kit
from hub_pages.battery import BatteryPanel
from hub_pages.common import Page, run_bg
from hub_pages.kit import _color, _f, qc
from hub_pages.storage import StorageSection

RANGES = [("1h", "Last hour", 3600), ("24h", "24 hours", 86400), ("7d", "7 days", 7 * 86400)]
LEVEL = {"bad": ("bad", "alert"), "warn": ("warn", "alert"), "info": ("info", "info")}
AREA_TAB = {"memory": "usage", "cpu": "usage", "battery": "battery", "storage": "storage",
            "crashes": "health", "system": "usage"}


def _dark() -> bool:
    return qc(C["panel"]).lightness() < 128


def series_colors() -> tuple[str, str]:
    """Processor, memory. A blue and an orange that stay apart for colour-blind readers
    (checked with the dataviz palette validator on both light and dark surfaces)."""
    return ("#3b8fe8", "#d97a1e") if _dark() else ("#2a78d6", "#c2620a")


def _ago(ts: float) -> str:
    d = time.time() - ts
    if d < 90:
        return "just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    return dt.datetime.fromtimestamp(ts).strftime("%a %d %b, %H:%M")


class TimeChart(QWidget):
    """Lines over time on one 0–100% axis. Hover for the reading at that moment and which app was
    busiest then. A gap in the line is time the computer was asleep or off."""

    def __init__(self, height: int = 210):
        super().__init__()
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.series: list[tuple[str, str, str]] = []      # (label, colour, key in a point)
        self.pts: list[dict] = []
        self.t0 = self.t1 = 0.0
        self.tip_fn = None
        self._hover = -1

    def set_data(self, series, pts: list[dict], t0: float, t1: float, tip_fn=None):
        self.series, self.pts, self.t0, self.t1, self.tip_fn = series, pts, t0, t1, tip_fn
        self._hover = -1
        self.update()

    # ---- geometry
    def _plot(self) -> QRectF:
        return QRectF(38, 26, self.width() - 38 - 10, self.height() - 26 - 24)

    def _x(self, ts: float) -> float:
        r = self._plot()
        return r.left() + r.width() * (ts - self.t0) / max(1.0, self.t1 - self.t0)

    def _y(self, v: float) -> float:
        r = self._plot()
        return r.bottom() - r.height() * max(0.0, min(100.0, v)) / 100.0

    def mouseMoveEvent(self, e):
        if not self.pts:
            return
        x = e.position().x()
        i = min(range(len(self.pts)), key=lambda k: abs(self._x(self.pts[k]["ts"]) - x))
        if abs(self._x(self.pts[i]["ts"]) - x) > 30:
            i = -1
        if i != self._hover:
            self._hover = i
            self.update()
        if i >= 0 and self.tip_fn:
            QToolTip.showText(e.globalPosition().toPoint(), self.tip_fn(self.pts[i]), self)
        else:
            QToolTip.hideText()

    def leaveEvent(self, _):
        self._hover = -1
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self._plot()
        p.setFont(_f(self, 11))
        dim, line = qc(C["dim"]), qc(C["line"])
        # legend: a swatch and plain text (only when there is more than one line)
        if len(self.series) > 1:
            x = r.left()
            for label, col, _k in self.series:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(col))
                p.drawRoundedRect(QRectF(x, 5, 10, 10), 3, 3)
                p.setPen(dim)
                w = p.fontMetrics().horizontalAdvance(label)
                p.drawText(QRectF(x + 15, 0, w + 4, 20), Qt.AlignmentFlag.AlignVCenter, label)
                x += w + 36
        # recessive grid
        for v in (0, 50, 100):
            y = self._y(v)
            p.setPen(QPen(line, 1))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(dim)
            p.drawText(QRectF(0, y - 9, r.left() - 8, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{v}%")
        span = self.t1 - self.t0
        fmt = "%H:%M" if span <= 86400 else "%a"
        p.setPen(dim)
        for k in range(5):
            ts = self.t0 + span * k / 4
            lab = dt.datetime.fromtimestamp(ts).strftime(fmt)
            w = p.fontMetrics().horizontalAdvance(lab)
            x = min(max(self._x(ts) - w / 2, r.left()), r.right() - w)
            p.drawText(QRectF(x, r.bottom() + 5, w + 2, 16), Qt.AlignmentFlag.AlignLeft, lab)
        if not self.pts:
            p.setPen(dim)
            p.setFont(_f(self, 13))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, "Collecting readings… one a minute while Delilah is running.")
            p.end()
            return
        gap = max(200.0, span / 120)             # a longer silence than this breaks the line
        for _label, col, key in self.series:
            path, prev = QPainterPath(), None
            for pt in self.pts:
                v = pt.get(key)
                if v is None:
                    prev = None
                    continue
                q = QPointF(self._x(pt["ts"]), self._y(v))
                if prev is None or pt["ts"] - prev > gap:
                    path.moveTo(q)
                else:
                    path.lineTo(q)
                prev = pt["ts"]
            p.setPen(QPen(QColor(col), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        if 0 <= self._hover < len(self.pts):
            pt = self.pts[self._hover]
            x = self._x(pt["ts"])
            p.setPen(QPen(qc(C["mute"]), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            for _label, col, key in self.series:
                if pt.get(key) is not None:
                    p.setPen(QPen(qc(C["panel"]), 2))
                    p.setBrush(QColor(col))
                    p.drawEllipse(QPointF(x, self._y(pt[key])), 5, 5)
        p.end()


def _thin(rows: list[dict], n: int = 480, key: str = "cpu") -> list[dict]:
    """At most n points: each bucket keeps its highest reading, so spikes survive."""
    if len(rows) <= n:
        return rows
    step = len(rows) / n
    out = []
    for i in range(n):
        chunk = rows[int(i * step):int((i + 1) * step)] or rows[int(i * step):int(i * step) + 1]
        out.append(max(chunk, key=lambda r: r.get(key) or 0))
    return out


def _status_color(score: float) -> str:
    return _color("good" if score >= 75 else "warn" if score >= 45 else "bad")


class ScoreCard(QWidget):
    """The health score: a ring for the overall figure and a bar for each area with the reason
    beside it. Click an area to open its tab."""

    ROW = 40

    def __init__(self, go):
        super().__init__()
        self.go, self.sc, self._hover = go, None, -1
        self.setMinimumHeight(5 * self.ROW + 16)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)

    def set(self, sc: dict):
        self.sc = sc
        self.setMinimumHeight(max(190, len(sc["areas"]) * self.ROW + 16))
        self.update()

    def _rh(self) -> float:
        """Rows share the card's height, within reason."""
        return max(float(self.ROW), min(62.0, (self.height() - 16) / max(1, len(self.sc["areas"]))))

    def _ring_w(self) -> float:
        return 190.0 if self.width() >= 520 else 150.0

    def _row_rect(self, i: int) -> QRectF:
        x = self._ring_w() + 14
        rh = self._rh()
        top = (self.height() - len(self.sc["areas"]) * rh) / 2
        return QRectF(x, top + i * rh + (rh - self.ROW) / 2, self.width() - x, self.ROW)

    def _row_at(self, pos) -> int:
        if not self.sc:
            return -1
        for i in range(len(self.sc["areas"])):
            if self._row_rect(i).contains(pos):
                return i
        return -1

    def mouseMoveEvent(self, e):
        i = self._row_at(e.position())
        if i != self._hover:
            self._hover = i
            self.setCursor(Qt.CursorShape.PointingHandCursor if i >= 0 else Qt.CursorShape.ArrowCursor)
            self.update()
        if i >= 0:
            a = self.sc["areas"][i]
            QToolTip.showText(e.globalPosition().toPoint(), f"{a['name']}: {a['score']:.0f} out of 100\n{a['why'][:1].upper() + a['why'][1:]}", self)
        else:
            QToolTip.hideText()

    def leaveEvent(self, _):
        self._hover = -1
        self.update()

    def mouseReleaseEvent(self, e):
        i = self._row_at(e.position())
        if i >= 0:
            self.go(self.sc["areas"][i]["tab"])

    def paintEvent(self, _):
        if not self.sc:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        sc = self.sc
        ink, dim, track = qc(C["text"]), qc(C["dim"]), qc(C["line"])
        # ring
        rw = self._ring_w()
        d = min(rw - 30, self.height() - 34, 170.0)
        ring = QRectF((rw - d) / 2, (self.height() - d) / 2 - 6, d, d)
        pen = QPen(track, 11, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(ring, int(225 * 16), int(-270 * 16))
        pen.setColor(qc(_status_color(sc["overall"])))
        p.setPen(pen)
        p.drawArc(ring, int(225 * 16), int(-270 * 16 * sc["overall"] / 100))
        p.setPen(ink)
        p.setFont(_f(self, 40, QFont.Weight.DemiBold))
        p.drawText(ring.adjusted(0, -6, 0, -6), Qt.AlignmentFlag.AlignCenter, str(sc["overall"]))
        p.setPen(dim)
        p.setFont(_f(self, 12))
        p.drawText(QRectF(ring.left(), ring.center().y() + 20, d, 18), Qt.AlignmentFlag.AlignCenter, "out of 100")
        p.setPen(ink)
        p.setFont(_f(self, 14, QFont.Weight.DemiBold))
        p.drawText(QRectF(0, ring.bottom() - 8, rw, 22), Qt.AlignmentFlag.AlignCenter, sc["word"])
        # areas
        name_w, num_w = 84.0, 34.0
        for i, a in enumerate(sc["areas"]):
            r = self._row_rect(i)
            if i == self._hover:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(qc(C["hover"]))
                p.drawRoundedRect(r.adjusted(-8, 2, 0, -2), 9, 9)
            p.setPen(ink)
            p.setFont(_f(self, 13, QFont.Weight.Medium))
            p.drawText(QRectF(r.left(), r.top() + 3, name_w, 18), Qt.AlignmentFlag.AlignVCenter, a["name"])
            bar = QRectF(r.left() + name_w, r.top() + 8, r.width() - name_w - num_w - 12, 8)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(track)
            p.drawRoundedRect(bar, 4, 4)
            p.setBrush(qc(_status_color(a["score"])))
            p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(8.0, bar.width() * a["score"] / 100), bar.height()), 4, 4)
            p.setPen(ink)
            p.setFont(_f(self, 13, QFont.Weight.DemiBold))
            p.drawText(QRectF(r.right() - num_w - 8, r.top() + 3, num_w, 18),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{a['score']:.0f}")
            p.setPen(dim)
            p.setFont(_f(self, 11))
            why = p.fontMetrics().elidedText(a["why"][:1].upper() + a["why"][1:], Qt.TextElideMode.ElideRight, int(bar.width()))
            p.drawText(QRectF(bar.left(), r.top() + 19, bar.width(), 16), Qt.AlignmentFlag.AlignVCenter, why)
        p.end()


class HBars(QWidget):
    """Ranked horizontal bars: name, bar, figure. One hue: the bar length is the message."""

    ROW = 34

    def __init__(self, color_key: str = "info"):
        super().__init__()
        self.color_key, self.rows, self._hover = color_key, [], -1
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_rows(self, rows: list[dict]):
        """rows: name, frac (0–1), value (text at the right), tip."""
        self.rows = rows
        self.setFixedHeight(max(1, len(rows)) * self.ROW)
        self.setVisible(bool(rows))
        self.update()

    def mouseMoveEvent(self, e):
        i = int(e.position().y() // self.ROW)
        i = i if 0 <= i < len(self.rows) else -1
        if i != self._hover:
            self._hover = i
            self.update()
        if i >= 0 and self.rows[i].get("tip"):
            QToolTip.showText(e.globalPosition().toPoint(), self.rows[i]["tip"], self)

    def leaveEvent(self, _):
        self._hover = -1
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = float(self.width())
        name_w = min(170.0, w * 0.32)
        val_w = 150.0 if w >= 420 else 90.0
        col = series_colors()[0] if self.color_key == "cpu" else series_colors()[1] if self.color_key == "mem" else _color(self.color_key)
        for i, r in enumerate(self.rows):
            y = i * self.ROW
            if i == self._hover:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(qc(C["hover"]))
                p.drawRoundedRect(QRectF(-4, y + 2, w + 4, self.ROW - 4), 8, 8)
            p.setPen(qc(C["text"]))
            p.setFont(_f(self, 13))
            nm = p.fontMetrics().elidedText(r["name"], Qt.TextElideMode.ElideRight, int(name_w - 10))
            p.drawText(QRectF(4, y, name_w, self.ROW), Qt.AlignmentFlag.AlignVCenter, nm)
            bar = QRectF(name_w, y + self.ROW / 2 - 5, w - name_w - val_w - 8, 10)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(C["line"]))
            p.drawRoundedRect(bar, 4, 4)
            p.setBrush(QColor(col))
            p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(6.0, bar.width() * max(0.0, min(1.0, r["frac"]))), 10), 4, 4)
            p.setPen(qc(C["dim"]))
            p.setFont(_f(self, 12))
            p.drawText(QRectF(w - val_w, y, val_w - 4, self.ROW), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, r["value"])
        p.end()


class SlotBars(QWidget):
    """A bar for each slot along one axis (hours of the day, or days of the week). Hover for the figure."""

    def __init__(self, height: int = 132, color_key: str = "cpu"):
        super().__init__()
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.color_key = color_key
        self.slots: list[dict] = []      # label ("" to skip the axis label), value (None = no data), tip
        self.top, self.unit, self._hover = 100.0, "%", -1

    def set_slots(self, slots: list[dict], top: float = 100.0, unit: str = "%"):
        self.slots, self.top, self.unit, self._hover = slots, max(1.0, top), unit, -1
        self.update()

    def _plot(self) -> QRectF:
        return QRectF(38, 8, self.width() - 38 - 6, self.height() - 8 - 22)

    def _slot_at(self, x: float) -> int:
        r = self._plot()
        if not self.slots or not r.left() <= x <= r.right():
            return -1
        return min(len(self.slots) - 1, int((x - r.left()) / (r.width() / len(self.slots))))

    def mouseMoveEvent(self, e):
        i = self._slot_at(e.position().x())
        if i != self._hover:
            self._hover = i
            self.update()
        if i >= 0 and self.slots[i].get("tip"):
            QToolTip.showText(e.globalPosition().toPoint(), self.slots[i]["tip"], self)
        else:
            QToolTip.hideText()

    def leaveEvent(self, _):
        self._hover = -1
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self._plot()
        dim, line = qc(C["dim"]), qc(C["line"])
        p.setFont(_f(self, 11))
        for frac in (0.0, 0.5, 1.0):
            y = r.bottom() - r.height() * frac
            p.setPen(QPen(line, 1))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(dim)
            v = self.top * frac
            p.drawText(QRectF(0, y - 9, r.left() - 8, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       f"{v:.0f}{self.unit}")
        n = max(1, len(self.slots))
        sw = r.width() / n
        col = QColor(series_colors()[0] if self.color_key == "cpu" else _color(self.color_key))
        for i, s in enumerate(self.slots):
            x = r.left() + i * sw
            if s.get("label"):
                p.setPen(dim)
                p.drawText(QRectF(x - 20, r.bottom() + 4, sw + 40, 16), Qt.AlignmentFlag.AlignHCenter, s["label"])
            v = s.get("value")
            if v is None or v <= 0:
                continue
            h = max(3.0, r.height() * min(1.0, v / self.top))
            bw = min(26.0, sw - 2)                                   # a gap between neighbours
            c = QColor(col)
            if self._hover >= 0 and i != self._hover:
                c.setAlpha(120)
            path = QPainterPath()
            path.addRoundedRect(QRectF(x + (sw - bw) / 2, r.bottom() - h, bw, h + 4), 4, 4)
            p.save()
            p.setClipRect(QRectF(r.left(), r.top() - 2, r.width(), r.height() + 2))   # square at the baseline
            p.fillPath(path, c)
            p.restore()
        p.end()


LEVEL_WORD = {"bad": "Urgent", "warn": "Worth doing", "info": "Good to know"}
TAB_NAME = {"usage": "Processor & memory", "battery": "Battery", "storage": "Storage"}


class Advice(QFrame):
    """One suggestion as a tinted card: how serious, what is going on, what to do, where to look."""

    def __init__(self, a: dict, go):
        super().__init__()
        col_key, ico = LEVEL.get(a["level"], LEVEL["info"])
        col = _color(col_key)
        self.setObjectName("advice")
        self.setStyleSheet(f"QFrame#advice {{ background: {ui.rgba(col, 0.07)}; border: 1px solid {ui.rgba(col, 0.22)}; "
                           f"border-radius: 14px; }}")
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 12, 14, 12)
        h.setSpacing(12)
        dot = QLabel()
        dot.setFixedSize(32, 32)
        dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dot.setPixmap(ui.icon(ico, col, 17).pixmap(17, 17))
        dot.setStyleSheet(f"background: {ui.rgba(col, 0.16)}; border-radius: 16px;")
        h.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
        v = QVBoxLayout()
        v.setSpacing(3)
        top = QHBoxLayout()
        top.setSpacing(8)
        t = text(a["title"])
        t.setStyleSheet("font-weight: 600; background: transparent;")
        t.setWordWrap(True)
        top.addWidget(t, 1)
        pill = QLabel(LEVEL_WORD.get(a["level"], ""))
        pill.setStyleSheet(f"background: {ui.rgba(col, 0.16)}; color: {C['text']}; border-radius: 9px; "
                           f"padding: 2px 9px; font-size: 11px; font-weight: 600;")
        top.addWidget(pill, 0, Qt.AlignmentFlag.AlignTop)
        v.addLayout(top)
        d = text(a["detail"], "faint")
        d.setStyleSheet("background: transparent;")
        d.setWordWrap(True)
        v.addWidget(d)
        tab = AREA_TAB.get(a["area"], "")
        if tab in TAB_NAME:
            b = ui.button(f"Open {TAB_NAME[tab]}".replace("&", "&&"), "link", lambda: go(tab))
            v.addWidget(b, 0, Qt.AlignmentFlag.AlignLeft)
        h.addLayout(v, 1)


class SystemPage(Page):
    title = "System Performance"
    subtitle = ("How this computer is doing: processor, memory, battery and storage, what spiked or crashed, "
                "and what to do about it. Delilah only reads; she never closes apps or deletes files.")

    def __init__(self):
        super().__init__()
        import power
        self.power = power
        self.k_cpu = kit.StatTile("Processor", "cpu", "info")
        self.k_mem = kit.StatTile("Memory", "memory", "warn")
        self.k_batt = kit.StatTile("Battery", "battery", "good")
        self.k_disk = kit.StatTile("Storage", "disk", "accent")
        for t, tab in ((self.k_cpu, "usage"), (self.k_mem, "usage"), (self.k_batt, "battery"), (self.k_disk, "storage")):
            t.setCursor(Qt.CursorShape.PointingHandCursor)
            t.mouseReleaseEvent = lambda e, k=tab: self._go(k)
        self.body.addWidget(kit.tile_row(self.k_cpu, self.k_mem, self.k_batt, self.k_disk, min_col=170))

        self.tabs = Segmented([("health", "Health"), ("usage", "Processor & memory"), ("battery", "Battery"),
                               ("storage", "Storage")])
        self.tabs.changed.connect(self._show_tab)
        self.body.addWidget(self.tabs, 0, Qt.AlignmentFlag.AlignLeft)

        # ---- Health: what Delilah suggests, then what went wrong lately
        self.p_health = QWidget()
        hv = QVBoxLayout(self.p_health)
        hv.setContentsMargins(0, 0, 0, 0)
        hv.setSpacing(14)
        top = ui.AdaptiveBox(breakpoint=980, spacing=14)
        box, v, self.score_note = kit.panel("Health score", grow=True)
        self.score = ScoreCard(self._go)
        v.addWidget(self.score, 1)
        top.box.addWidget(box, 5)
        box, self.adv_v, self.adv_note = kit.panel("What Delilah suggests", grow=True)
        self.adv_list = QVBoxLayout()
        self.adv_list.setSpacing(8)
        self.adv_v.addLayout(self.adv_list)
        self.adv_v.addStretch()
        top.box.addWidget(box, 6)
        hv.addWidget(top)

        # analytics for a period
        self.an_range = Segmented([("24h", "24 hours"), ("7d", "7 days")])
        self.an_range.changed.connect(lambda _k: self._load_analytics())
        box, v, self.an_note = kit.panel("Analytics", self.an_range)
        self.a_cpu = kit.StatTile("Average processor", "cpu", "info")
        self.a_cpu_pk = kit.StatTile("Processor peak", "bolt", "info")
        self.a_mem = kit.StatTile("Average memory", "memory", "warn")
        self.a_mem_pk = kit.StatTile("Memory peak", "bolt", "warn")
        self.a_batt = kit.StatTile("On battery", "battery", "good")
        self.a_events = kit.StatTile("Spikes and crashes", "alert", "bad")
        v.addWidget(kit.tile_row(self.a_cpu, self.a_cpu_pk, self.a_mem, self.a_mem_pk, self.a_batt, self.a_events, min_col=170))
        self.an_empty = text("No readings yet. Delilah takes one a minute while she is running; figures appear here as they build up.", "faint")
        self.an_empty.setWordWrap(True)
        v.addWidget(self.an_empty)
        self.an_body = QWidget()
        av = QVBoxLayout(self.an_body)
        av.setContentsMargins(0, 6, 0, 0)
        av.setSpacing(16)
        cols = ui.AdaptiveBox(breakpoint=820, spacing=28)
        for attr, title, sub, key in (("top_cpu", "Busiest on the processor", "share of the time each app was the top user", "cpu"),
                                      ("top_mem", "Heaviest on memory", "average held while it was the biggest", "mem")):
            col = QVBoxLayout()
            col.setSpacing(4)
            head = QHBoxLayout()
            head.setSpacing(8)
            head.addWidget(text(title, "heading"))
            head.addWidget(ui.Elided(sub, "faint"), 1)
            col.addLayout(head)
            bars = HBars(key)
            setattr(self, attr, bars)
            col.addWidget(bars)
            col.addStretch()
            holder = QWidget()
            holder.setLayout(col)
            cols.box.addWidget(holder, 1)
        av.addWidget(cols)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(text("Processor by hour of the day", "heading"))
        self.hour_note = ui.Elided("", "faint")
        head.addWidget(self.hour_note, 1)
        av.addLayout(head)
        self.hours = SlotBars()
        av.addWidget(self.hours)
        v.addWidget(self.an_body)
        hv.addWidget(box)

        box, v, self.inc_note = kit.panel("Spikes and crashes")
        self.days = SlotBars(height=96, color_key="bad")
        v.addWidget(self.days)
        self.inc_list = kit.ItemList(col_w=150, clickable=False)
        v.addWidget(self.inc_list)
        self.inc_empty = text("Nothing has spiked or crashed in the last 7 days.", "faint")
        v.addWidget(self.inc_empty)
        hv.addWidget(box)
        self.body.addWidget(self.p_health)

        # ---- Processor & memory
        self.p_usage = QWidget()
        uv = QVBoxLayout(self.p_usage)
        uv.setContentsMargins(0, 0, 0, 0)
        uv.setSpacing(14)
        self.range = Segmented([(k, lbl) for k, lbl, _s in RANGES])
        self.range.changed.connect(lambda _k: self._load_history())
        box, v, self.chart_note = kit.panel("Over time", self.range)
        self.chart = TimeChart()
        v.addWidget(self.chart)
        uv.addWidget(box)
        row = ui.AdaptiveBox(breakpoint=860, spacing=14)
        box, v, self.cpu_note = kit.panel("Using the processor now")
        self.cpu_list = kit.ItemList(col_w=90, clickable=False)
        v.addWidget(self.cpu_list)
        row.box.addWidget(box, 1)
        box, v, self.mem_note = kit.panel("Using memory now")
        self.mem_list = kit.ItemList(col_w=90, clickable=False)
        v.addWidget(self.mem_list)
        row.box.addWidget(box, 1)
        uv.addWidget(row)
        self.body.addWidget(self.p_usage)

        # ---- Battery
        self.p_batt = QWidget()
        bv = QVBoxLayout(self.p_batt)
        bv.setContentsMargins(0, 0, 0, 0)
        bv.setSpacing(14)
        self.battery = BatteryPanel()
        bv.addWidget(self.battery)
        box, v, self.bh_note = kit.panel("Charge over the last 24 hours")
        self.batt_chart = TimeChart(height=170)
        v.addWidget(self.batt_chart)
        self.batt_hist = box
        bv.addWidget(box)
        self.no_batt = text("This computer has no battery.", "faint")
        bv.addWidget(self.no_batt)
        self.body.addWidget(self.p_batt)

        # ---- Storage
        self.storage = StorageSection()
        self.body.addWidget(self.storage)
        self.body.addStretch()

        self._snap, self._snap_t, self._busy = None, 0.0, False
        self._hist_t, self._slow_t = 0.0, 0.0
        self._crashes: list = []
        self._adv_sig = None
        self._an_t = 0.0
        self._show_tab("health")

    # ------------------------------------------------------------------ tabs
    def _go(self, key: str):
        self.tabs.select(key)
        self._show_tab(key)

    def open_tab(self, key: str):
        """For links from other pages: 'health' | 'usage' | 'battery' | 'storage'."""
        if key in self.tabs.buttons:
            self._go(key)

    def _show_tab(self, key: str):
        for k, w in (("health", self.p_health), ("usage", self.p_usage), ("battery", self.p_batt),
                     ("storage", self.storage)):
            w.setVisible(k == key)
        self._hist_t = 0.0
        self.refresh()

    # ------------------------------------------------------------------ data
    def refresh(self, force: bool = False):
        now = time.time()
        if not self._busy and now - self._snap_t > 4:            # live reading, off the UI thread
            self._busy, self._snap_t = True, now
            import sysmon
            run_bg(lambda: sysmon.snapshot(0.4), self._on_snap)
        tab = self.tabs.current
        if tab == "storage" or force or now - self._slow_t > 60:
            self.storage.refresh()
        if now - self._slow_t > 60 or force:                     # crashes and battery change slowly
            self._slow_t = now
            import sysperf
            run_bg(lambda: sysperf.crashes(7), self._on_crashes)
            self.battery.refresh()
            run_bg(self.power.status, self._on_batt)
        elif tab == "battery":
            self.battery.refresh()
        if now - self._hist_t > 30:
            self._hist_t = now
            self._load_history()
        if tab == "health" and now - self._an_t > 60:
            self._load_analytics()

    def _on_snap(self, snap):
        self._busy = False
        if not isinstance(snap, dict):
            return
        self._snap = snap
        import sysperf
        cpu, mem = float(snap["cpu_pct"]), float(snap["mem_pct"])
        tc = (snap.get("top_cpu") or [{}])[0]
        self.k_cpu.set(f"{cpu:.0f}%", f"{sysperf.nice(tc.get('name', ''))} busiest" if tc.get("name") else "",
                       value_color="bad" if cpu >= 90 else "")
        st, su = sysperf.swap()
        self.k_mem.set(f"{snap['mem_used_gb']:g} of {snap['mem_total_gb']:.0f} GB",
                       f"{mem:.0f}% used" + (f" · {su:.1f} GB in swap" if su >= 0.5 else ""),
                       value_color="bad" if mem >= 85 else "", sub_color="warn" if st and su / st >= 0.25 and su >= 2 else "")
        total_mb = snap["mem_total_gb"] * 1024
        self.cpu_list.set_rows([
            {"title": sysperf.nice(a["name"]), "sub": f"{a['pids']} process{'es' if a['pids'] != 1 else ''}",
             "icon": "cpu", "color": "info", "right": f"{a['cpu_pct']:.0f}%"}
            for a in snap["top_cpu"] if a["cpu_pct"] >= 0.5] or
            [{"title": "Nothing is working hard", "sub": "The processor is idle", "icon": "cpu", "color": "good"}])
        self.mem_list.set_rows([
            {"title": sysperf.nice(a["name"]),
             "sub": f"{100 * a['mem_mb'] / max(1, total_mb):.0f}% of memory · {a['pids']} process{'es' if a['pids'] != 1 else ''}",
             "icon": "memory", "color": "warn", "right": sysperf._gb(a["mem_mb"])}
            for a in snap["top_mem"]])
        self.cpu_note.setText(f"{cpu:.0f}% in use · load {snap['load_1m']:.1f} on {snap['ncpu']} cores")
        self.mem_note.setText(f"{mem:.0f}% in use" + (f" · swap {su:.1f} of {st:.0f} GB" if st else ""))
        import disk_usage
        u = disk_usage.usage("/")
        self.k_disk.color = "bad" if u["pct"] >= 90 else "warn" if u["pct"] >= 80 else "accent"
        self.k_disk.set(f"{u['pct']}% full", f"{disk_usage.fmt(u['free'])} free", value_color="bad" if u["pct"] >= 90 else "")
        self._advise()

    def _on_batt(self, b):
        self._batt = b if isinstance(b, dict) else {}
        has = bool(self._batt)
        self.no_batt.setVisible(not has)
        self.batt_hist.setVisible(has)
        if not has:
            self.k_batt.set("None", "Runs on mains power")
            return
        pw = self.power
        st = b["state"]
        sub = (f"{pw.span(b['minutes'])} left" if st == "discharging" and b["minutes"] is not None
               else "Charging" if st == "charging" else "Plugged in")
        if b.get("health") is not None:
            sub += f" · health {b['health']}%"
        self.k_batt.color = "good" if b["percent"] > 25 else "warn" if b["percent"] > 10 else "bad"
        self.k_batt.set(f"{b['percent']}%", sub, sub_color="bad" if (b.get("health") or 100) < 40 else "")
        self._advise()

    def _on_crashes(self, rows):
        self._crashes = rows if isinstance(rows, list) else []
        self._show_incidents()
        self._advise()

    def _advise(self):
        if not self._snap:
            return
        import sysperf
        import disk_usage
        incs = sysperf.incidents(7)
        tips = sysperf.advice(snap=self._snap, batt=getattr(self, "_batt", None), incs=incs, crash=self._crashes)
        sc = sysperf.scores(self._snap, getattr(self, "_batt", None), disk_usage.usage("/"), incs, self._crashes,
                            avg_cpu=getattr(self, "_avg_cpu", None))
        self.score.set(sc)
        w = sc["worst"]
        self.score_note.setText(f"{w['name']} is pulling it down" if w["score"] < 75 else "All areas are in good shape")
        sig = [(t["level"], t["title"], t["detail"]) for t in tips]
        if sig == self._adv_sig:
            return
        self._adv_sig = sig
        ui.clear_layout(self.adv_list)
        serious = [t for t in tips if t["level"] in ("bad", "warn")]
        self.adv_note.setText(f"{len(serious)} to look at" if serious else "Everything looks healthy")
        if not tips:
            self.adv_list.addWidget(Advice({"level": "info", "area": "", "title": "Nothing needs your attention",
                                            "detail": "Processor, memory, battery and storage are all in good shape."}, self._go))
        for t in tips:
            self.adv_list.addWidget(Advice(t, self._go))

    def _show_incidents(self):
        import sysperf
        rows = []
        for i in sysperf.incidents(7):
            kind = {"cpu": ("Processor spike", "cpu", "info"), "mem": ("Memory spike", "memory", "warn"),
                    "pressure": ("Memory nearly full", "memory", "bad")}.get(i["kind"], ("Spike", "alert", "warn"))
            rows.append((i["ts"], {"title": f"{i['app'] or 'System'} · {kind[0]}", "sub": i["detail"],
                                   "icon": kind[1], "color": kind[2], "right": _ago(i["ts"])}))
        for c in self._crashes:
            kind = {"memory": ("Closed: out of memory", "bad"), "crash": ("Crashed", "bad")}.get(c["kind"], ("Stopped unexpectedly", "warn"))
            rows.append((c["ts"], {"title": f"{c['app']} · {kind[0]}", "sub": c["detail"], "icon": "alert",
                                   "color": kind[1], "right": _ago(c["ts"])}))
        rows.sort(key=lambda r: -r[0])
        days = sysperf.per_day(sysperf.incidents(7), self._crashes)
        peak = max([d["spikes"] + d["crashes"] for d in days] + [1])
        self.days.set_slots([{"label": "Today" if i == len(days) - 1 else d["day"].strftime("%a"),
                              "value": d["spikes"] + d["crashes"],
                              "tip": f"{d['day'].strftime('%A %d %b')}\n{d['spikes']} spike{'s' if d['spikes'] != 1 else ''}, "
                                     f"{d['crashes']} crash{'es' if d['crashes'] != 1 else ''} or unexpected stop{'s' if d['crashes'] != 1 else ''}"}
                             for i, d in enumerate(days)], top=max(2, peak), unit="")
        self.days.setVisible(bool(rows))
        self.a_events.set(str(len(rows)), "in the last 7 days" if rows else "Nothing in the last 7 days",
                          value_color="bad" if any(c["kind"] == "memory" for c in self._crashes) else "")
        self.a_events.color = "bad" if rows else "good"
        self.inc_list.set_rows([r for _t, r in rows[:25]])
        self.inc_empty.setVisible(not rows)
        self.inc_note.setText(f"{len(rows)} in the last 7 days" if rows else "")

    def _load_analytics(self):
        import sysperf
        self._an_t = time.time()
        secs = 86400 if self.an_range.current == "24h" else 7 * 86400
        an = sysperf.analytics(time.time() - secs)
        self.an_body.setVisible(bool(an))
        self.an_empty.setVisible(not an)
        if not an:
            for t in (self.a_cpu, self.a_cpu_pk, self.a_mem, self.a_mem_pk, self.a_batt):
                t.set("—", "No readings yet")
            self.an_note.setText("")
            return
        hm = lambda m: f"{int(m)} min" if m < 60 else f"{int(m // 60)}h {int(m % 60):02d}m"
        at = lambda ts: dt.datetime.fromtimestamp(ts).strftime("%H:%M" if secs <= 86400 else "%a %H:%M")
        self._avg_cpu = an["cpu_avg"]
        self.an_note.setText(f"from {hm(an['n'])} of readings")
        self.a_cpu.set(f"{an['cpu_avg']:.0f}%", f"{hm(an['cpu_busy_min'])} above 80%" if an["cpu_busy_min"] else "Never above 80%")
        self.a_cpu_pk.set(f"{an['cpu_peak']:.0f}%", f"{at(an['cpu_peak_ts'])}" + (f" · {an['cpu_peak_app']}" if an["cpu_peak_app"] else ""),
                          value_color="bad" if an["cpu_peak"] >= 95 else "")
        self.a_mem.set(f"{an['mem_avg']:.0f}%", f"{hm(an['mem_tight_min'])} above 85%" if an["mem_tight_min"] else "Never above 85%",
                       sub_color="bad" if an["mem_tight_min"] else "")
        self.a_mem_pk.set(f"{an['mem_peak']:.0f}%", f"{at(an['mem_peak_ts'])}" + (f" · {an['mem_peak_app']}" if an["mem_peak_app"] else ""),
                          value_color="bad" if an["mem_peak"] >= 90 else "")
        if an["batt_min"]:
            bits = [f"{an['watts_avg']:.1f} W"] if an["watts_avg"] else []
            if an["drain_per_hour"]:
                bits.append(f"{an['drain_per_hour']:.0f}% an hour")
            self.a_batt.set(hm(an["batt_min"]), " · ".join(bits) or "unplugged",
                            tip="How long the laptop ran unplugged in this period, its average draw, and how fast the charge fell.")
        else:
            self.a_batt.set("0 min", "Plugged in throughout")
        top = max([a["share"] for a in an["top_cpu"]] + [0.01])
        self.top_cpu.set_rows([{"name": a["app"], "frac": a["share"] / top,
                                "value": f"{100 * a['share']:.0f}% of the time",
                                "tip": f"{a['app']}\nTop processor user for {hm(a['minutes'])}\nAverage {a['avg']:.0f}%, peak {a['peak']:.0f}%"}
                               for a in an["top_cpu"]])
        top = max([a["avg"] for a in an["top_mem"]] + [1])
        self.top_mem.set_rows([{"name": a["app"], "frac": a["avg"] / top, "value": sysperf._gb(a["avg"]),
                                "tip": f"{a['app']}\nBiggest memory user for {hm(a['minutes'])}\nAverage {sysperf._gb(a['avg'])}, peak {sysperf._gb(a['peak'])}"}
                               for a in an["top_mem"]])
        by = {h["hour"]: h for h in an["by_hour"]}
        self.hours.set_slots([{"label": f"{h:02d}:00" if h % 3 == 0 else "", "value": by[h]["cpu"] if h in by else None,
                               "tip": (f"{h:02d}:00–{(h + 1) % 24:02d}:00\nProcessor {by[h]['cpu']:.0f}% on average\n"
                                       f"Memory {by[h]['mem']:.0f}% on average") if h in by else f"{h:02d}:00\nNo readings"}
                              for h in range(24)], top=max(40.0, 20 * -(-max(h["cpu"] for h in an["by_hour"]) // 20)))
        busiest = max(an["by_hour"], key=lambda h: h["cpu"])
        self.hour_note.setText(f"busiest around {busiest['hour']:02d}:00, {busiest['cpu']:.0f}% on average")

    def _load_history(self):
        import sysperf
        now = time.time()
        tab = self.tabs.current
        if tab == "usage":
            secs = next(s for k, _l, s in RANGES if k == self.range.current)
            rows = _thin(sysperf.samples(now - secs))
            if self._snap:                                        # the reading from a moment ago, at the right edge
                tc = (self._snap.get("top_cpu") or [{}])[0]
                tm = (self._snap.get("top_mem") or [{}])[0]
                rows = rows + [{"ts": self._snap_t, "cpu": self._snap["cpu_pct"], "mem": self._snap["mem_pct"],
                                "top_cpu": tc.get("name", ""), "top_cpu_pct": tc.get("cpu_pct", 0),
                                "top_mem": tm.get("name", ""), "top_mem_mb": tm.get("mem_mb", 0)}]
            c_cpu, c_mem = series_colors()
            self.chart.set_data([("Processor", c_cpu, "cpu"), ("Memory", c_mem, "mem")], rows, now - secs, now, self._tip)
            peak = max(rows, key=lambda r: r.get("cpu") or 0) if rows else None
            self.chart_note.setText(
                f"Busiest moment: {peak['cpu']:.0f}% at {dt.datetime.fromtimestamp(peak['ts']).strftime('%H:%M')}"
                + (f", {sysperf.nice(peak['top_cpu'])}" if peak.get("top_cpu") else "") if peak and len(rows) > 3 else "")
        elif tab == "battery":
            rows = [r for r in _thin(sysperf.samples(now - 86400), key="batt") if r.get("batt") is not None]
            self.batt_chart.set_data([("Charge", _color("good"), "batt")], rows, now - 86400, now, self._batt_tip)
            on = [r for r in rows if not r.get("plugged")]
            self.bh_note.setText(f"On battery for about {self.power.span(len(on) * (86400 / 480 if len(rows) >= 480 else 60) / 60)}"
                                 if on else "")

    def _tip(self, r: dict) -> str:
        import sysperf
        when = dt.datetime.fromtimestamp(r["ts"]).strftime("%a %H:%M")
        lines = [when, f"Processor {r['cpu']:.0f}%" + (f"  ·  {sysperf.nice(r['top_cpu'])} {r['top_cpu_pct']:.0f}%" if r.get("top_cpu") else ""),
                 f"Memory {r['mem']:.0f}%" + (f"  ·  {sysperf.nice(r['top_mem'])} {sysperf._gb(r['top_mem_mb'])}" if r.get("top_mem") else "")]
        if r.get("swap"):
            lines.append(f"Swap {r['swap']:.0f}% used")
        return "\n".join(lines)

    def _batt_tip(self, r: dict) -> str:
        when = dt.datetime.fromtimestamp(r["ts"]).strftime("%a %H:%M")
        return f"{when}\nCharge {r['batt']:.0f}%  ·  " + ("plugged in" if r.get("plugged") else
                                                         f"on battery{', ' + format(r['watts'], 'g') + ' W' if r.get('watts') else ''}")
