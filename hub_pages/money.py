"""Delilah Hub: the Finance page — balances, cash flow, where your money went, a budget planner, savings goals,
subscriptions, and every transaction Delilah read from your bank alert emails. Everything stays on this computer.

Colour code used everywhere on the page:
    green  money in          red     money out
    blue   moved between your own accounts (not spending)
    yellow pending: a payment that's coming up, or an account still waiting for a balance
"""
import datetime as dt
import subprocess
import time
from pathlib import Path

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QGuiApplication, QKeySequence, QLinearGradient, QPainter,
                         QPainterPath, QPen, QShortcut)
from PyQt6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QMenu, QSizePolicy, QToolTip, QVBoxLayout,
                             QWidget)

import store
import ui_kit as ui
from ui_kit import C, Chip, EmptyState, IconButton, Section, Segmented, text

from hub_pages.common import Page, run_bg

REFRESH_EVERY = 60.0    # seconds between automatic refreshes while the Money tab is open
SOON_DAYS = 7           # a subscription due within this many days counts as pending
PAGE_ROWS = 50          # transactions listed at a time ("Show more" adds another page)

_TONE_KEY = {"in": "good", "out": "bad", "own": "info", "pending": "warn"}
_EXTRA_ICONS = {"swap": "mdi6.swap-horizontal", "clock": "mdi6.calendar-clock-outline", "bank": "mdi6.bank-outline",
                "repeat": "mdi6.autorenew"}
_icon_cache: dict = {}


def tone(kind: str) -> str:
    """The colour for 'in' / 'out' / 'own' / 'pending' in the current theme; anything else is neutral."""
    return C[_TONE_KEY[kind]] if kind in _TONE_KEY else C["dim"]


def _ico(name: str, color: str, size: int = 16):
    """ui.icon plus a few glyphs only this page uses."""
    if name in _EXTRA_ICONS:
        key = (name, color)
        if key not in _icon_cache:
            try:
                import qtawesome as qta
                _icon_cache[key] = qta.icon(_EXTRA_ICONS[name], color=color)
            except Exception:
                _icon_cache[key] = ui.icon("refresh", color, size)
        return _icon_cache[key]
    return ui.icon(name, color, size)


def _qc(v: str) -> QColor:
    """A theme colour as a QColor; themes use both '#rrggbb' and 'rgba(r,g,b,a)'."""
    v = str(v).strip()
    if v.startswith("rgb"):
        n = [float(x) for x in v[v.index("(") + 1:v.rindex(")")].split(",")]
        c = QColor(int(n[0]), int(n[1]), int(n[2]))
        if len(n) > 3:
            c.setAlphaF(n[3] if n[3] <= 1 else n[3] / 255)
        return c
    return QColor(v)


def _ago(ts: float) -> str:
    if not ts:
        return ""
    s = time.time() - ts
    if s < 90:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)}m ago"
    if s < 86400:
        return f"{int(s // 3600)}h ago"
    return f"{int(s // 86400)}d ago"


def _due_text(days_left) -> str:
    if days_left is None:
        return "no date"
    if days_left <= 0:
        return "due today"
    if days_left == 1:
        return "due tomorrow"
    return f"in {days_left} days"


def _days_left(x: dict):
    """Whole calendar days until a subscription is due (None when it has no date)."""
    if not x.get("next_due"):
        return None
    return max(0, (dt.date.fromtimestamp(x["next_due"]) - dt.date.today()).days)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _parse_due(s: str) -> float | None:
    """A due date as typed: '15 Jan 2027', '15/01/2027', and also '15 Jan' (the next one), 'today', 'tomorrow'."""
    import finance
    s = " ".join((s or "").split())
    if not s:
        return None
    low = s.lower()
    day0 = dt.datetime.now().replace(hour=9, minute=0, second=0, microsecond=0)
    if low == "today":
        return day0.timestamp()
    if low == "tomorrow":
        return (day0 + dt.timedelta(days=1)).timestamp()
    ts = finance._parse_day(s)
    if ts:
        return ts
    year = dt.date.today().year
    for y in (year, year + 1):          # no year given: the next time that date comes round
        ts = finance._parse_day(f"{s} {y}")
        if ts and ts >= day0.timestamp() - 86400:
            return ts
    return None


# ====================================================================== dialogs
HIDE = {"on": False}      # amounts on the page are shown as dots while this is on


def _fmt(amount, currency: str = "NGN", short: bool = False) -> str:
    """finance.fmt for anything shown on the page: dots instead of the figure while amounts are hidden."""
    import finance
    if not HIDE["on"] or amount is None:
        return finance.fmt(amount, currency, short)
    return {"NGN": "₦", "USD": "$", "GBP": "£", "EUR": "€"}.get(currency, currency + " ") + "••••"


class Sheet(ui.Sheet):
    """The Hub dialog plus the two fields only money needs: an amount (with a currency switch) and a due date.
    kind ('in' / 'out' / 'own' / 'pending') colours the icon."""

    def __init__(self, parent, title: str, subtitle: str = "", icon: str = "wallet", kind: str = "", **kw):
        super().__init__(parent, title, subtitle, ico=icon, accent=tone(kind) if kind else None, **kw)

    def add_amount(self, key, label, value: float | None = None, currency: str = "NGN", currencies: list | None = None,
                   placeholder: str = "e.g. 25,000 or 50k", hint: str = "", optional: bool = True):
        """Amount field. With `currencies` a switch sits beside it and its choice is returned as key + '_currency'."""
        import finance
        e = self._edit(placeholder, "" if value is None else f"{value:,.2f}".rstrip("0").rstrip("."))
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(e, 1)
        seg = None
        if currencies:
            seg = Segmented(currencies, currency if currency in dict(currencies) else currencies[0][0])
            for b in seg.buttons.values():
                b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            row.addWidget(seg)
        hl = self._field(label, row, hint, optional=optional)
        cur = lambda: seg.current if seg else currency  # noqa: E731

        def preview(*_):
            t = e.text().strip()
            if seg and "$" in t and "USD" in seg.buttons:
                seg.select("USD")
            amt = finance.parse_amount(t) if t else None
            self._hint(hl, f"That's {finance.fmt(amt, cur())}" if amt is not None else "", edit=e)

        def tidy():
            amt = finance.parse_amount(e.text())
            if amt is not None:
                e.setText(f"{amt:,.2f}".rstrip("0").rstrip(".") if amt % 1 else f"{amt:,.0f}")

        e.textChanged.connect(preview)
        e.editingFinished.connect(tidy)
        if seg:
            seg.changed.connect(preview)
        preview()
        self._get[key] = lambda: finance.parse_amount(e.text()) if e.text().strip() else None
        self._get[key + "_currency"] = cur
        self._checks.append((e, hl, lambda: (
            "Type a number, like 4,400 or 50k" if e.text().strip() and finance.parse_amount(e.text()) is None
            else ("" if optional or e.text().strip() else "Enter an amount"))))
        return e

    def add_date(self, key, label, value: float | None = None, placeholder: str = "e.g. 15 Jan, or 15 Jan 2027",
                 hint: str = ""):
        e = self._edit(placeholder, time.strftime("%d %b %Y", time.localtime(value)).lstrip("0") if value else "")
        hl = self._field(label, e, hint, optional=True)

        def preview(*_):
            ts = _parse_due(e.text())
            if not ts:
                return self._hint(hl, edit=e)
            d = dt.date.fromtimestamp(ts)
            n = (d - dt.date.today()).days
            when = "today" if n == 0 else "tomorrow" if n == 1 else f"in {n} days" if n > 0 else f"{-n} days ago"
            self._hint(hl, f"{d.strftime('%A')} {d.day} {d.strftime('%B %Y')}  ·  {when}", edit=e)

        e.textChanged.connect(preview)
        preview()
        self._get[key] = lambda: _parse_due(e.text())
        self._checks.append((e, hl, lambda: "Couldn't read that date. Try 15 Jan 2027"
                             if e.text().strip() and not _parse_due(e.text()) else ""))
        return e


# ====================================================================== painted widgets
def _dark() -> bool:
    return _qc(C["bg"]).lightness() < 128


def _flow_colors() -> tuple[str, str]:
    """Income / expense for the cash-flow chart. Chosen to differ in lightness as well as hue, and the expense
    bars are hatched too, so the pair still reads apart for people who can't tell red from green."""
    return ("#2fbf8a", "#f2637e") if _dark() else ("#047857", "#f0708c")


def _f(w: QWidget, px: float, weight=QFont.Weight.Normal) -> QFont:
    f = QFont(w.font())
    f.setPixelSize(int(px))
    f.setWeight(weight)
    return f


def _left(p: QPainter, rect: QRectF, s: str, elide: bool = True):
    if elide:
        s = QFontMetrics(p.font()).elidedText(s, Qt.TextElideMode.ElideRight, int(rect.width()))
    p.drawText(rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, s)


def _right(p: QPainter, rect: QRectF, s: str):
    p.drawText(rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, s)


def _hatch(p: QPainter, rect: QRectF, color: str, radius: float = 0):
    """Fill with a light tint of the colour plus diagonal lines in it."""
    c = QColor(color)
    tint = QColor(c)
    tint.setAlphaF(0.30)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(tint)
    p.drawRoundedRect(rect, radius, radius)
    p.setBrush(QBrush(c, Qt.BrushStyle.BDiagPattern))
    p.drawRoundedRect(rect, radius, radius)


class Swatch(QWidget):
    """Legend key: a solid or hatched square."""
    def __init__(self, which: int, hatched: bool = False):
        super().__init__()
        self.which, self.hatched = which, hatched
        self.setFixedSize(11, 11)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        col = _flow_colors()[self.which]
        if self.hatched:
            _hatch(p, QRectF(self.rect()), col, 3)
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(col))
            p.drawRoundedRect(QRectF(self.rect()), 3, 3)


class BalanceCard(QWidget):
    """The headline card: everything you have, on a green card. Click it to hide or show your balances."""
    toggled = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.amount, self.sub, self.hidden = "—", "", False
        self.setFixedHeight(172)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click to hide or show your balances")

    def set(self, amount: str, sub: str, hidden: bool):
        self.amount, self.sub, self.hidden = amount, sub, hidden
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.toggled.emit()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        shape = QPainterPath()
        shape.addRoundedRect(r, 22, 22)
        p.setClipPath(shape)
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0.0, QColor("#0a3d2c"))
        g.setColorAt(0.55, QColor("#0d6b4c"))
        g.setColorAt(1.0, QColor("#19a974"))
        p.fillPath(shape, g)
        p.setPen(Qt.PenStyle.NoPen)                       # soft rings, like the pattern on a bank card
        for cx, cy, rad, a in ((r.right() - 30, r.top() + 10, 120, 22), (r.right() - 110, r.bottom() + 30, 90, 16),
                               (r.right() + 10, r.bottom() - 20, 70, 26)):
            p.setBrush(QColor(255, 255, 255, a))
            p.drawEllipse(QPointF(cx, cy), rad, rad)
        p.setPen(QColor(255, 255, 255, 190))
        p.setFont(_f(self, 13, QFont.Weight.Medium))
        _left(p, QRectF(22, 18, r.width() - 110, 20), "Total balance")
        p.setFont(_f(self, 11, QFont.Weight.DemiBold))
        pill = QRectF(r.right() - 76, 17, 56, 22)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 36))
        p.drawRoundedRect(pill, 11, 11)
        p.setPen(QColor(255, 255, 255, 230))
        p.drawText(pill, Qt.AlignmentFlag.AlignCenter, "Show" if self.hidden else "Hide")
        p.setPen(QColor("#ffffff"))
        f = _f(self, 32, QFont.Weight.DemiBold)
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -0.6)
        p.setFont(f)
        _left(p, QRectF(22, 52, r.width() - 44, 44), self.amount)
        p.setPen(QColor(255, 255, 255, 185))
        p.setFont(_f(self, 13))
        _left(p, QRectF(22, r.bottom() - 44, r.width() - 44, 20), self.sub)
        p.setFont(_f(self, 11, QFont.Weight.Bold))
        p.setPen(QColor(255, 255, 255, 120))
        _right(p, QRectF(22, r.bottom() - 44, r.width() - 44, 20), "NAIRA")


