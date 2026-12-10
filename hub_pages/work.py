"""Delilah Hub: WorkPage — what you actually spent your computer time on."""
import datetime as dt

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QMenu, QSizePolicy, QToolTip, QVBoxLayout, QWidget

import activity as act
import store
import ui_kit as ui
from ui_kit import C, Chip, EmptyState, Row, Section, Segmented, text

from hub_pages.common import Page


def _fmt(sec: float) -> str:
    m = int(round(sec / 60.0))
    if m <= 0:
        return "0m"
    if m < 60:
        return f"{m}m"
    h, rem = divmod(m, 60)
    return f"{h}h {rem}m" if rem else f"{h}h"


def _box(title: str, right: QWidget | None = None):
    f = QFrame()
    f.setObjectName("panel")
    v = QVBoxLayout(f)
    v.setContentsMargins(18, 14, 18, 14)
    v.setSpacing(10)
    h = QHBoxLayout()
    h.addWidget(text(title, "heading"))
    h.addStretch()
    if right is not None:
        h.addWidget(right)
    v.addLayout(h)
    return f, v


class SplitBar(QWidget):
    """Productive / in between / leisure as one rounded bar with a legend underneath."""

    def __init__(self):
        super().__init__()
        self.parts: dict[str, float] = {}
        self.setFixedHeight(46)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_parts(self, parts: dict[str, float]):
        self.parts = parts
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        total = sum(self.parts.values())
        w = float(self.width())
        track = QRectF(0, 2, w, 12)
        clip = QPainterPath()
        clip.addRoundedRect(track, 6, 6)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 18))
        p.drawPath(clip)
        if total <= 0:
            return
        p.setClipPath(clip)
        x = 0.0
        for g in act.GROUPS:
            s = self.parts.get(g, 0.0)
            if s <= 0:
                continue
            seg = w * s / total
            p.setBrush(QColor(act.GROUPS[g][1]))
            p.drawRect(QRectF(x, 2, seg + 0.5, 12))
            x += seg
        p.setClipping(False)
        f = QFont(self.font())
        f.setPixelSize(12)
        p.setFont(f)
        x = 0.0
        for g, (name, col) in act.GROUPS.items():
            s = self.parts.get(g, 0.0)
            label = f"{name}  {_fmt(s)} · {round(100 * s / total)}%"
            p.setBrush(QColor(col))
            p.drawEllipse(QRectF(x, 28, 8, 8))
            p.setPen(QColor(C["text"]))
            tw = p.fontMetrics().horizontalAdvance(label)
            p.drawText(QRectF(x + 13, 22, tw + 4, 20), Qt.AlignmentFlag.AlignVCenter, label)
            p.setPen(Qt.PenStyle.NoPen)
            x += tw + 32


class ActivityBars(QWidget):
    """One row per activity: icon dot, name, a bar in its colour, the time. Hover shows what it was."""

    def __init__(self):
        super().__init__()
        self.rows: list[tuple[str, float, str]] = []      # (activity, seconds, tooltip)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_rows(self, rows):
        self.rows = rows
        self.setFixedHeight(max(40, len(rows) * 30 + 4))
        self.update()

    def mouseMoveEvent(self, e):
        i = int(e.position().y() // 30)
        if 0 <= i < len(self.rows) and self.rows[i][2]:
            QToolTip.showText(e.globalPosition().toPoint(), self.rows[i][2], self)
        else:
            QToolTip.hideText()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        f = QFont(self.font())
        f.setPixelSize(13)
        p.setFont(f)
        if not self.rows:
            p.setPen(QColor(C["mute"]))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Nothing tracked for this period yet.")
            return
        lw, rw = 176.0, 70.0
        bw = max(40.0, self.width() - lw - rw - 12)
        top = max(s for _, s, _ in self.rows) or 1
        total = sum(s for _, s, _ in self.rows) or 1
        y = 2.0
        for name, s, _ in self.rows:
            col = QColor(act.info(name)[0])
            ico = ui.icon(act.info(name)[1], act.info(name)[0], 16)
            ico.paint(p, 0, int(y + 4), 16, 16)
            p.setPen(QColor(C["text"]))
            p.drawText(QRectF(24, y, lw - 30, 24), Qt.AlignmentFlag.AlignVCenter, name)
            track = QRectF(lw, y + 8, bw, 8)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 16))
            p.drawRoundedRect(track, 4, 4)
            p.setBrush(col)
            p.drawRoundedRect(QRectF(lw, y + 8, max(6.0, bw * s / top), 8), 4, 4)
            p.setPen(QColor(C["text"]))
            p.drawText(QRectF(lw + bw + 8, y, rw - 8, 24), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       _fmt(s))
            p.setPen(QColor(C["mute"]))
            pct = f"{round(100 * s / total)}%"
            p.drawText(QRectF(lw - 46, y, 40, 24), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, pct)
            y += 30


class HourTimeline(QWidget):
    """Your day hour by hour: each hour is a column stacked by what you did in it."""

    def __init__(self):
        super().__init__()
        self.hours: dict[int, list[tuple[str, float]]] = {}
        self.setMouseTracking(True)
        self.setFixedHeight(150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._span = (8, 22)

    def set_hours(self, hours):
        self.hours = hours
        if hours:
            lo, hi = min(hours), max(hours)
            lo, hi = min(lo, 9), max(hi, lo + 8)
            self._span = (lo, min(23, hi))
        self.update()

    def _geom(self):
        lo, hi = self._span
        n = hi - lo + 1
        slot = (self.width() - 8) / max(1, n)
        return lo, hi, n, slot

    def mouseMoveEvent(self, e):
        lo, hi, n, slot = self._geom()
        h = lo + int((e.position().x() - 4) // slot)
        rows = self.hours.get(h)
        if rows:
            tip = f"<b>{h:02d}:00 – {h + 1:02d}:00</b><br>" + "<br>".join(f"{a}: {_fmt(s)}" for a, s in rows[:5])
            QToolTip.showText(e.globalPosition().toPoint(), tip, self)
        else:
            QToolTip.hideText()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        lo, hi, n, slot = self._geom()
        base, top_h = self.height() - 24.0, self.height() - 36.0
        f = QFont(self.font())
        f.setPixelSize(11)
        p.setFont(f)
        bw = min(26.0, slot * 0.66)
        now_h = dt.datetime.now().hour
        if not self.hours:
            p.setPen(QColor(C["mute"]))
            p.drawText(QRectF(0, 0, self.width(), base), Qt.AlignmentFlag.AlignCenter,
                       "Hour-by-hour fills in as you use the computer.")
        for i in range(n):
            h = lo + i
            cx = 4 + (i + 0.5) * slot
            x = cx - bw / 2
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 12))
            p.drawRoundedRect(QRectF(x, base - top_h, bw, top_h), 5, 5)
            rows = self.hours.get(h, [])
            if rows:
                clip = QPainterPath()
                used = min(3600.0, sum(s for _, s in rows))
                hh = max(3.0, top_h * used / 3600.0)
                clip.addRoundedRect(QRectF(x, base - hh, bw, hh), 5, 5)
                p.save()
                p.setClipPath(clip)
                y = base
                for a, s in sorted(rows, key=lambda r: act.group(r[0])):   # productive at the bottom
                    seg = hh * min(s, 3600.0) / max(used, 1.0)
                    p.setBrush(QColor(act.info(a)[0]))
                    p.drawRect(QRectF(x, y - seg, bw, seg + 0.5))
                    y -= seg
                p.restore()
            if h % 2 == 0 or n <= 12:
                p.setPen(QColor(C["text"] if h == now_h else C["mute"]))
                p.drawText(QRectF(cx - 20, base + 4, 40, 16), Qt.AlignmentFlag.AlignCenter, f"{h:02d}")