class CashflowChart(QWidget):
    """Income and expense side by side for each day, week or month. Hover a pair for the figures."""

    def __init__(self, fmt):
        super().__init__()
        self.fmt = fmt
        self.data: list[tuple[str, str, float, float]] = []      # (axis label, full label, income, expense)
        self._hover = -1
        self.setFixedHeight(250)
        self.setMouseTracking(True)

    def set_data(self, data):
        self.data = data
        self._hover = -1
        self.update()

    def _plot(self) -> QRectF:
        return QRectF(50, 12, max(10, self.width() - 58), self.height() - 12 - 28)

    def _slot(self, x: float) -> int:
        pl = self._plot()
        if not self.data or not pl.left() <= x <= pl.right():
            return -1
        return min(len(self.data) - 1, int((x - pl.left()) / (pl.width() / len(self.data))))

    def mouseMoveEvent(self, e):
        i = self._slot(e.position().x())
        if i != self._hover:
            self._hover = i
            self.update()

    def leaveEvent(self, e):
        self._hover = -1
        self.update()

    @staticmethod
    def _ceil(v: float) -> float:
        if v <= 0:
            return 1.0
        import math
        mag = 10 ** math.floor(math.log10(v))
        for m in (1, 2, 2.5, 4, 5, 8, 10):
            if v <= m * mag:
                return m * mag
        return 10 * mag

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pl = self._plot()
        small = _f(self, 11.5)
        p.setFont(small)
        if not self.data or not any(d[2] or d[3] for d in self.data):
            p.setPen(_qc(C["mute"]))
            p.setFont(_f(self, 13))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No money in or out in this period yet.")
            return
        top = self._ceil(max(max(d[2], d[3]) for d in self.data))
        for k in range(5):                                     # quiet grid + scale
            y = pl.bottom() - pl.height() * k / 4
            p.setPen(QPen(_qc(C["line"]), 1, Qt.PenStyle.SolidLine if k == 0 else Qt.PenStyle.DotLine))
            p.drawLine(QPointF(pl.left(), y), QPointF(pl.right(), y))
            p.setPen(_qc(C["mute"]))
            _right(p, QRectF(0, y - 9, 42, 18), self.fmt(top * k / 4, short=True))
        n = len(self.data)
        slot = pl.width() / n
        bw = max(4.0, min(30.0, slot * 0.30))
        c_in, c_out = _flow_colors()
        step = 1 if slot >= 34 else 2 if slot >= 17 else 3
        for i, (lab, _full, inn, out) in enumerate(self.data):
            cx = pl.left() + slot * (i + 0.5)
            if i == self._hover:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_qc(C["hover"]))
                p.drawRoundedRect(QRectF(cx - slot / 2 + 2, pl.top(), slot - 4, pl.height()), 8, 8)
            for j, (v, col) in enumerate(((inn, c_in), (out, c_out))):
                if v <= 0:
                    continue
                h = max(2.0, pl.height() * v / top)
                x = cx - bw - 1 if j == 0 else cx + 1
                p.save()
                p.setClipRect(QRectF(x, pl.bottom() - h, bw, h))      # round the top only: the base sits on the axis
                body = QRectF(x, pl.bottom() - h, bw, h + 8)
                if j == 0:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(col))
                    p.drawRoundedRect(body, 4, 4)
                else:
                    _hatch(p, body, col, 4)
                p.restore()
            if i % step == 0 or i == self._hover:
                p.setPen(_qc(C["text"] if i == self._hover else C["mute"]))
                p.setFont(_f(self, 11.5, QFont.Weight.DemiBold if i == self._hover else QFont.Weight.Normal))
                p.drawText(QRectF(cx - 40, pl.bottom() + 6, 80, 18), Qt.AlignmentFlag.AlignCenter, lab)
        if self._hover >= 0:
            self._tooltip(p, pl, slot)

    def _tooltip(self, p: QPainter, pl: QRectF, slot: float):
        _lab, full, inn, out = self.data[self._hover]
        c_in, c_out = _flow_colors()
        rows = [("Income", self.fmt(inn), c_in, False), ("Expense", self.fmt(out), c_out, True)]
        net = inn - out
        fb, fn = _f(self, 12, QFont.Weight.DemiBold), _f(self, 12)
        wv = max(QFontMetrics(fb).horizontalAdvance(v) for _, v, _, _ in rows + [("", self.fmt(abs(net)) + "+", "", 0)])
        w, h = max(150.0, 24 + 70 + wv + 16), 96.0
        cx = pl.left() + slot * (self._hover + 0.5)
        x = cx + slot / 2 + 6
        if x + w > self.width() - 2:
            x = cx - slot / 2 - 6 - w
        box = QRectF(max(2.0, x), pl.top() + 4, w, h)
        p.setPen(QPen(_qc(C["line2"]), 1))
        p.setBrush(_qc(C["panel"]))
        p.drawRoundedRect(box, 12, 12)
        p.setFont(fb)
        p.setPen(_qc(C["text"]))
        _left(p, QRectF(box.left() + 12, box.top() + 8, w - 24, 18), full)
        y = box.top() + 30
        for name, val, col, hatched in rows:
            sw = QRectF(box.left() + 12, y + 4, 10, 10)
            if hatched:
                _hatch(p, sw, col, 3)
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(col))
                p.drawRoundedRect(sw, 3, 3)
            p.setFont(fn)
            p.setPen(_qc(C["dim"]))
            _left(p, QRectF(box.left() + 28, y, 70, 18), name)
            p.setFont(fb)
            p.setPen(_qc(C["text"]))
            _right(p, QRectF(box.left() + 12, y, w - 24, 18), val)
            y += 20
        p.setFont(fn)
        p.setPen(_qc(C["mute"]))
        _left(p, QRectF(box.left() + 28, y + 2, 70, 18), "Net")
        p.setFont(fb)
        p.setPen(_qc(C["text"]))
        _right(p, QRectF(box.left() + 12, y + 2, w - 24, 18), ("+" if net >= 0 else "−") + self.fmt(abs(net)))


class Donut(QWidget):
    """Where the money went: a ring split by category beside a list of the categories. Hover either."""

    def __init__(self, fmt):
        super().__init__()
        self.fmt = fmt
        self.items: list[tuple[str, float, str]] = []
        self.empty = "No spending yet."
        self._hover = -1
        self.setMouseTracking(True)
        self.setFixedHeight(176)

    def set_items(self, items, empty: str = ""):
        self.items, self.empty, self._hover = items, empty or self.empty, -1
        self.setFixedHeight(max(176, 8 + 28 * len(items)))
        self.update()

    def _ring(self) -> QRectF:
        d = 148.0
        return QRectF(4, (self.height() - d) / 2, d, d)

    def _at(self, pos) -> int:
        import math
        x, y = pos.x(), pos.y()
        ring = self._ring()
        if x > ring.right() + 16:
            top = (self.height() - 28 * len(self.items)) / 2
            i = int((y - top) // 28)
            return i if 0 <= i < len(self.items) and y >= top else -1
        dx, dy = x - ring.center().x(), y - ring.center().y()
        if not ring.width() / 2 - 26 <= math.hypot(dx, dy) <= ring.width() / 2 + 2:
            return -1
        ang = (90 - math.degrees(math.atan2(-dy, dx))) % 360       # clockwise from 12 o'clock
        total = sum(v for _, v, _ in self.items) or 1
        acc = 0.0
        for i, (_n, v, _c) in enumerate(self.items):
            acc += v / total * 360
            if ang <= acc:
                return i
        return -1

    def mouseMoveEvent(self, e):
        i = self._at(e.position())
        if i != self._hover:
            self._hover = i
            self.update()

    def leaveEvent(self, e):
        self._hover = -1
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.items:
            p.setPen(_qc(C["mute"]))
            p.setFont(_f(self, 13))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.empty)
            return
        total = sum(v for _, v, _ in self.items) or 1
        ring = self._ring().adjusted(11, 11, -11, -11)
        start = 90.0
        gap = 2.2 if len(self.items) > 1 else 0.0
        for i, (_n, v, col) in enumerate(self.items):
            span = v / total * 360
            c = QColor(col)
            if self._hover >= 0 and i != self._hover:
                c.setAlphaF(0.28)
            p.setPen(QPen(c, 24 if i == self._hover else 20, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
            if span > gap:
                p.drawArc(ring, int((start - gap / 2) * 16), int(-(span - gap) * 16))
            start -= span
        h = self._hover
        cap = self.items[h][0] if h >= 0 else "Spent"
        val = self.items[h][1] if h >= 0 else total
        inner = self._ring().adjusted(30, 30, -30, -30)
        p.setPen(_qc(C["mute"]))
        p.setFont(_f(self, 11.5))
        p.drawText(QRectF(inner.left(), inner.center().y() - 24, inner.width(), 16), Qt.AlignmentFlag.AlignCenter,
                   QFontMetrics(p.font()).elidedText(cap, Qt.TextElideMode.ElideRight, int(inner.width())))
        p.setPen(_qc(C["text"]))
        p.setFont(_f(self, 18, QFont.Weight.DemiBold))
        p.drawText(QRectF(inner.left() - 10, inner.center().y() - 8, inner.width() + 20, 26),
                   Qt.AlignmentFlag.AlignCenter, self.fmt(val, short=True))
        if h >= 0:
            p.setPen(_qc(C["mute"]))
            p.setFont(_f(self, 11.5))
            p.drawText(QRectF(inner.left(), inner.center().y() + 18, inner.width(), 16),
                       Qt.AlignmentFlag.AlignCenter, f"{val / total * 100:.0f}%")
        # the list
        x0 = self._ring().right() + 22
        w = self.width() - x0
        y = (self.height() - 28 * len(self.items)) / 2
        for i, (name, v, col) in enumerate(self.items):
            if i == self._hover:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_qc(C["hover"]))
                p.drawRoundedRect(QRectF(x0 - 8, y + 1, w + 6, 26), 8, 8)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(col))
            p.drawEllipse(QRectF(x0, y + 10, 8, 8))
            p.setFont(_f(self, 13))
            p.setPen(_qc(C["text"]))
            _left(p, QRectF(x0 + 16, y, w - 16 - 104, 28), name)
            p.setFont(_f(self, 13, QFont.Weight.DemiBold))
            _right(p, QRectF(x0, y, w - 44, 28), self.fmt(v, short=True))
            p.setFont(_f(self, 12))
            p.setPen(_qc(C["mute"]))
            _right(p, QRectF(x0, y, w - 4, 28), f"{v / total * 100:.0f}%")
            y += 28


class ProgressList(QWidget):
    """Rows with a progress bar (budgets and savings goals). Each row is a dict:
        title, right, pct (0..1+), color, note, note_bad, striped, inside (text in the bar), mark (0..1 tick), data
    Click a row -> clicked(data)."""
    clicked = pyqtSignal(object)

    def __init__(self, row_h: int = 62, bar_h: int = 8):
        super().__init__()
        self.rows: list[dict] = []
        self.row_h, self.bar_h = row_h, bar_h
        self._hover = -1
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_rows(self, rows):
        self.rows, self._hover = rows, -1
        self.setFixedHeight(len(rows) * self.row_h)
        self.setVisible(bool(rows))
        self.update()

    def _at(self, y: float) -> int:
        i = int(y // self.row_h)
        return i if 0 <= i < len(self.rows) else -1

    def mouseMoveEvent(self, e):
        i = self._at(e.position().y())
        if i != self._hover:
            self._hover = i
            self.update()
            self.setToolTip(self.rows[i].get("tip", "") if i >= 0 else "")

    def leaveEvent(self, e):
        self._hover = -1
        self.update()

    def mouseReleaseEvent(self, e):
        i = self._at(e.position().y())
        if e.button() == Qt.MouseButton.LeftButton and i >= 0:
            self.clicked.emit(self.rows[i]["data"])

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = self.width()
        for i, r in enumerate(self.rows):
            y = i * self.row_h
            if i == self._hover:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_qc(C["hover"]))
                p.drawRoundedRect(QRectF(-2, y + 1, w + 4, self.row_h - 2), 10, 10)
            fr = _f(self, 12.5)
            rw = QFontMetrics(fr).horizontalAdvance(r["right"]) + 4
            p.setFont(_f(self, 13.5, QFont.Weight.Medium))
            p.setPen(_qc(C["text"]))
            x = 6.0
            if r.get("dot"):
                p.save()
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(r["dot"]))
                p.drawEllipse(QRectF(x, y + 14, 8, 8))
                p.restore()
                x += 15
            _left(p, QRectF(x, y + 7, w - x - rw - 14, 22), r["title"])
            p.setFont(fr)
            p.setPen(_qc(C["dim"]))
            _right(p, QRectF(0, y + 7, w - 6, 22), r["right"])
            bar = QRectF(6, y + 32, w - 12, self.bar_h)
            rad = min(6.0, self.bar_h / 2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_qc(C["line"]))
            p.drawRoundedRect(bar, rad, rad)
            pct = max(0.0, min(1.0, r["pct"]))
            if pct > 0:
                fill = QRectF(bar.left(), bar.top(), max(self.bar_h, bar.width() * pct), self.bar_h)
                p.setBrush(QColor(r["color"]))
                p.drawRoundedRect(fill, rad, rad)
                if r.get("striped"):
                    p.save()
                    clip = QPainterPath()
                    clip.addRoundedRect(fill, rad, rad)
                    p.setClipPath(clip)
                    p.setPen(QPen(QColor(255, 255, 255, 60), 3))
                    for sx in range(int(fill.left()) - self.bar_h, int(fill.right()) + self.bar_h, 9):
                        p.drawLine(QPointF(sx, fill.bottom() + 1), QPointF(sx + self.bar_h, fill.top() - 1))
                    p.restore()
                if r.get("inside") and fill.width() > 44:
                    p.setFont(_f(self, 11, QFont.Weight.Bold))
                    p.setPen(QColor("#ffffff"))
                    p.drawText(fill, Qt.AlignmentFlag.AlignCenter, r["inside"])
            if r.get("mark") is not None and 0 < r["mark"] < 1:      # where spending "should" be by today
                mx = bar.left() + bar.width() * r["mark"]
                p.setPen(QPen(_qc(C["text"]), 1.5))
                p.drawLine(QPointF(mx, bar.top() - 3), QPointF(mx, bar.bottom() + 3))
            p.setFont(_f(self, 12))
            p.setPen(_qc(C["bad"] if r.get("note_bad") else C["mute"]))
            _left(p, QRectF(6, y + 32 + self.bar_h + 3, w - 12, 18), r.get("note", ""))
            if r.get("sub_note"):
                p.setFont(_f(self, 11.5, QFont.Weight.DemiBold))
                p.setPen(_qc(r.get("sub_color") or C["text"]))
                _left(p, QRectF(6, y + 32 + self.bar_h + 21, w - 12, 18), r["sub_note"])


class EarningsTargetCard(QWidget):
    """Shows how much you need to make per day, per week, and per month across active saving plans &
    financial goals, plus whether you have met your weekly financial goal."""

    def __init__(self):
        super().__init__()
        self._ep: dict = {}
        self.setFixedHeight(148)

    def set_plan(self, ep: dict):
        self._ep = ep or {}
        has = bool(self._ep.get("has_goals"))
        self.setVisible(has)
        if has:
            self.setFixedHeight(156 if self._ep.get("overhead_month", 0) > 0 else 140)
        self.update()

    def paintEvent(self, _):
        ep = self._ep
        if not ep.get("has_goals"):
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = float(self.width())
        gap = 8.0
        tw = max(60.0, (w - 2 * gap) / 3.0)
        box_h = 56.0
        dark = _dark()

        # 1) Three side-by-side target tiles: NEED / DAY, NEED / WEEK, NEED / MONTH
        tiles = [
            ("MAKE / DAY", ep.get("need_day", 0.0)),
            ("MAKE / WEEK", ep.get("need_week", 0.0)),
            ("MAKE / MONTH", ep.get("need_month", 0.0)),
        ]
        for idx, (lbl, val) in enumerate(tiles):
            rx = idx * (tw + gap)
            r = QRectF(rx, 0.0, tw, box_h)
            p.setPen(QPen(_qc(C["line"]), 1.0))
            p.setBrush(QColor(255, 255, 255, 11) if dark else QColor(0, 0, 0, 8))
            p.drawRoundedRect(r, 10.0, 10.0)
            p.setFont(_f(self, 10.0, QFont.Weight.DemiBold))
            p.setPen(_qc(C["mute"]))
            _left(p, QRectF(rx + 10, 7, tw - 16, 15), lbl)
            disp_val = round(val) if abs(val) >= 100 else val
            fig_full = _fmt(disp_val, "NGN", short=False)
            f_val = _f(self, 15.0, QFont.Weight.Bold)
            if QFontMetrics(f_val).horizontalAdvance(fig_full) > tw - 18:
                fig_full = _fmt(val, "NGN", short=True)
            p.setFont(f_val)
            p.setPen(_qc(C["text"]))
            _left(p, QRectF(rx + 10, 25, tw - 16, 24), fig_full)

        # 2) Weekly financial goal verdict banner + progress bar
        met = bool(ep.get("week_met"))
        wt = float(ep.get("week_target") or 0.0)
        wp = float(ep.get("week_progress") or 0.0)
        pct = float(ep.get("week_pct") or 0.0)
        accent_hex = C["good"] if (met or wt <= 0) else C["warn"]
        ac = _qc(accent_hex)

        by = box_h + 10.0
        bh = float(self.height()) - by - 2.0
        br = QRectF(0.0, by, w, bh)
        bg = QColor(ac)
        bg.setAlpha(28 if dark else 22)
        bd = QColor(ac)
        bd.setAlpha(110 if dark else 95)
        p.setPen(QPen(bd, 1.0))
        p.setBrush(bg)
        p.drawRoundedRect(br, 10.0, 10.0)

        head_l = (
            "✓ Weekly financial goal met!"
            if met else ("All financial goals reached!" if wt <= 0 else f"This week's goal · {pct * 100:.0f}%")
        )
        head_r = f"{_fmt(wp, 'NGN', short=True)} / {_fmt(wt, 'NGN', short=True)}" if wt > 0 else ""
        p.setFont(_f(self, 12.5, QFont.Weight.DemiBold))
        p.setPen(_qc(C["good"]) if (met or wt <= 0) else _qc(C["text"]))
        rw = QFontMetrics(_f(self, 12.0, QFont.Weight.Medium)).horizontalAdvance(head_r) + 8 if head_r else 0
        _left(p, QRectF(12, by + 7, w - 24 - rw, 18), head_l)
        if head_r:
            p.setFont(_f(self, 12.0, QFont.Weight.Medium))
            p.setPen(_qc(C["dim"]))
            _right(p, QRectF(12, by + 7, w - 24, 18), head_r)

        bar = QRectF(12, by + 30, w - 24, 7.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 26) if dark else QColor(0, 0, 0, 22))
        p.drawRoundedRect(bar, 3.5, 3.5)
        fill_pct = 1.0 if wt <= 0 else max(0.0, min(1.0, pct))
        if fill_pct > 0:
            p.setBrush(ac)
            p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(7.0, bar.width() * fill_pct), 7.0), 3.5, 3.5)

        if wt <= 0:
            sub = "Every target-date goal is complete."
        elif met:
            sur = float(ep.get("week_surplus") or 0.0)
            sub = f"Ahead by +{_fmt(sur)} this week" if sur >= 100 else "On target for this week"
        else:
            short = float(ep.get("week_shortfall") or 0.0)
            d_left = int(ep.get("days_left_in_week") or 1)
            catch = float(ep.get("daily_to_catch_up") or 0.0)
            sub = f"{_fmt(short)} left this week  ·  need {_fmt(catch, short=True)}/day over {d_left}d left"
        p.setFont(_f(self, 11.5))
        p.setPen(_qc(C["dim"]))
        _left(p, QRectF(12, by + 42, w - 24, 17), sub)
        if ep.get("overhead_month", 0) > 0:
            p.setFont(_f(self, 11.0))
            p.setPen(_qc(C["mute"]))
            _left(
                p,
                QRectF(12, by + 58, w - 24, 15),
                f"Includes {_fmt(ep['overhead_month'], short=True)}/mo budget & bills on top of saving plans",
            )


class TxTable(QWidget):
    """The transaction list as one painted table: Activity | Date | Time | Account | Status | Amount.
    Columns drop out as it gets narrower (their text moves under the name). Click a row -> clicked(data)."""
    clicked = pyqtSignal(object)
    HEAD, ROW = 36, 56

    def __init__(self):
        super().__init__()
        self.rows: list[dict] = []
        self._hover = -1
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_rows(self, rows: list[dict]):
        """rows: dicts with title, cat, dot, date, time, account, kind, amount, tip, data."""
        self.rows, self._hover = rows, -1
        self.setFixedHeight(self.HEAD + len(rows) * self.ROW)
        self.update()

    def _cols(self) -> list[tuple[str, float, float]]:
        """(name, x, width) for the columns that fit."""
        w = self.width()
        if w >= 760:
            fixed = [("Date", 100), ("Time", 62), ("Account", 124), ("Status", 118), ("Amount", 130)]
        elif w >= 540:
            fixed = [("Date", 100), ("Status", 118), ("Amount", 130)]
        else:
            fixed = [("Amount", 122)]
        flex = w - sum(c for _, c in fixed) - 8
        out, x = [("Activity", 8.0, flex)], 8.0 + flex
        for name, cw in fixed:
            out.append((name, x, float(cw)))
            x += cw
        return out

    def _at(self, y: float) -> int:
        i = int((y - self.HEAD) // self.ROW)
        return i if y >= self.HEAD and 0 <= i < len(self.rows) else -1

    def mouseMoveEvent(self, e):
        i = self._at(e.position().y())
        if i != self._hover:
            self._hover = i
            self.update()

    def leaveEvent(self, e):
        self._hover = -1
        self.update()

    def mouseReleaseEvent(self, e):
        i = self._at(e.position().y())
        if i >= 0 and e.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            self.clicked.emit(self.rows[i]["data"])

    def event(self, e):
        if e.type() == QEvent.Type.ToolTip:
            i = self._at(e.pos().y())
            QToolTip.showText(e.globalPos(), self.rows[i]["tip"] if i >= 0 else "", self)
            return True
        return super().event(e)

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cols = self._cols()
        names = {c[0] for c in cols}
        w = self.width()
        p.setFont(_f(self, 12, QFont.Weight.DemiBold))
        p.setPen(_qc(C["mute"]))
        for name, x, cw in cols:
            if name == "Amount":
                _right(p, QRectF(x, 0, cw - 10, self.HEAD), name)
            else:
                _left(p, QRectF(x + (4 if name == "Activity" else 0), 0, cw, self.HEAD), name)
        p.setPen(QPen(_qc(C["line2"]), 1))
        p.drawLine(QPointF(0, self.HEAD - 0.5), QPointF(w, self.HEAD - 0.5))
        first = max(0, (ev.rect().top() - self.HEAD) // self.ROW)
        last = min(len(self.rows) - 1, (ev.rect().bottom() - self.HEAD) // self.ROW)
        f_title, f_sub, f_cell = _f(self, 14, QFont.Weight.Medium), _f(self, 12.5), _f(self, 13)
        f_amt, f_pill = _f(self, 14, QFont.Weight.DemiBold), _f(self, 11.5, QFont.Weight.DemiBold)
        for i in range(first, last + 1):
            r = self.rows[i]
            y = self.HEAD + i * self.ROW
            col = QColor(tone(r["kind"]))
            if i == self._hover:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_qc(C["hover"]))
                p.drawRoundedRect(QRectF(0, y + 2, w, self.ROW - 4), 12, 12)
            elif i < len(self.rows) - 1:
                p.setPen(QPen(_qc(C["line"]), 1))
                p.drawLine(QPointF(8, y + self.ROW - 0.5), QPointF(w - 8, y + self.ROW - 0.5))
            for name, x, cw in cols:
                cell = QRectF(x, y, cw - 10, self.ROW)
                if name == "Activity":
                    tint = QColor(col)
                    tint.setAlphaF(0.15)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(tint)
                    p.drawEllipse(QRectF(x + 4, y + (self.ROW - 34) / 2, 34, 34))
                    ico = {"in": "cash_in", "out": "cash_out", "own": "swap"}[r["kind"]]
                    p.drawPixmap(int(x + 13), int(y + (self.ROW - 16) / 2), _ico(ico, col.name(), 16).pixmap(16, 16))
                    tx = x + 50
                    p.setFont(f_title)
                    p.setPen(_qc(C["text"]))
                    _left(p, QRectF(tx, y + 9, cw - 60, 20), r["title"])
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(r["dot"]))
                    p.drawEllipse(QRectF(tx, y + 36, 6, 6))
                    sub = r["cat"]
                    if "Account" not in names:
                        sub += f"  ·  {r['account']}"
                    if "Date" not in names:
                        sub += f"  ·  {r['date']}"
                    if "Time" not in names:
                        sub += f"  ·  {r['time']}"
                    p.setFont(f_sub)
                    p.setPen(_qc(C["mute"]))
                    _left(p, QRectF(tx + 12, y + 29, cw - 72, 20), sub)
                elif name == "Status":
                    label = {"in": "Received", "out": "Spent", "own": "To yourself"}[r["kind"]]
                    p.setFont(f_pill)
                    pw = QFontMetrics(f_pill).horizontalAdvance(label) + 30
                    pill = QRectF(x, y + (self.ROW - 24) / 2, pw, 24)
                    tint = QColor(col)
                    tint.setAlphaF(0.13)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(tint)
                    p.drawRoundedRect(pill, 12, 12)
                    p.setBrush(col)
                    p.drawEllipse(QRectF(pill.left() + 10, pill.center().y() - 3, 6, 6))
                    p.setPen(_qc(C["text"]))
                    _left(p, QRectF(pill.left() + 22, pill.top(), pw - 22, 24), label, elide=False)
                elif name == "Amount":
                    p.setFont(f_amt)
                    p.setPen(col)
                    _right(p, cell, r["amount"])
                else:
                    p.setFont(f_cell)
                    p.setPen(_qc(C["dim"]))
                    _left(p, cell, r[name.lower()])


# ====================================================================== cards
class StatTile(QFrame):
    """One headline figure: a colour-coded icon and label, the amount, and a line of context."""

    def __init__(self, label: str, icon: str, kind: str = ""):
        super().__init__()
        self.setObjectName("panel")
        self.kind, self.icon_name = kind, icon
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(4)
        h = QHBoxLayout()
        h.setSpacing(8)
        self.ico = QLabel()
        self.ico.setFixedSize(26, 26)
        self.ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h.addWidget(self.ico)
        h.addWidget(text(label, "micro"), 1)
        v.addLayout(h)
        v.addSpacing(4)
        self.value = ui.Elided("—", "title")
        v.addWidget(self.value)
        self.sub = ui.Elided("", "faint")
        v.addWidget(self.sub)

    def set(self, value: str, sub: str = "", sub_kind: str = "", tip: str = ""):
        col = tone(self.kind) if self.kind else C["text"]
        ic = tone(self.kind) if self.kind else C["dim"]
        self.ico.setPixmap(_ico(self.icon_name, ic, 15).pixmap(15, 15))
        self.ico.setStyleSheet(f"background: {ui.rgba(ic, 0.14)}; border-radius: 13px;")
        self.value.setStyleSheet(f"font-size: 20px; font-weight: 600; letter-spacing: -0.3px; color: {col};")
        self.value.setText(value)
        self.sub.setStyleSheet(f"color: {tone(sub_kind)};" if sub_kind else "")
        self.sub.setText(sub)
        self.setToolTip(tip)


class SubRow(QFrame):
    """A subscription: name and how it's billed on the left, the amount and when it's due on the right.
    Click to edit (removing it is in the edit dialog)."""

    def __init__(self, x: dict, on_click):
        super().__init__()
        import finance
        self.setObjectName("row")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click to edit or remove")
        self._cb = lambda: on_click(x)
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 10, 12, 10)
        h.setSpacing(10)
        left = QVBoxLayout()
        left.setSpacing(2)
        name = ui.Elided(x["name"], "body")
        name.setStyleSheet("font-weight: 500;")
        left.addWidget(name)
        bits = [x["cycle"].capitalize()]
        if x["next_due"]:
            bits.append(time.strftime("%d %b", time.localtime(x["next_due"])).lstrip("0"))
        src = {"pattern": "spotted from repeat payments", "email": "from emails"}.get(x["source"])
        if src:
            bits.append(src)
        left.addWidget(ui.Elided("  ·  ".join(bits), "faint"))
        h.addLayout(left, 1)
        right = QVBoxLayout()
        right.setSpacing(4)
        amt = text(_fmt(x["amount"], x["currency"]) if x["amount"] else "—", "body")
        amt.setStyleSheet("font-weight: 600;")
        right.addWidget(amt, 0, Qt.AlignmentFlag.AlignRight)
        dl = _days_left(x)
        soon = dl is not None and dl <= SOON_DAYS
        right.addWidget(Chip(_due_text(dl), tone("pending") if soon else C["mute"] if dl is None else C["dim"]),
                        0, Qt.AlignmentFlag.AlignRight)
        h.addLayout(right)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self._cb()
        super().mouseReleaseEvent(e)