class WeekStack(QWidget):
    """Last 7 days: productive / in between / leisure stacked per day."""

    def __init__(self):
        super().__init__()
        self.days: list[tuple[str, dict[str, float]]] = []
        self.setFixedHeight(150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_days(self, days):
        self.days = days
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.days:
            return
        f = QFont(self.font())
        f.setPixelSize(11)
        p.setFont(f)
        n = len(self.days)
        slot = self.width() / n
        base, top_h = self.height() - 22.0, self.height() - 44.0
        peak = max(max(sum(g.values()) for _, g in self.days), 3600.0)
        bw = min(30.0, slot * 0.55)
        for i, (lbl, g) in enumerate(self.days):
            cx = (i + 0.5) * slot
            x = cx - bw / 2
            tot = sum(g.values())
            hh = top_h * tot / peak
            if tot > 0:
                clip = QPainterPath()
                clip.addRoundedRect(QRectF(x, base - hh, bw, hh), 6, 6)
                p.save()
                p.setClipPath(clip)
                y = base
                for key in act.GROUPS:
                    seg = hh * g.get(key, 0.0) / tot
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(act.GROUPS[key][1]))
                    p.drawRect(QRectF(x, y - seg, bw, seg + 0.5))
                    y -= seg
                p.restore()
                p.setPen(QColor(C["text"] if i == n - 1 else C["mute"]))
                p.drawText(QRectF(cx - 30, base - hh - 18, 60, 16), Qt.AlignmentFlag.AlignCenter,
                           f"{tot / 3600:.1f}h")
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, 16))
                p.drawRoundedRect(QRectF(x, base - 3, bw, 3), 1.5, 1.5)
            p.setPen(QColor(C["text"] if i == n - 1 else C["mute"]))
            p.drawText(QRectF(cx - 30, base + 4, 60, 16), Qt.AlignmentFlag.AlignCenter, lbl)


class WorkPage(Page):
    title = "Work Analytics"
    subtitle = "What you spent your computer time on — worked out from the window, the site and what's playing."

    def __init__(self):
        super().__init__()
        kpi = ui.FlowGrid(min_col=165, spacing=12)
        self.c_today = ui.GradientHeroCard("Today", "0m", "Active time today", 0.0, "violet", "timer")
        self.c_prod = ui.GradientHeroCard("Productive", "0%", "of today", 0.0, "emerald", "spark")
        self.c_top = ui.GradientHeroCard("Most time on", "—", "Today", 0.0, "rose", "overview")
        self.c_week = ui.GradientHeroCard("Last 7 days", "0m", "Weekly total", 0.0, "sky", "calendar")
        for c in (self.c_today, self.c_prod, self.c_top, self.c_week):
            kpi.add(c)
        self.body.addWidget(kpi)

        self.period = Segmented([("today", "Today"), ("yesterday", "Yesterday"), ("week", "7 days")], "today")
        self.period.changed.connect(lambda _: self.refresh(force=True))
        box, v = _box("What you spent time on", self.period)
        self.split = SplitBar()
        v.addWidget(self.split)
        self.bars = ActivityBars()
        v.addWidget(self.bars)
        self.body.addWidget(box)

        row = ui.AdaptiveBox(breakpoint=700, spacing=14)
        tbox, tv = _box("Your day, hour by hour")
        self.timeline = HourTimeline()
        tv.addWidget(self.timeline)
        row.box.addWidget(tbox, 3)
        wbox, wv = _box("Last 7 days")
        self.week = WeekStack()
        wv.addWidget(self.week)
        row.box.addWidget(wbox, 2)
        self.body.addWidget(row)

        self.list = QVBoxLayout()
        self.body.addLayout(self.list)
        self.body.addStretch()
        self._sig = None

    def _range(self):
        today = dt.date.today()
        k = self.period.current
        if k == "yesterday":
            d = (today - dt.timedelta(days=1)).isoformat()
            return d, d
        if k == "week":
            return (today - dt.timedelta(days=6)).isoformat(), today.isoformat()
        return today.isoformat(), today.isoformat()

    def refresh(self, force=False):
        today = dt.date.today()
        days = [today - dt.timedelta(days=o) for o in range(6, -1, -1)]
        d0, d1 = self._range()
        try:
            with store.db() as con:
                per_day = con.execute(
                    "SELECT day, COALESCE(activity,'Other') a, SUM(seconds) s FROM work_log "
                    "WHERE day >= ? GROUP BY day, a", (days[0].isoformat(),)).fetchall()
                items = [dict(r) for r in con.execute(
                    "SELECT app, label, COALESCE(activity,'Other') activity, SUM(seconds) seconds FROM work_log "
                    "WHERE day BETWEEN ? AND ? GROUP BY app, label ORDER BY seconds DESC LIMIT 40", (d0, d1))]
            hours = act.hourly(today.isoformat() if self.period.current != "yesterday" else d0)
        except Exception:
            per_day, items, hours = [], [], {}

        sig = (d0, tuple((r["day"], r["a"], round(r["s"])) for r in per_day),
               tuple((r["label"], r["activity"], round(r["seconds"])) for r in items))
        if sig == self._sig and not force:
            return
        self._sig = sig

        by_day = {d.isoformat(): {} for d in days}
        for r in per_day:
            if r["day"] in by_day:
                by_day[r["day"]][r["a"]] = by_day[r["day"]].get(r["a"], 0.0) + float(r["s"])
        today_acts = sorted(by_day[today.isoformat()].items(), key=lambda x: -x[1])
        today_total = sum(s for _, s in today_acts)
        tg = act.groups(today_acts)
        week_total = sum(sum(v.values()) for v in by_day.values())

        self.c_today.set_data(_fmt(today_total), "Active at the keyboard or watching",
                              min(1.0, today_total / (8 * 3600.0)), "Live")
        prod = round(100 * tg["productive"] / today_total) if today_total else 0
        self.c_prod.set_data(f"{prod}%", f"{_fmt(tg['productive'])} productive · {_fmt(tg['leisure'])} leisure",
                             prod / 100.0)
        if today_acts:
            a, s = today_acts[0]
            self.c_top.set_data(a, f"{_fmt(s)} today", s / max(1.0, today_total))
        else:
            self.c_top.set_data("—", "Nothing yet today", 0.0)
        self.c_week.set_data(_fmt(week_total), f"About {_fmt(week_total / 7)} a day", min(1.0, week_total / (40 * 3600.0)))

        # breakdown for the chosen period
        totals: dict[str, float] = {}
        tops: dict[str, list] = {}
        for r in items:
            totals[r["activity"]] = totals.get(r["activity"], 0.0) + float(r["seconds"])
            tops.setdefault(r["activity"], []).append(r)
        if self.period.current == "week":                       # items list is capped; use full totals
            totals = dict(act.breakdown(d0, d1))
        rows = sorted(totals.items(), key=lambda x: -x[1])
        self.split.set_parts(act.groups(rows))
        self.bars.set_rows([
            (a, s, "<br>".join(f"{self._short(r['label'])} — {_fmt(r['seconds'])}" for r in tops.get(a, [])[:4]))
            for a, s in rows if s >= 60])

        self.timeline.set_hours(hours)
        self.week.set_days([("Today" if d == today else d.strftime("%a"), act.groups(list(by_day[d.isoformat()].items())))
                            for d in days])

        ui.clear_layout(self.list)
        if not items:
            self.list.addWidget(EmptyState(
                "overview", "Nothing tracked for this period yet",
                "Delilah looks at the window you're using every 15 seconds while you're at the computer.",
            ))
            return
        sec = Section("Windows and pages", len(items), right=text("Click one to change what it counts as", "faint"))
        denom = max(1.0, sum(totals.values()))
        for r in items[:25]:
            a = r["activity"]
            col, ico, _ = act.info(a)
            chip = Chip(a, col)
            row = Row(
                self._short(r["label"]),
                f"{act.pretty_app(r['app'])} · {round(100.0 * float(r['seconds']) / denom)}%",
                leading=ui.icon_label(ico, col, 16),
                trailing=[chip, text(_fmt(float(r["seconds"])), "strong")],
                data=r,
            )
            row.setCursor(Qt.CursorShape.PointingHandCursor)
            row.clicked.connect(self._menu)
            sec.add(row)
        self.list.addWidget(sec)

    @staticmethod
    def _short(label: str) -> str:
        app, sep, rest = label.partition(": ")
        if sep and rest and (" " not in app or act.is_browser(app) or act.is_editor(app)
                             or app.endswith(("Desktop", "Default")) or app.startswith("Webapp")):
            return rest
        return label

    def _menu(self, r: dict):
        m = QMenu(self)
        m.addSection("This counts as…")
        for a in act.ACTIVITIES:
            ac = m.addAction(ui.icon(act.info(a)[1], act.info(a)[0], 16), ("✓ " if a == r["activity"] else "") + a)
            ac.triggered.connect(lambda _=False, aa=a: self._set(r, aa, False))
        sub = m.addMenu(f"Everything in {act.pretty_app(r['app'])} counts as…")
        for a in act.ACTIVITIES:
            ac = sub.addAction(ui.icon(act.info(a)[1], act.info(a)[0], 16), a)
            ac.triggered.connect(lambda _=False, aa=a: self._set(r, aa, True))
        m.exec(self.cursor().pos())

    def _set(self, r, a, whole_app):
        act.set_label(r["label"], a, r["app"], whole_app)
        ui.toast(self, f"{'Everything in ' + act.pretty_app(r['app']) if whole_app else self._short(r['label'])} now counts as {a}")
        self.refresh(force=True)