class AccountRow(QFrame):
    """One account under the balance card: name and when it was last updated, the balance on the right."""

    def __init__(self, a: dict, on_click, hidden: bool = False):
        super().__init__()
        import finance
        self.setObjectName("row")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cb = lambda: on_click(a)
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 9, 14, 9)
        h.setSpacing(10)
        left = QVBoxLayout()
        left.setSpacing(1)
        name = ui.Elided(a["name"], "body")
        name.setStyleSheet("font-weight: 500;")
        left.addWidget(name)
        low = bool(a.get("low_alert")) and a["current"] is not None and a["current"] < a["low_alert"]
        if a["current"] is None:
            sub = "Waiting for a balance"
        else:
            sub = f"Updated {_ago(a['as_of'])}  ·  " + ("bank alert" if a["balance_src"] == "alert" else "by you")
        left.addWidget(ui.Elided(sub, "faint"))
        h.addLayout(left, 1)
        if a["current"] is None:
            h.addWidget(Chip("Set balance", tone("pending")))
        else:
            if low:
                h.addWidget(Chip("Low", tone("out")))
            amt = text(_fmt(a["current"], a["currency"]), "body")
            amt.setStyleSheet("font-weight: 600;" + (f"color: {tone('out')};" if low else ""))
            h.addWidget(amt)
        self.setToolTip("Click to update the balance"
                        + (f"\nLast activity {_ago(a['last_tx'])}" if a.get("last_tx") else "")
                        + (f"\nWarns you below {_fmt(a['low_alert'], a['currency'])}" if a.get("low_alert") else ""))

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self._cb()
        super().mouseReleaseEvent(e)


def _panel(title: str, *right) -> tuple[QFrame, QVBoxLayout, QLabel]:
    """A titled card: (frame, body layout, the faint note beside the title)."""
    box = QFrame()
    box.setObjectName("panel")
    box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
    v = QVBoxLayout(box)
    v.setContentsMargins(18, 14, 18, 16)
    v.setSpacing(10)
    h = QHBoxLayout()
    h.setSpacing(8)
    h.addWidget(text(title, "heading"))
    note = text("", "faint")
    h.addWidget(note)
    h.addStretch()
    for w in right:
        h.addWidget(w)
    v.addLayout(h)
    return box, v, note


def _detach(layout):
    """Empty a layout without deleting the widgets in it (they are about to be placed again)."""
    while layout.count():
        it = layout.takeAt(0)
        if it.layout() is not None:
            _detach(it.layout())
            it.layout().deleteLater()


# ====================================================================== page
class MoneyPage(Page):
    title = "Finance"
    wide = True
    subtitle = "Your local cash flow, saving plans, budgets, and bank alerts."
    TWO_COLUMNS_FROM = 1080     # page width at which the workspace splits into primary + sidebar columns

    def __init__(self):
        super().__init__()
        import finance
        self.fin = f = finance
        self.hide_btn = IconButton("eye_off", "Hide amounts", self._toggle_hide, size=44)
        self.actions.addWidget(self.hide_btn)

        self.new_btn = ui.button("New", "", None, ico="plus")
        nm = QMenu(self.new_btn)
        nm.addAction("Saving plan or financial goal…", self._add_goal)
        nm.addAction("Monthly category budget…", self._add_budget)
        nm.addAction("Build full budget plan…", self._plan_budget)
        nm.addAction("Recurring subscription…", self._add_sub)
        nm.addAction("Bank or cash account…", self._add_account)
        nm.addSeparator()
        nm.addAction("Email alert sources…", self._sources)
        self.new_btn.setMenu(nm)
        self.new_btn.setToolTip("Add a saving plan, financial goal, budget, subscription, account, or email source")
        self.actions.addWidget(self.new_btn)

        self.sources_btn = ui.button("Sources", "", self._sources, ico="mail")
        self.sources_btn.setToolTip("Choose which mailboxes and bank alert senders Delilah reads locally")
        self.actions.addWidget(self.sources_btn)

        self.sync_btn = ui.button("Check emails", "primary", None, ico="refresh")
        sm = QMenu(self.sync_btn)
        sm.addAction("Check the last 7 days", lambda: self._sync())
        sm.addAction("Go back to 1 January", lambda: self._sync(since=dt.datetime(dt.date.today().year, 1, 1).timestamp()))
        sm.addAction("Go back 2 years", lambda: self._sync(since=time.time() - 730 * 86400))
        self.sync_btn.setMenu(sm)
        self.sync_btn.setToolTip("Read your bank emails now. Going further back picks up older transactions; "
                                 "nothing is counted twice.")
        self.actions.addWidget(self.sync_btn)
        self._progress = ""
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(400)
        self._progress_timer.timeout.connect(lambda: self._progress and self.status.setText(self._progress))

        # ---- this month, in four even headline figures across the top
        self.tiles = ui.FlowGrid(min_col=190, spacing=12, even=True)
        self.t_in = StatTile("Money in", "cash_in", "in")
        self.t_out = StatTile("Money out", "cash_out", "out")
        self.t_own = StatTile("To yourself", "swap", "own")
        self.t_due = StatTile("Due soon", "clock", "pending")
        for t in (self.t_in, self.t_out, self.t_own, self.t_due):
            self.tiles.add(t)

        # ---- cash flow
        self.flow_unit = Segmented([("day", "Days"), ("week", "Weeks"), ("month", "Months")], "month")
        self.flow_unit.changed.connect(lambda _: self.refresh(True))
        self.flow_box, fv, self.flow_note = _panel("Cash flow", self.flow_unit)
        lg = QHBoxLayout()
        lg.setSpacing(6)
        for which, hatched, label in ((0, False, "Income"), (1, True, "Expense")):
            lg.addWidget(Swatch(which, hatched))
            lg.addWidget(text(label, "small"))
            lg.addSpacing(10)
        lg.addStretch()
        fv.addLayout(lg)
        self.flow = CashflowChart(_fmt)
        fv.addWidget(self.flow)

        # ---- balance + accounts (clean framed panel)
        self._hide = HIDE["on"] = (store.get_setting("finance_hide", "0") or "0") == "1"
        self._show_hide_btn()
        self.bal_box = QWidget()
        bv = QVBoxLayout(self.bal_box)
        bv.setContentsMargins(0, 0, 0, 0)
        bv.setSpacing(14)
        self.card = BalanceCard()
        self.card.toggled.connect(self._toggle_hide)
        bv.addWidget(self.card)
        self.acc_panel, acc_pv, _ = _panel("Accounts", ui.button("Add", "ghost", self._add_account, ico="plus"))
        self.acc_list = QVBoxLayout()
        self.acc_list.setSpacing(6)
        acc_pv.addLayout(self.acc_list)
        bv.addWidget(self.acc_panel)
        self.bal_box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)

        # ---- budget planner
        self.bud_box, bud_v, self.bud_note = _panel(
            "Budget", ui.button("Plan", "ghost", self._plan_budget, ico="star"),
            ui.button("Add", "ghost", self._add_budget, ico="plus"))
        self.bud_sum = text("", "small", wrap=True)
        bud_v.addWidget(self.bud_sum)
        self.bud_list = ProgressList(row_h=62, bar_h=8)
        self.bud_list.clicked.connect(self._edit_budget)
        bud_v.addWidget(self.bud_list)

        # ---- saving plans & financial goals
        self.goal_box, goal_v, self.goal_note = _panel(
            "Goals & saving plans",
            ui.button("Check week", "ghost", self._remind_weekly_goal, ico="bell"),
            ui.button("New", "ghost", self._add_goal, ico="plus"),
        )
        self.goal_targets = EarningsTargetCard()
        goal_v.addWidget(self.goal_targets)
        self.goal_exp_row = QWidget()
        ger = QHBoxLayout(self.goal_exp_row)
        ger.setContentsMargins(2, 0, 2, 2)
        ger.setSpacing(8)
        self.goal_exp_sw = ui.ToggleSwitch(self.fin.goals_include_expenses())
        self.goal_exp_sw.toggled.connect(self._toggle_goal_expenses)
        ger.addWidget(self.goal_exp_sw)
        ger.addWidget(text("Include monthly budget & bills in what I need to make", "small", wrap=True), 1)
        goal_v.addWidget(self.goal_exp_row)
        self.goal_empty = text("", "small", wrap=True)
        goal_v.addWidget(self.goal_empty)
        self.goal_list = ProgressList(row_h=94, bar_h=16)
        self.goal_list.clicked.connect(self._edit_goal)
        goal_v.addWidget(self.goal_list)

        # ---- where it went
        self.cat_period = Segmented([("this month", "Month"), ("last month", "Last"), ("this week", "Week")],
                                    "this month")
        self.cat_period.changed.connect(lambda _: self.refresh(True))
        self.cat_box, cat_v, _n = _panel("Where it went", self.cat_period)
        self.donut = Donut(_fmt)
        cat_v.addWidget(self.donut)
        self.people = text("", "faint", wrap=True)
        cat_v.addWidget(self.people)

        # ---- subscriptions
        self.sub_box = QFrame()
        self.sub_box.setObjectName("panel")
        self.sub_box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.sub_v = QVBoxLayout(self.sub_box)
        self.sub_v.setContentsMargins(18, 14, 18, 16)
        self.sub_v.setSpacing(8)

        # ---- transactions
        self.acc_pick = QComboBox()
        self.acc_pick.setMinimumWidth(140)
        self.acc_pick.currentIndexChanged.connect(lambda _: self._refilter())
        self.when_pick = QComboBox()
        for key, label in (("month", "This month"), ("last", "Last month"), ("90", "Last 90 days"),
                           ("year", "This year"), ("all", "All time")):
            self.when_pick.addItem(label, key)
        self.when_pick.setCurrentIndex(2)
        self.when_pick.currentIndexChanged.connect(lambda _: self._refilter())
        export = IconButton("export", "Save what's listed as a spreadsheet (CSV)", self._export, size=40)
        self.tx_box, tx_v, self.status = _panel("Transactions", self.acc_pick, self.when_pick, export)
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.dir = Segmented([("", "All"), ("in", "Money in"), ("out", "Money out"), ("own", "To yourself")], "")
        self.dir.changed.connect(lambda _: self._refilter())
        bar.addWidget(self.dir)
        bar.addStretch()
        self.search = ui.SearchField("Search people, places, categories…")
        self._search_tmr = QTimer(self)     # wait for a pause in typing before rebuilding the list
        self._search_tmr.setSingleShot(True)
        self._search_tmr.setInterval(180)
        self._search_tmr.timeout.connect(self._refilter)
        self.search.textChanged.connect(lambda _: self._search_tmr.start())
        self.search.setMaximumWidth(300)
        self.search.setToolTip("Ctrl+F")
        bar.addWidget(self.search, 1)
        tx_v.addLayout(bar)
        self.tx_sum = QLabel()
        self.tx_sum.setTextFormat(Qt.TextFormat.RichText)
        self.tx_sum.setStyleSheet("font-size: 13px;")
        tx_v.addWidget(self.tx_sum)
        self.table = TxTable()
        self.table.clicked.connect(self._tx_menu)
        tx_v.addWidget(self.table)
        self.tx_empty = EmptyState("search", "Nothing matches", "No transactions fit that search and those filters.")
        tx_v.addWidget(self.tx_empty)
        self.more_btn = ui.button("Show more", "ghost", self._show_more)
        mh = QHBoxLayout()
        mh.addStretch()
        mh.addWidget(self.more_btn)
        mh.addStretch()
        tx_v.addLayout(mh)
        find = QShortcut(QKeySequence(QKeySequence.StandardKey.Find), self)
        find.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        find.activated.connect(lambda: (self.search.setFocus(), self.search.selectAll()))

        self.dash = QVBoxLayout()
        self.dash.setSpacing(18)
        self.body.addLayout(self.dash)
        self.body.addStretch()
        self._mode = ""
        self._arrange("narrow")

        self._rows: list[dict] = []         # every transaction, newest first (read once per refresh)
        self._listed: list[dict] = []       # the ones that pass the filters
        self._limit = PAGE_ROWS
        self._accs_loaded = False
        self._last_refresh = 0.0
        self._syncing = False
        self._sig = None    # what each part last drew; the Hub sets this to None to force a redraw (theme change)

    # ---------------------------------------------------------------- layout
    def _arrange(self, mode: str):
        """Three responsive tiers:
        - wide (>=1080px): 4 KPI tiles full-width on top; primary column (Saving plans & goals, Cash flow,
          Transactions) on the left (5/8) and Accounts, Budget, Where it went, Subscriptions on the right (3/8).
        - medium (740..1079px): 4 KPI tiles, 2-up Balance/Goals row, Cash flow, 2-up Budget/Breakdown row, Transactions.
        - stack (<740px): clean single-column stack so narrow split-screen windows never clip."""
        if mode == self._mode:
            return
        self._mode = mode
        _detach(self.dash)

        def col(*ws):
            v = QVBoxLayout()
            v.setSpacing(18)
            for w in ws:
                v.addWidget(w)
            v.addStretch()
            return v

        self.dash.addWidget(self.tiles)
        if mode == "wide":
            h = QHBoxLayout()
            h.setSpacing(18)
            h.addLayout(col(self.goal_box, self.flow_box, self.tx_box), 5)
            h.addLayout(col(self.bal_box, self.bud_box, self.cat_box, self.sub_box), 3)
            self.dash.addLayout(h)
        elif mode == "medium":
            top_pair = QHBoxLayout()
            top_pair.setSpacing(18)
            top_pair.addLayout(col(self.bal_box), 1)
            top_pair.addLayout(col(self.goal_box), 1)
            self.dash.addLayout(top_pair)
            self.dash.addWidget(self.flow_box)
            mid_pair = QHBoxLayout()
            mid_pair.setSpacing(18)
            mid_pair.addLayout(col(self.bud_box, self.sub_box), 1)
            mid_pair.addLayout(col(self.cat_box), 1)
            self.dash.addLayout(mid_pair)
            self.dash.addWidget(self.tx_box)
        else:
            for w in (self.bal_box, self.goal_box, self.flow_box, self.bud_box, self.cat_box, self.sub_box, self.tx_box):
                self.dash.addWidget(w)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        cw = self.column.width()
        self._arrange("wide" if cw >= self.TWO_COLUMNS_FROM else ("medium" if cw >= 740 else "stack"))

    # ---------------------------------------------------------------- data
    def showEvent(self, e):
        super().showEvent(e)
        self.refresh(True)

    def _changed(self, part: str, sig) -> bool:
        """True when this part of the page needs redrawing: its data differs from what is on screen."""
        if not isinstance(self._sig, dict):
            self._sig = {}
        if self._sig.get(part) == sig:
            return False
        self._sig[part] = sig
        return True

    def reload(self):
        """Refresh right now (the Hub calls this after it runs a command for you)."""
        self.refresh(True)

    def refresh(self, force=False, *_):
        """The Hub calls this every 2 seconds for the tab that's open. Nothing is read or worked out unless the
        Finance tab is actually on screen, and then only once a minute; your own clicks and edits pass force=True."""
        if not self.isVisible():
            return
        now = time.monotonic()
        if not force and isinstance(self._sig, dict) and now - self._last_refresh < REFRESH_EVERY:
            return
        self._last_refresh = now
        f = self.fin
        accs = f.accounts()
        subs = f.subscriptions()
        self._rows = f.transactions(0, limit=1000000)
        ngn = [r for r in self._rows if r["currency"] == "NGN"]
        m0, _, _ = f.period("this month")
        month = [r for r in ngn if r["ts"] >= m0]

        self._draw_balance(accs)
        self._draw_month(month, ngn, subs)
        self._draw_flow(ngn)
        self._draw_budgets(month, m0)
        self._draw_goals()
        self._draw_categories(ngn)
        if self._changed("subs", repr([{k: v for k, v in x.items() if k != "next_due"} | {"due": int(x["next_due"] or 0)}
                                       for x in subs])):
            self._draw_subs(subs)

        if not self._accs_loaded or self.acc_pick.count() != len(accs) + 1:
            self.acc_pick.blockSignals(True)
            cur = self.acc_pick.currentData()
            self.acc_pick.clear()
            self.acc_pick.addItem("All accounts", "")
            for a in accs:
                self.acc_pick.addItem(a["name"], a["key"])
            self.acc_pick.setCurrentIndex(max(0, self.acc_pick.findData(cur)))
            self.acc_pick.blockSignals(False)
            self._accs_loaded = True
        self._draw_transactions()

    def _toggle_hide(self):
        """Mask every amount on the page (for a screenshot or a shared screen); it stays that way until
        you switch it back, also after closing the Hub."""
        self._hide = HIDE["on"] = not self._hide
        store.set_setting("finance_hide", "1" if self._hide else "0")
        self._show_hide_btn()
        self._sig = None            # every part shows amounts, so every part is redrawn
        self.refresh(True)
        self.flow.update()
        self.donut.update()

    def _show_hide_btn(self):
        self.hide_btn.setIcon(ui.icon("eye" if self._hide else "eye_off", C["text"], 17))
        self.hide_btn.setToolTip("Amounts are hidden. Click to show them again." if self._hide else
                                 "Hide amounts (replace every figure with dots for screenshots or screen-sharing)")

    def _draw_balance(self, accs):
        f = self.fin
        ngn = [a for a in accs if a["current"] is not None and a["currency"] == "NGN"]
        unknown = [a for a in accs if a["current"] is None]
        self.card.set(_fmt(sum(a["current"] for a in ngn)),
                      f"{_plural(len(ngn), 'account')}" + (f"  ·  {len(unknown)} waiting for a balance" if unknown else ""),
                      self._hide)
        if self._changed("accs", (repr(accs), self._hide, int(time.time() // 300))):
            ui.clear_layout(self.acc_list)
            for a in accs:
                self.acc_list.addWidget(AccountRow(a, self._edit_account, self._hide))

    def _draw_month(self, month, ngn, subs):
        """The four headline tiles. Only label text changes here, so it runs on every refresh."""
        f = self.fin
        ins = [r["amount"] for r in month if r["direction"] == "in" and not r["own"]]
        outs = [r["amount"] for r in month if r["direction"] == "out" and not r["own"]]
        own_out = [r["amount"] for r in month if r["own"] and r["direction"] == "out"]
        own_in = [r["amount"] for r in month if r["own"] and r["direction"] == "in"]
        m0, _, _ = f.period("this month")
        l0, _, _ = f.period("last month")
        cut = l0 + (time.time() - m0)                      # the same point in last month
        prev = [r for r in ngn if l0 <= r["ts"] < cut and not r["own"]]
        p_in = sum(r["amount"] for r in prev if r["direction"] == "in")
        p_out = sum(r["amount"] for r in prev if r["direction"] == "out")
        name = dt.date.today().strftime("%B")

        def delta(now_v, before, up_is_good):
            if not before:
                return "", ""
            ch = (now_v - before) / before * 100
            good = (ch >= 0) == up_is_good
            return f"{'▲' if ch >= 0 else '▼'} {abs(ch):.0f}% vs last month", ("in" if good else "out") if abs(ch) >= 5 else ""

        d, k = delta(sum(ins), p_in, True)
        self.t_in.set(_fmt(sum(ins)), d or (_plural(len(ins), "payment") + " received" if ins else "nothing yet"), k,
                      f"{_plural(len(ins), 'payment')} received in {name}."
                      + (f" By this day last month: {_fmt(p_in)}." if p_in else ""))
        d, k = delta(sum(outs), p_out, False)
        self.t_out.set(_fmt(sum(outs)), d or (_plural(len(outs), "payment") + " made" if outs else "nothing yet"), k,
                       f"{_plural(len(outs), 'payment')} made in {name}."
                       + (f" By this day last month: {_fmt(p_out)}." if p_out else ""))
        # a move shows up as money out of one account and (when that bank also emails) money into the other
        moved, n_moves = max(sum(own_out), sum(own_in)), max(len(own_out), len(own_in))
        self.t_own.set(_fmt(moved), f"{_plural(n_moves, 'move')}, not spending" if n_moves else "no moves yet",
                       tip="Money you moved between your own accounts. It isn't counted as spending or income.")
        due = [x for x in subs if _days_left(x) is not None and _days_left(x) <= SOON_DAYS]
        by_cur: dict[str, float] = {}
        for x in due:
            if x["amount"]:
                by_cur[x["currency"]] = by_cur.get(x["currency"], 0) + x["amount"]
        if due:
            first = due[0]
            self.t_due.set(" + ".join(_fmt(v, c) for c, v in by_cur.items()) or _plural(len(due), "payment"),
                           f"{first['name']} {_due_text(_days_left(first))}"
                           + (f"  +{len(due) - 1} more" if len(due) > 1 else ""),
                           tip="\n".join(f"{x['name']}: {_fmt(x['amount'], x['currency']) if x['amount'] else '—'}, "
                                         f"{_due_text(_days_left(x))}" for x in due))
        else:
            self.t_due.set("Nothing", f"no payments in the next {SOON_DAYS} days")

    def _draw_flow(self, ngn):
        f = self.fin
        unit = self.flow_unit.current
        today = dt.date.today()
        buckets: list[tuple[dt.date, dt.date, str, str]] = []      # start, end (exclusive), axis label, full label
        if unit == "day":
            for i in range(13, -1, -1):
                d = today - dt.timedelta(days=i)
                buckets.append((d, d + dt.timedelta(days=1), str(d.day), f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"))
        elif unit == "week":
            monday = today - dt.timedelta(days=today.weekday())
            for i in range(9, -1, -1):
                d = monday - dt.timedelta(weeks=i)
                buckets.append((d, d + dt.timedelta(days=7), f"{d.day} {d.strftime('%b')}",
                                f"Week of {d.day} {d.strftime('%b')}"))
        else:
            y, m = today.year, today.month
            months = []
            for _i in range(12):
                months.append((y, m))
                y, m = (y, m - 1) if m > 1 else (y - 1, 12)
            for y, m in reversed(months):
                d = dt.date(y, m, 1)
                end = dt.date(y + (m == 12), m % 12 + 1, 1)
                buckets.append((d, end, d.strftime("%b"), d.strftime("%B %Y")))
        data = []
        for a, b, lab, full in buckets:
            ta, tb = time.mktime(a.timetuple()), time.mktime(b.timetuple())
            rs = [r for r in ngn if ta <= r["ts"] < tb and not r["own"]]
            data.append((lab, full, sum(r["amount"] for r in rs if r["direction"] == "in"),
                         sum(r["amount"] for r in rs if r["direction"] == "out")))
        self.flow.set_data(data)
        net = sum(d[2] - d[3] for d in data)
        span = {"day": "the last 14 days", "week": "the last 10 weeks", "month": "the last 12 months"}[unit]
        self.flow_note.setText(f"Net {'+' if net >= 0 else '−'}{_fmt(abs(net), short=True)} over {span}"
                               if any(d[2] or d[3] for d in data) else "")

    def _draw_budgets(self, month, m0):
        f = self.fin
        bs = f.budgets(m0)
        today = dt.date.today()
        days_in = (dt.date(today.year + (today.month == 12), today.month % 12 + 1, 1) - today.replace(day=1)).days
        elapsed = today.day / days_in
        days_left = days_in - today.day + 1
        plan = f.budget_plan() if bs else {}
        self.bud_note.setText(today.strftime("%B") + (f"  ·  {plan['name']}" if plan.get("name") else ""))
        if not bs:
            self.bud_sum.setText("Press <b>Plan</b> to build a whole budget from a template that fits your income and "
                                 "the way you spend, or <b>Add</b> a single limit. Delilah then shows how much is left "
                                 "and whether you're spending faster than the month is passing.")
            self.bud_list.set_rows([])
            return
        limit, spent = sum(b["amount"] for b in bs), sum(b["spent"] for b in bs)
        left = limit - spent
        self.bud_sum.setText(
            (f"<b>{_fmt(left)}</b> left of {_fmt(limit)}  ·  about <b>{_fmt(left / days_left, short=True)}</b> a day "
             f"for the {_plural(days_left, 'day')} left" if left >= 0
             else f"<b style='color:{C['bad']}'>{_fmt(-left)} over</b> your {_fmt(limit)} budget this month")
            + (f"  ·  {_fmt(plan['save'], short=True)} to put aside" if plan.get("save", 0) >= 1 and left >= 0 else ""))
        rows = []
        for b in bs:
            over, near = b["left"] < 0, b["pct"] >= 0.8
            ahead = b["pct"] > elapsed + 0.10 and not over
            heading = b["spent"] / elapsed if elapsed else b["spent"]      # where this pace ends the month
            note = (f"Over by {_fmt(-b['left'])}" if over else
                    f"{_fmt(b['left'])} left" + (f"  ·  on course for {_fmt(heading, short=True)} by month end"
                                                 if ahead and heading > b["amount"] else
                                                 "  ·  spending faster than the month" if ahead else ""))
            rows.append({"title": b["category"], "dot": f.CAT_COLORS.get(b["category"], "#9ca3af"),
                         "right": f"{_fmt(b['spent'], short=True)} of {_fmt(b['amount'], short=True)}",
                         "pct": b["pct"], "color": C["bad"] if over else C["warn"] if near or ahead else C["good"],
                         "note": note, "note_bad": over, "mark": elapsed, "data": b,
                         "tip": f"{b['category']}: {_fmt(b['spent'])} spent of {_fmt(b['amount'])} "
                                f"({b['pct'] * 100:.0f}%).\nThe tick marks how far through the month we are "
                                f"({elapsed * 100:.0f}%). Click to change the limit."})
        self.bud_list.set_rows(rows)

    def _toggle_goal_expenses(self, on: bool):
        self.fin.set_goals_include_expenses(on)
        self._ping_daemon_money()
        self.refresh(True)

    def _ping_daemon_money(self, speak_check: bool = False):
        """Notify the running Delilah daemon so Money Pulse and spoken weekly check-ins update immediately."""
        def _send():
            import json as _json, os as _os, socket as _socket
            sock_path = _os.path.join(_os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "delilah-cmd.sock")
            if not _os.path.exists(sock_path):
                return
            try:
                with _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM) as s:
                    s.settimeout(2.5)
                    s.connect(sock_path)
                    cmd = "have I met my financial goals for the week" if speak_check else "__refresh_money_pulse__"
                    s.sendall((_json.dumps({"cmd": cmd, "speak": speak_check}) + "\n").encode("utf-8"))
                    s.recv(4096)
            except Exception:
                pass
        run_bg(_send, lambda _: None)

    def _remind_weekly_goal(self):
        ep = self.fin.earnings_plan()
        if not ep["has_goals"]:
            ui.toast(self, "Add a saving plan or financial goal first", "New goal", self._add_goal)
            return
        ui.toast(self, f"{ep['reminder_title']} — {ep['reminder_body']}")
        self._ping_daemon_money(speak_check=True)

    def _draw_goals(self):
        f = self.fin
        ep = f.earnings_plan()
        gs = ep["goals"]
        self.goal_empty.setVisible(not gs)
        self.goal_targets.set_plan(ep)
        has_saving = any(g["kind"] == "saving" for g in gs)
        has_overhead_src = bool(f.budgets() or f.subscriptions())
        self.goal_exp_row.setVisible(bool(gs and has_saving and has_overhead_src))
        if self.goal_exp_sw.isChecked() != ep["include_expenses"]:
            self.goal_exp_sw.setChecked(ep["include_expenses"])
        if not gs:
            self.goal_note.setText("")
            self.goal_empty.setText(
                "Add a <b>saving plan</b> (e.g. Rent, Laptop, Emergency fund) or a <b>financial / earning goal</b> "
                "(weekly, monthly, or by a date). Delilah works out how much you need to make per day, per week, "
                "and per month, and reminds you whether you've met your weekly goal."
            )
            self.goal_list.set_rows([])
            return
        done = sum(1 for g in gs if g["done"])
        self.goal_note.setText(f"{done} of {len(gs)} reached" if done else f"{len(gs)} active")
        rows = []
        for g in gs:
            cur = g["currency"]
            is_inc = g["kind"] == "income"
            cyc = g["cycle"]
            kind_lbl = "Income goal" if is_inc else "Saving plan"
            cyc_lbl = {"weekly": "Weekly", "monthly": "Monthly", "target": "Target"}[cyc]
            dot_col = "#6366f1" if is_inc else "#10b981"

            if g["done"] and cyc == "target":
                note = "Reached. Well done."
                sub_note = f"{kind_lbl} completed"
            else:
                if g["done"]:
                    note = f"✓ {cyc_lbl} target met!"
                else:
                    note = f"{_fmt(g['to_go'], cur)} to go"
                    if cyc == "weekly":
                        note += " this week"
                    elif cyc == "monthly":
                        note += " this month"
                    elif g.get("overdue"):
                        note += "  ·  target date passed"
                    elif g.get("due"):
                        note += f"  ·  by {time.strftime('%d %b %Y', time.localtime(g['due'])).lstrip('0')}"
                if g["week_quota"] > 0 and cyc != "weekly":
                    note += "  ·  ✓ week met" if g["week_met"] else (
                        f"  ·  week: {_fmt(g['week_added'], cur, short=True)}/{_fmt(g['week_quota'], cur, short=True)}"
                    )
                if g["account_name"]:
                    note += f"  ·  tracks {g['account_name']}"

                # Steady pace for recurring plans, remaining pace for target-date plans
                if cyc == "weekly":
                    pd, pw, pm = g["target"] / 7.0, g["target"], g["target"] * (30.4375 / 7.0)
                elif cyc == "monthly":
                    pd, pw, pm = g["target"] / 30.4375, (g["target"] / 30.4375) * 7.0, g["target"]
                else:
                    pd, pw, pm = g["per_day"], g["per_week"], g["per_month"]
                sub_note = (
                    f"Need: {_fmt(pd, cur, short=True)}/day  ·  "
                    f"{_fmt(pw, cur, short=True)}/wk  ·  "
                    f"{_fmt(pm, cur, short=True)}/mo"
                )

            rows.append({
                "title": f"{g['name']}  ·  {kind_lbl}" + (f" ({cyc_lbl})" if cyc != "target" else ""),
                "dot": dot_col,
                "right": f"{_fmt(g['saved_now'], cur, short=True)} of {_fmt(g['target'], cur, short=True)}",
                "pct": g["pct"],
                "color": C["good"] if g["done"] else (dot_col if is_inc else _flow_colors()[0]),
                "striped": not is_inc,
                "inside": f"{g['pct'] * 100:.0f}%",
                "note": note,
                "note_bad": bool(g.get("overdue") and not g["done"]),
                "sub_note": sub_note,
                "sub_color": C["good"] if g["done"] else C["text"],
                "data": g,
                "tip": (
                    f"{g['name']} ({kind_lbl} · {cyc_lbl})\n"
                    f"Progress: {_fmt(g['saved_now'], cur)} of {_fmt(g['target'], cur)} ({g['pct'] * 100:.0f}%)\n"
                    f"{sub_note}\n"
                    "Click to log a deposit/earnings or edit this plan."
                ),
            })
        self.goal_list.set_rows(rows)

    def _draw_categories(self, ngn):
        f = self.fin
        s0, s1, label = f.period(self.cat_period.current)
        rs = [r for r in ngn if r["ts"] >= s0 and (not s1 or r["ts"] < s1) and r["direction"] == "out" and not r["own"]]
        cats: dict[str, float] = {}
        people: dict[str, float] = {}
        for r in rs:
            cats[r["category"]] = cats.get(r["category"], 0) + r["amount"]
            if r["party"]:
                people[r["party"]] = people.get(r["party"], 0) + r["amount"]
        ranked = sorted(cats.items(), key=lambda x: -x[1])
        items = [(c, v, f.CAT_COLORS.get(c, "#9ca3af")) for c, v in ranked[:5]]
        if len(ranked) > 5:                                  # the long tail is one grey slice, never more colours
            items.append((f"{len(ranked) - 5} more", sum(v for _, v in ranked[5:]), "#9ca3af"))
        self.donut.set_items(items, f"No spending {label}.")
        top = sorted(people.items(), key=lambda x: -x[1])[:4]
        self.people.setText("Paid most:  " + ",  ".join(f"{p} {_fmt(v, short=True)}" for p, v in top) if top else "")
        self.people.setVisible(bool(top))

    def _draw_subs(self, subs):
        f = self.fin
        ui.clear_layout(self.sub_v)
        hh = QHBoxLayout()
        hh.addWidget(text("Subscriptions", "heading"))
        hh.addStretch()
        monthly = sum((x["amount"] or 0) * {"weekly": 4.33, "monthly": 1, "yearly": 1 / 12}.get(x["cycle"], 1)
                      for x in subs if x["currency"] == "NGN")
        if monthly:
            lab = text(f"≈ {_fmt(monthly, short=True)}/mo", "faint")
            lab.setToolTip("Naira subscriptions only, averaged to a month")
            hh.addWidget(lab)
        hh.addWidget(ui.button("Add", "ghost", self._add_sub, ico="plus"))
        self.sub_v.addLayout(hh)
        self.sub_v.addSpacing(2)
        if not subs:
            self.sub_v.addWidget(text("None found yet. Receipts and renewal emails add them here, and so do "
                                      "payments that repeat every month.", "faint", wrap=True))
        for x in subs:
            self.sub_v.addWidget(SubRow(x, self._edit_sub))

    # ---------------------------------------------------------------- transactions
    def _refilter(self):
        """A filter changed: start from the first page again and redraw the list (no database read)."""
        self._limit = PAGE_ROWS
        self._draw_transactions()

    def _show_more(self):
        self._limit += PAGE_ROWS
        self._draw_transactions()

    def _filtered(self) -> list[dict]:
        f = self.fin
        kind, q = self.dir.current, self.search.text().strip().lower()
        acc, when = self.acc_pick.currentData() or "", self.when_pick.currentData()
        since = until = 0.0
        if when == "month":
            since = f.period("this month")[0]
        elif when == "last":
            since, until, _ = f.period("last month")
        elif when == "90":
            since = time.time() - 90 * 86400
        elif when == "year":
            since = dt.datetime(dt.date.today().year, 1, 1).timestamp()
        out = []
        for r in self._rows:
            if r["ts"] < since or (until and r["ts"] >= until) or (acc and r["account"] != acc):
                continue
            if kind == "own" and not r["own"]:
                continue
            if kind in ("in", "out") and (r["own"] or r["direction"] != kind):
                continue
            if q and q not in f"{r['party']} {r['narration']} {r['category']} {r['account_name']}".lower():
                continue
            out.append(r)
        return out

    def _draw_transactions(self):
        f = self.fin
        rows = self._listed = self._filtered()
        shown = rows[:self._limit]
        checked = 0.0
        try:
            import store
            checked = float(store.get_setting("fin_last_sync", "0") or 0)
        except Exception:
            pass
        if not self._syncing:
            self.status.setText(f"emails checked {_ago(checked)}" if checked else "emails not checked yet")
        ngn = [r for r in rows if r["currency"] == "NGN" and not r["own"]]
        t_in = sum(r["amount"] for r in ngn if r["direction"] == "in")
        t_out = sum(r["amount"] for r in ngn if r["direction"] == "out")
        net = t_in - t_out
        self.tx_sum.setText(
            f"<span style='color:{C['mute']}'>{_plural(len(rows), 'transaction')}</span>"
            f"&nbsp;&nbsp;·&nbsp;&nbsp;<span style='color:{C['mute']}'>In</span> "
            f"<b style='color:{tone('in')}'>+{_fmt(t_in)}</b>"
            f"&nbsp;&nbsp;·&nbsp;&nbsp;<span style='color:{C['mute']}'>Out</span> "
            f"<b style='color:{tone('out')}'>−{_fmt(t_out)}</b>"
            f"&nbsp;&nbsp;·&nbsp;&nbsp;<span style='color:{C['mute']}'>Net</span> "
            f"<b>{'+' if net >= 0 else '−'}{_fmt(abs(net))}</b>" if rows else "")
        self.tx_sum.setVisible(bool(rows))
        self.table.setVisible(bool(rows))
        self.tx_empty.setVisible(not rows)
        self.more_btn.setVisible(len(rows) > len(shown))
        self.more_btn.setText(f"Show {min(PAGE_ROWS, len(rows) - len(shown))} more  ·  {len(shown)} of {len(rows):,}")
        if not self._changed("tx", (repr(shown), dt.date.today())):
            return
        today = dt.date.today()
        out = []
        for r in shown:
            day = dt.date.fromtimestamp(r["ts"])
            k = "own" if r["own"] else r["direction"]
            clock = time.strftime("%H:%M", time.localtime(r["ts"]))
            title = r["party"] or r["narration"] or "Transaction"
            amount = {"in": "+", "out": "−", "own": ""}[k] + _fmt(r["amount"], r["currency"])
            date = "Today" if day == today else "Yesterday" if day == today - dt.timedelta(1) else \
                f"{day.day} {day.strftime('%b')}" + (f" {day.year}" if day.year != today.year else "")
            out.append({"title": title, "cat": "Between your accounts" if r["own"] else r["category"],
                        "dot": tone("own") if r["own"] else f.CAT_COLORS.get(r["category"], "#9ca3af"),
                        "date": date, "time": clock, "account": r["account_name"], "kind": k, "amount": amount,
                        "tip": f"{title}\n{amount}  ·  {day.strftime('%A')} {day.day} {day.strftime('%B %Y')}, {clock}"
                               f"  ·  {r['account_name']}" + (f"\n{r['narration']}" if r["narration"] else ""),
                        "data": r})
        self.table.set_rows(out)

    def _export(self):
        if not self._listed:
            return ui.toast(self, "Nothing to save: no transactions are listed")
        import csv
        from PyQt6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(self, "Save transactions", str(
            Path.home() / f"transactions-{dt.date.today().isoformat()}.csv"), "Spreadsheet (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["Date", "Time", "Account", "Type", "Who / where", "Category", "Amount", "Currency", "Details"])
            for r in self._listed:
                lt = time.localtime(r["ts"])
                w.writerow([time.strftime("%Y-%m-%d", lt), time.strftime("%H:%M", lt), r["account_name"],
                            "To yourself" if r["own"] else "Money in" if r["direction"] == "in" else "Money out",
                            r["party"], r["category"], r["amount"] if r["direction"] == "in" else -r["amount"],
                            r["currency"], r["narration"]])
        ui.toast(self, f"Saved {_plural(len(self._listed), 'transaction')} to {Path(path).name}")

    # ---------------------------------------------------------------- actions
    def _sync(self, since: float | None = None):
        if self._syncing:
            return
        self._syncing = True
        self.sync_btn.setEnabled(False)
        self.sync_btn.setText("Checking…")
        self._progress = ""
        self.status.setText("reading older bank emails, this can take a minute…" if since else "reading your bank emails…")
        self._progress_timer.start()

        def done(res):
            self._syncing = False
            self._progress_timer.stop()
            self.sync_btn.setEnabled(True)
            self.sync_btn.setText("Check emails")
            if isinstance(res, list):
                ui.toast(self, f"{_plural(len(res), 'new transaction')} found" if res else "You're up to date")
            else:
                ui.toast(self, f"Couldn't check your emails: {res}")
            if since:          # show the older months that were just read, not only the last 90 days
                i = self.when_pick.findData("year" if since >= dt.datetime(dt.date.today().year, 1, 1).timestamp() else "all")
                self.when_pick.setCurrentIndex(i)
            self.refresh(True)

        def note(msg: str):          # called from the worker thread; the timer shows it
            self._progress = msg

        run_bg(lambda: self.fin.sync(days=7, since=since, progress=note), done)

    # ---- where the money emails come from
    def _sources(self):
        """Mailboxes Delilah reads, what she already recognises, and senders you add yourself."""
        f = self.fin
        while True:
            d = ui.Sheet(self, "Where Delilah looks", "Money emails are found by who sent them. Add a sender she "
                         "doesn't know yet and she'll read its emails too. Gmail is only read, never changed.",
                         ico="mail", confirm="Add sender", cancel="Close", width=520, scroll=520)
            d.add_group("Mailboxes")
            try:
                boxes = f.mailboxes()
            except Exception:
                boxes = []
            d.add_note("  ·  ".join(b["email"] for b in boxes) if boxes else "No Google account with Mail is connected yet.")
            open_google_sheet = []
            add_box = ui.button("Connect / manage Google accounts", "ghost",
                                lambda: (open_google_sheet.append(True), d.reject()), ico="plus")
            row = QHBoxLayout()
            row.addWidget(add_box)
            row.addStretch()
            d.form.addLayout(row)
            d.form.addWidget(text("Connect your Gmail account (App Password or OAuth) and Delilah reads finance "
                                  "emails from the next check. Read-only, Gmail accounts only.", "sheethint", wrap=True))
            d.add_group("Already recognised")
            names = sorted({v[1] for v in f.BANKS.values()})
            d.add_note(f"{len(names)} banks and wallets ({', '.join(names[:8])}…), Bamboo deposits, withdrawals and "
                       "share orders, and Paystack card receipts.")
            mine = f.sources()
            d.add_group("Your own senders")
            removed = []
            if not mine:
                d.add_note("None yet.")
            for src in mine:
                r = QHBoxLayout()
                r.setSpacing(8)
                col = QVBoxLayout()
                col.setSpacing(1)
                col.addWidget(text(src["name"], "body"))
                col.addWidget(text(src["sender"] + (f"  ·  subject has: {src['words']}" if src["words"] else ""), "sheethint"))
                r.addLayout(col, 1)
                r.addWidget(IconButton("trash", "Stop reading this sender (what's already recorded stays)",
                                       lambda _=False, x=src: (removed.append(x["sender"]), d.reject()), size=30))
                d.form.addLayout(r)
            d.add_group("Add a sender")
            d.add_text("sender", "Who sends the emails", "alerts@mybank.com or mybank.com",
                       hint="Open one of the emails and copy the address it came from.", required="Who sends them?")
            d.add_text("name", "Account name", "e.g. Risevest", hint="Its transactions go under this account.",
                       required="Give it a name.")
            d.add_text("words", "Only when the subject has", "e.g. receipt, payment, withdrawal",
                       hint="Leave empty to read every email from this sender that mentions an amount.")
            d.fit()
            vals = d.ask()
            if open_google_sheet:
                from hub_pages.common import open_google_connect_sheet
                open_google_connect_sheet(self, lambda: self.refresh(True))
                return
            if removed:
                f.delete_source(removed[0])
                ui.toast(self, "Removed. Transactions already recorded stay.")
                continue
            if vals is None:
                return
            err = f.add_source(vals["sender"], vals["name"], vals.get("words") or "")
            if err:
                ui.toast(self, err)
                continue
            ui.toast(self, f"Added {vals['name'].strip()}. Reading its emails since 1 January…")
            self._sync(since=dt.datetime(dt.date.today().year, 1, 1).timestamp())
            return

    def _plan_budget(self):
        from hub_pages.budget_plan import BudgetPlanner
        if BudgetPlanner(self, self.fin).ask():
            ui.toast(self, "Budget in place for the month")
            self.refresh(True)

    def _add_budget(self):
        self._budget_form(None)

    def _edit_budget(self, b: dict):
        self._budget_form(b)

    def _budget_form(self, b: dict | None):
        f = self.fin
        have = {x["category"] for x in f.budgets()}
        free = [c for c in f.BUDGET_CATEGORIES if c not in have]
        if not b and not free:
            return ui.toast(self, "Every category already has a budget")
        l0, l1, _ = f.period("last month")
        last = dict(f.totals(l0, l1)["by_category"])
        this = dict(f.totals(f.period("this month")[0])["by_category"])

        def about(cat):
            return (f"Last month you spent {f.fmt(last.get(cat, 0))} on this; {f.fmt(this.get(cat, 0))} so far "
                    "this month.")

        d = Sheet(self, b["category"] if b else "Add a budget",
                  "A monthly limit for one kind of spending. Delilah shows what's left and warns when you're "
                  "running ahead of the month.", icon="wallet", kind="in",
                  confirm="Save" if b else "Add budget", extra="Remove" if b else "")
        cb = None
        if not b:
            cb = d.add_combo("category", "Category", [(c, c) for c in free], hint=about(free[0]))
            cb.currentIndexChanged.connect(lambda _: d._hint(cb.hint, about(cb.currentData())))
        d.add_amount("amount", "Monthly limit", b["amount"] if b else None, optional=False,
                     hint=about(b["category"]) if b else "")
        v = d.ask()
        if v is None:
            return
        cat = b["category"] if b else v["category"]
        if v["_extra"]:
            f.delete_budget(cat)
            ui.toast(self, f"{cat} budget removed")
        else:
            f.set_budget(cat, v["amount"])
            ui.toast(self, f"{cat} budget set to {f.fmt(v['amount'])} a month")
        self.refresh(True)

    def _add_goal(self):
        self._goal_form(None)

    def _edit_goal(self, g: dict):
        self._goal_form(g)

    def _goal_form(self, g: dict | None):
        f = self.fin
        g = g or {}
        editing = bool(g.get("id"))
        d = Sheet(
            self,
            g["name"] if editing else "New saving plan or financial goal",
            "Delilah works out exactly how much you need to make per day, per week, and per month, and reminds you "
            "each week whether you've met your goal.",
            icon="wallet",
            kind="in",
            confirm="Save" if editing else "Add plan / goal",
            extra="Remove" if editing else "",
            width=510,
            scroll=560,
        )
        kind_seg = d.add_choice(
            "kind",
            "Type",
            [("saving", "Saving plan"), ("income", "Financial / earning goal")],
            g.get("kind") or "saving",
            hint="Saving plan = putting money aside. Financial goal = target income you want to make (auto-tracks incoming bank alerts).",
        )
        cyc_seg = d.add_choice(
            "cycle",
            "Schedule",
            [("target", "By a target date"), ("monthly", "Every month"), ("weekly", "Every week")],
            g.get("cycle") or "target",
        )
        name_e = d.add_text(
            "name",
            "Name",
            "e.g. Emergency fund, House rent, New laptop, Monthly revenue",
            g.get("name", ""),
            required="Give it a name",
        )
        tgt_e = d.add_amount(
            "target",
            "Target amount",
            g.get("target"),
            g.get("currency") or "NGN",
            currencies=[("NGN", "₦ Naira"), ("USD", "$ Dollars")],
            optional=False,
        )
        sav_e = d.add_amount(
            "saved",
            "Saved / earned before now",
            g.get("saved") or None,
            g.get("currency") or "NGN",
            hint="Starting progress already put aside (leave empty if starting fresh).",
        )
        add_e = None
        if editing and not g.get("account"):
            add_e = d.add_amount(
                "add",
                "Log deposit / earnings for this week",
                None,
                g.get("currency") or "NGN",
                placeholder="e.g. 25,000",
                hint="Counts toward this week's financial goal progress.",
            )
        due_e = d.add_date(
            "due",
            "Target date (for target-date plans)",
            g.get("due"),
            placeholder="e.g. 31 Dec, or 30 Jun 2027",
        )

        # Quick date chips (+1m, +3m, +6m, End of year) for target-date plans
        presets_w = QWidget()
        ph = QHBoxLayout(presets_w)
        ph.setContentsMargins(0, 0, 0, 0)
        ph.setSpacing(6)
        today = dt.date.today()
        preset_dates = [
            ("+1 month", today + dt.timedelta(days=30)),
            ("+3 months", today + dt.timedelta(days=90)),
            ("+6 months", today + dt.timedelta(days=180)),
            ("End of year", dt.date(today.year, 12, 31) if (dt.date(today.year, 12, 31) - today).days >= 7 else dt.date(today.year + 1, 12, 31)),
        ]
        for plbl, pdate in preset_dates:
            b = ui.button(plbl, "ghost", lambda _=False, pd=pdate: due_e.setText(f"{pd.day} {pd.strftime('%b %Y')}"))
            ph.addWidget(b)
        ph.addStretch()
        d.form.addWidget(presets_w)

        # Live required earnings preview box (per day / per week / per month)
        calc_box = QFrame()
        calc_box.setStyleSheet(
            f"QFrame {{ background: {ui.rgba(C['accent'], 0.10)}; border: 1px solid {ui.rgba(C['accent'], 0.32)}; "
            f"border-radius: 10px; }}"
        )
        cv = QVBoxLayout(calc_box)
        cv.setContentsMargins(12, 10, 12, 10)
        cv.setSpacing(3)
        calc_head = text("What you need to make for this goal", "micro")
        calc_vals = QLabel("Enter a target amount above to calculate your daily, weekly, and monthly pace.")
        calc_vals.setWordWrap(True)
        calc_vals.setTextFormat(Qt.TextFormat.RichText)
        calc_vals.setStyleSheet(f"font-size: 13px; color: {C['text']}; background: transparent; border: none;")
        cv.addWidget(calc_head)
        cv.addWidget(calc_vals)
        d.form.addWidget(calc_box)

        d.add_combo(
            "account",
            "Link to an account",
            [("", "No linked account (manual or all incoming bank alerts)")] + [
                (a["key"], f"{a['name']} ({f.fmt(a['current'], a['currency']) if a['current'] is not None else 'no balance yet'})")
                for a in f.accounts()
            ],
            g.get("account", ""),
            hint="For saving plans, its balance counts as saved. For earning goals, only income into this account is counted.",
            optional=True,
        )

        def _update_calc(*_):
            cyc = cyc_seg.current
            is_target = cyc == "target"
            due_e.setEnabled(is_target)
            presets_w.setVisible(is_target)
            cur = d._get["target_currency"]()
            tgt = f.parse_amount(tgt_e.text()) if tgt_e.text().strip() else None
            sav = (f.parse_amount(sav_e.text()) or 0.0) if sav_e.text().strip() else 0.0
            extra_add = (f.parse_amount(add_e.text()) or 0.0) if (add_e and add_e.text().strip()) else 0.0
            due_ts = _parse_due(due_e.text()) if is_target else None
            if not tgt or tgt <= 0:
                calc_vals.setText("Enter a target amount above to calculate your daily, weekly, and monthly pace.")
                return
            pace = f.goal_pace_preview(tgt, (sav + extra_add) if is_target else 0.0, due_ts, cyc)
            horizon_note = ""
            if is_target and pace["assumed_horizon"]:
                horizon_note = f"<br><span style='color:{C['mute']}; font-size:11.5px;'>No date picked yet — calculated over 30 days. Pick a target date above to adjust.</span>"
            elif is_target and due_ts and pace["days_left"] > 0:
                horizon_note = f"<br><span style='color:{C['mute']}; font-size:11.5px;'>Over {int(round(pace['days_left']))} days remaining.</span>"
            calc_vals.setText(
                f"<b>{f.fmt(pace['per_day'], cur)}</b> / day &nbsp;·&nbsp; "
                f"<b>{f.fmt(pace['per_week'], cur)}</b> / week &nbsp;·&nbsp; "
                f"<b>{f.fmt(pace['per_month'], cur)}</b> / month"
                + horizon_note
            )

        for sig in (tgt_e.textChanged, sav_e.textChanged, due_e.textChanged, kind_seg.changed, cyc_seg.changed):
            sig.connect(_update_calc)
        if add_e is not None:
            add_e.textChanged.connect(_update_calc)
        _update_calc()
        d.fit()

        v = d.ask()
        if v is None:
            return
        if v["_extra"]:
            if Sheet.confirm(self, f"Remove {g['name']}?", "The plan/goal is removed. Your money and accounts aren't "
                                                           "touched.", "Remove"):
                f.delete_goal(g["id"])
                self._ping_daemon_money()
                ui.toast(self, f"{g['name']} removed")
                self.refresh(True)
            return
        base_saved = v["saved"] or 0.0
        due_val = v["due"] if v["cycle"] == "target" else None
        gid = f.save_goal(
            v["name"], v["target"], base_saved, due_val, v["account"], v["target_currency"],
            goal_id=g.get("id"), kind=v["kind"], cycle=v["cycle"],
        )
        if v.get("add"):
            f.add_to_goal(gid, v["add"], note="hub")
        self._ping_daemon_money()
        ep_now = f.earnings_plan()
        ui.toast(
            self,
            f"{v['name']} saved  ·  Total target: {f.fmt(ep_now['need_day'], short=True)}/day · "
            f"{f.fmt(ep_now['need_week'], short=True)}/wk · {f.fmt(ep_now['need_month'], short=True)}/mo",
        )
        self.refresh(True)

    def _edit_account(self, a: dict):
        cur = a["currency"]
        d = Sheet(self, a["name"], "Say what's in it right now. Bank alerts move the balance from there, so you "
                                   "only need to do this once.", icon="bank")
        d.add_amount("bal", "Balance right now", a["current"], cur, optional=a["current"] is not None)
        d.add_amount("low", "Warn me when it drops below", a.get("low_alert") or None, cur,
                     placeholder="e.g. 10,000", hint="Delilah tells you when the balance falls under this.")
        v = d.ask()
        if v is None:
            return
        if v["bal"] is not None and v["bal"] != a["current"]:
            self.fin.set_balance(a["key"], v["bal"])
        import store
        with store.db() as con:
            con.execute("UPDATE fin_accounts SET low_alert=? WHERE key=?", (v["low"] or 0, a["key"]))
        ui.toast(self, f"{a['name']} updated")
        self.refresh(True)

    def _add_account(self):
        d = Sheet(self, "Add an account", "For money Delilah can't see in your emails: another bank, cash, a "
                                          "savings app.", icon="bank", confirm="Add account")
        d.add_text("name", "Name", "e.g. GTBank, Cash, Piggyvest", required="Give the account a name")
        d.add_amount("bal", "Balance right now", currencies=[("NGN", "₦ Naira"), ("USD", "$ Dollars")])
        v = d.ask()
        if v is None:
            return
        self.fin.set_balance(v["name"], v["bal"] or 0.0, v["bal_currency"])
        self._accs_loaded = False
        ui.toast(self, f"{v['name']} added")
        self.refresh(True)

    def _tx_menu(self, r: dict):
        f = self.fin
        m = QMenu(self)
        sub = m.addMenu("Category")
        for c in f.CATEGORIES:
            a = sub.addAction(("✓ " if c == r["category"] else "    ") + c)
            a.triggered.connect(lambda _=False, cc=c: (f.set_category(r["id"], cc), self.refresh(True)))
        if r["own"]:
            m.addAction("Count it as spending again", lambda: (f.set_category(
                r["id"], f.categorise(r["direction"], "", r["narration"])), self.refresh(True)))
        else:
            m.addAction("It's a transfer to myself (not spending)",
                        lambda: (f.set_category(r["id"], "Own accounts"), self.refresh(True)))
        m.addSeparator()
        m.addAction("Copy details", lambda: (QGuiApplication.clipboard().setText(
            f"{r['party'] or r['narration'] or 'Transaction'}  {'+' if r['direction'] == 'in' else '-'}"
            f"{f.fmt(r['amount'], r['currency'])}  {time.strftime('%d %b %Y %H:%M', time.localtime(r['ts']))}  "
            f"{r['account_name']}" + (f"  {r['narration']}" if r["narration"] else "")),
            ui.toast(self, "Copied")))
        m.addSeparator()
        m.addAction("Delete this transaction", lambda: self._del_tx(r))
        m.exec(self.cursor().pos())

    def _del_tx(self, r: dict):
        if Sheet.confirm(self, "Delete this transaction?",
                         f"{r['party'] or r['narration'] or 'Transaction'}, {self.fin.fmt(r['amount'], r['currency'])}. "
                         "It comes out of your totals and the account balance.", "Delete"):
            self.fin.delete_transaction(r["id"])
            self.refresh(True)

    def _sub_form(self, s=None):
        s = s or {}
        editing = bool(s.get("id"))
        d = Sheet(self, f"Edit {s['name']}" if editing else "Add a subscription",
                  "Delilah reminds you before it's due and counts it in your monthly total.",
                  icon="repeat", kind="pending", confirm="Save" if editing else "Add subscription",
                  extra="Remove" if editing else "")
        d.add_text("name", "Name", "e.g. Netflix", s.get("name", ""), required="Give it a name")
        d.add_amount("amount", "Amount", s.get("amount"), s.get("currency") or "NGN",
                     currencies=[("NGN", "₦ Naira"), ("USD", "$ Dollars")], placeholder="e.g. 4,400")
        d.add_choice("cycle", "How often", [("weekly", "Weekly"), ("monthly", "Monthly"), ("yearly", "Yearly")],
                     s.get("cycle", "monthly"))
        d.add_date("due", "Next due date", s.get("next_due"))
        v = d.ask()
        if v is None:
            return
        if v["_extra"]:
            return self._del_sub(s)
        self.fin.save_subscription(v["name"], v["amount"], v["amount_currency"], v["cycle"], v["due"], source="you",
                                   sub_id=s.get("id"))
        ui.toast(self, f"{v['name']} saved")
        self.refresh(True)

    def _add_sub(self):
        self._sub_form()

    def _edit_sub(self, s):
        self._sub_form(s)

    def _del_sub(self, s):
        if Sheet.confirm(self, f"Remove {s['name']}?", "Delilah won't remind you about it, and emails won't add it "
                                                       "back.", "Remove"):
            self.fin.delete_subscription(s["id"])
            ui.toast(self, f"{s['name']} removed")
            self.refresh(True)
