"""Delilah Hub: the Planner's calendar (week time-grid and month grid), painted as one widget.

Each item is a dict: start, end, title, plus optional all_day, color, kind, calendar, location.
Colour means something: tasks carry their priority colour, alarms and reminders their kind's colour,
and calendar events one steady colour per calendar.

Drag an item to move it: in the week it snaps to 15 minutes (keeping its length), in the month it changes
the day and keeps the time. A ghost shows where it will land and the new time; Esc cancels. The page saves
the move (event_moved); items that can't move (repeating events, tasks from other apps) say why (move_blocked)."""
import calendar as _cal
import datetime as dt

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PyQt6.QtWidgets import QApplication, QScrollArea, QToolTip, QWidget

from ui_kit import C
from hub_pages.kit import _f, qc

EVENT_COLORS = ("accent", "info", "good", "#c2410c", "#be185d", "#0f766e")
KIND_WORD = {"task": "Task", "alarm": "Alarm", "reminder": "Reminder"}


def _hm(d: dt.datetime) -> str:
    return d.strftime("%H:%M")


def _alpha(c: QColor, a: float) -> QColor:
    c = QColor(c)
    c.setAlphaF(a)
    return c


class CalendarGrid(QWidget):
    slot_clicked = pyqtSignal(object)    # datetime of the empty slot
    event_clicked = pyqtSignal(object)   # the item dict
    event_moved = pyqtSignal(object, float)   # the item dict, its new start (epoch)
    move_blocked = pyqtSignal(object, str)    # the item dict, why it can't move
    SNAP_MIN = 15

    HDR, TIME_W, ALLDAY_H = 50.0, 54.0, 24.0
    GRID_H = 540.0                       # the hours share this height, so a long day gets shorter rows
    MONTH_HDR, MONTH_ROW, PILL_H = 32.0, 96.0, 19.0
    DAY_START, DAY_END = 8, 20           # always shown; stretches to fit earlier or later items

    def __init__(self):
        super().__init__()
        self._mode, self._anchor = "week", dt.date.today()
        self._events: list[dict] = []
        self._hit_events: list[tuple[QRectF, dict]] = []
        self._hit_slots: list[tuple[QRectF, dt.datetime]] = []
        self._hover_ev, self._hover_slot = None, None
        self._press = None                   # (pos, item) while the button is down on an item
        self._drag = None                    # {"ev", "grab", "start", "day"} once it's moving
        self._geo = None                     # week / month geometry from the last paint
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self._relayout()

    # ---- data
    def set_mode(self, mode: str):
        self._mode = "month" if mode == "month" else "week"
        self._relayout()

    def set_anchor(self, day: dt.date):
        self._anchor = day
        self._relayout()

    def set_events(self, events: list[dict]):
        self._events = sorted(events or [], key=lambda e: e["start"])
        self._relayout()

    def _days(self) -> list[dt.date]:
        if self.width() < 560:   # three days when narrow
            return [self._anchor + dt.timedelta(days=i) for i in range(3)]
        mon = self._anchor - dt.timedelta(days=self._anchor.weekday())
        return [mon + dt.timedelta(days=i) for i in range(7)]

    def _week_items(self):
        """(timed, all_day) items on the visible days, each as (day, item)."""
        days = set(self._days())
        timed, allday = [], []
        for e in self._events:
            d = dt.datetime.fromtimestamp(e["start"]).date()
            if d in days:
                (allday if e.get("all_day") else timed).append((d, e))
        return timed, allday

    def _hours(self, timed) -> tuple[int, int]:
        lo, hi = self.DAY_START, self.DAY_END
        for _d, e in timed:
            s = dt.datetime.fromtimestamp(e["start"])
            en = dt.datetime.fromtimestamp(max(e.get("end") or 0, e["start"] + 1800))
            lo = min(lo, s.hour)
            hi = max(hi, 24 if en.date() > s.date() else en.hour + (1 if en.minute else 0))
        return max(0, lo), min(24, hi)

    def _row_h(self, lo: int, hi: int) -> float:
        return max(30.0, min(46.0, self.GRID_H / (hi - lo)))

    def _relayout(self):
        if self._mode == "month":
            h = self.MONTH_HDR + 6 * self.MONTH_ROW
        else:
            timed, allday = self._week_items()
            lo, hi = self._hours(timed)
            h = self.HDR + (self.ALLDAY_H + 8 if allday else 0) + (hi - lo) * self._row_h(lo, hi) + 10
        self.setFixedHeight(int(h))
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if (e.oldSize().width() < 560) != (e.size().width() < 560):
            self._relayout()

    # ---- colour
    def _col(self, e: dict) -> QColor:
        if e.get("color"):
            return qc(e["color"])
        key = EVENT_COLORS[sum(map(ord, e.get("calendar") or "")) % len(EVENT_COLORS)]
        return qc(C.get(key, key))

    # ---- mouse
    def _find(self, pos):
        ev = next((e for r, e in reversed(self._hit_events) if r.contains(pos)), None)
        slot = None if ev is not None else next((s for r, s in self._hit_slots if r.contains(pos)), None)
        return ev, slot

    @staticmethod
    def why_fixed(e: dict) -> str:
        """Why an item can't be dragged, or "" when it can."""
        if e.get("readonly"):
            return f"“{e.get('calendar') or 'This calendar'}” is read-only, so its events can't move."
        if e.get("recurring") and e.get("rid") is None:
            return "This repeating event can't be dragged. Change it in GNOME Calendar or Google Calendar."
        if e.get("_task") and e["_task"].get("_remote"):
            return "This task comes from another app. Move it there."
        return ""

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            ev, _slot = self._find(e.position())
            self._press = (e.position(), ev) if ev is not None else None
        super().mousePressEvent(e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape and self._drag:
            self._drag, self._press = None, None
            self.unsetCursor()
            self.update()
            return
        super().keyPressEvent(e)

    def _target(self, pos: QPointF):
        """(day, start datetime) the dragged item would land on at pos, or None off the grid."""
        g, d = self._geo, self._drag
        if not g or not d:
            return None
        ev = d["ev"]
        s0 = dt.datetime.fromtimestamp(ev["start"])
        if g["mode"] == "week":
            di = int((pos.x() - g["tw"]) // g["col_w"])
            di = max(0, min(len(g["days"]) - 1, di))
            day = g["days"][di]
            if ev.get("all_day"):
                return day, dt.datetime.combine(day, s0.time())
            dur_min = max(15, int(((ev.get("end") or ev["start"]) - ev["start"]) // 60))
            mins = (pos.y() - g["top"]) / g["row_h"] * 60 + g["lo"] * 60 - d["grab"]
            mins = round(mins / self.SNAP_MIN) * self.SNAP_MIN
            mins = max(g["lo"] * 60, min(mins, g["hi"] * 60 - min(dur_min, 60)))
            mins = max(0, min(mins, 24 * 60 - self.SNAP_MIN))
            return day, dt.datetime.combine(day, dt.time(0)) + dt.timedelta(minutes=mins)
        ci = max(0, min(6, int(pos.x() // g["col_w"])))
        ri = max(0, min(len(g["weeks"]) - 1, int((pos.y() - self.MONTH_HDR) // self.MONTH_ROW)))
        day = g["weeks"][ri][ci]
        return day, dt.datetime.combine(day, s0.time())

    def _autoscroll(self, pos: QPointF):
        w = self.parentWidget()
        while w is not None and not isinstance(w, QScrollArea):
            w = w.parentWidget()
        if w is not None and w.widget() is not None:
            pt = self.mapTo(w.widget(), pos.toPoint())
            w.ensureVisible(pt.x(), pt.y(), 10, 50)

    def mouseMoveEvent(self, e):
        if self._press and e.buttons() & Qt.MouseButton.LeftButton:
            p0, ev = self._press
            if self._drag is None and (e.position() - p0).manhattanLength() >= QApplication.startDragDistance():
                why = self.why_fixed(ev)
                if why:
                    self._press = None
                    self.move_blocked.emit(ev, why)
                    return
                g = self._geo or {}
                grab = 0.0
                if g.get("mode") == "week" and not ev.get("all_day"):
                    s0 = dt.datetime.fromtimestamp(ev["start"])
                    grab = (p0.y() - g["top"]) / g["row_h"] * 60 + g["lo"] * 60 - (s0.hour * 60 + s0.minute)
                    grab = max(0.0, grab)
                self._drag = {"ev": ev, "grab": grab, "start": None, "day": None}
                QToolTip.hideText()
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            if self._drag is not None:
                t = self._target(e.position())
                if t:
                    self._drag["day"], self._drag["start"] = t
                self._autoscroll(e.position())
                self.update()
                return
        ev, slot = self._find(e.position())
        if ev is not self._hover_ev or slot != self._hover_slot:
            self._hover_ev, self._hover_slot = ev, slot
            self.setCursor(Qt.CursorShape.PointingHandCursor if ev is not None or slot else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, e):
        self._hover_ev, self._hover_slot = None, None
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        drag, self._drag, self._press = self._drag, None, None
        if drag is not None:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            new = drag["start"]
            if new is not None and abs(new.timestamp() - drag["ev"]["start"]) >= 60:
                self.event_moved.emit(drag["ev"], new.timestamp())
            self.update()
            return
        ev, slot = self._find(e.position())
        if ev is not None:
            self.event_clicked.emit(ev)
        elif slot is not None:
            self.slot_clicked.emit(slot)

    def event(self, e):
        if e.type() == QEvent.Type.ToolTip:
            if self._drag:
                return True
            ev, slot = self._find(QPointF(e.pos()))
            if ev is not None:
                tip = self._tip(ev)
            elif slot is not None:
                tip = f"Add an event on {slot:%A} {slot.day} {slot:%B}" + ("" if self._mode == "month" else f" at {_hm(slot)}")
            else:
                tip = ""
            QToolTip.showText(e.globalPos(), tip, self)
            return True
        return super().event(e)

    @staticmethod
    def _tip(e: dict) -> str:
        s = dt.datetime.fromtimestamp(e["start"])
        title = (e.get("title") or "Event").removeprefix("☐ ")
        when = f"{s:%A} {s.day} {s:%B}"
        if e.get("all_day"):
            when += " · all day"
        elif e.get("kind") in KIND_WORD or not e.get("end"):
            when += f" · {_hm(s)}"
        else:
            when += f" · {_hm(s)} – {_hm(dt.datetime.fromtimestamp(e['end']))}"
        lines = [title, when]
        extra = " · ".join(x for x in (KIND_WORD.get(e.get("kind")), e.get("location"), e.get("calendar")) if x)
        if extra:
            lines.append(extra)
        return "\n".join(lines)

    # ---- paint
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._hit_events.clear()
        self._hit_slots.clear()
        (self._paint_month if self._mode == "month" else self._paint_week)(p)

    def _block(self, p: QPainter, rect: QRectF, e: dict, f_title: QFont, f_time: QFont, time_text: str = ""):
        """A tinted block with a solid left edge; text stays in the page's own ink."""
        col = self._col(e)
        hot = e is self._hover_ev and not self._drag
        moving = self._drag is not None and e is self._drag["ev"] and time_text != "\0ghost"
        p.save()
        if moving:
            p.setOpacity(0.35)
        self._block_body(p, rect, e, col, hot, f_title, f_time, "" if time_text == "\0ghost" else time_text)
        p.restore()

    def _block_body(self, p, rect, e, col, hot, f_title, f_time, time_text):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(C["surface"]))     # opaque base so grid lines don't show through the tint
        p.drawRoundedRect(rect, 7, 7)
        p.setBrush(_alpha(col, 0.30 if hot else 0.17))
        p.drawRoundedRect(rect, 7, 7)
        p.setBrush(col)
        p.drawRoundedRect(QRectF(rect.left(), rect.top() + 3, 3, rect.height() - 6), 1.5, 1.5)
        tw = rect.width() - 14
        if tw < 12:
            return
        title = (e.get("title") or "Event").removeprefix("☐ ")
        two = bool(time_text) and rect.height() >= 38
        p.setFont(f_title)
        p.setPen(qc(C["text"]))
        tr = QRectF(rect.left() + 9, rect.top() + (4 if two else 0), tw, 17 if two else rect.height())
        p.drawText(tr, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   QFontMetrics(f_title).elidedText(title, Qt.TextElideMode.ElideRight, int(tw)))
        if two:
            p.setFont(f_time)
            p.setPen(qc(C["dim"]))
            p.drawText(QRectF(rect.left() + 9, rect.top() + 21, tw, 14),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, time_text)

    def _paint_week(self, p: QPainter):
        w = float(self.width())
        days = self._days()
        timed, allday = self._week_items()
        lo, hi = self._hours(timed)
        row_h = self._row_h(lo, hi)
        today, now = dt.date.today(), dt.datetime.now()
        tw = 44.0 if w < 560 else self.TIME_W
        col_w = (w - tw) / len(days)
        top = self.HDR + (self.ALLDAY_H + 8 if allday else 0)   # y of the first hour line
        line = qc(C["line"])
        f_day, f_num = _f(self, 11.5, QFont.Weight.Medium), _f(self, 15, QFont.Weight.DemiBold)
        f_hr, f_title, f_time = _f(self, 11), _f(self, 12, QFont.Weight.DemiBold), _f(self, 10.5)
        self._geo = {"mode": "week", "tw": tw, "col_w": col_w, "top": top, "row_h": row_h, "lo": lo, "hi": hi, "days": days}

        # day headers; today gets a soft column and a filled date
        for i, d in enumerate(days):
            x = tw + i * col_w
            if d == today:
                p.fillRect(QRectF(x, self.HDR, col_w, self.height() - self.HDR), _alpha(qc(C["accent"]), 0.055))
            p.setFont(f_day)
            p.setPen(qc(C["accent"] if d == today else C["mute"]))
            p.drawText(QRectF(x, 2, col_w, 16), Qt.AlignmentFlag.AlignCenter, d.strftime("%a").upper())
            num = QRectF(x + col_w / 2 - 14, 20, 28, 26)
            p.setFont(f_num)
            if d == today:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(qc(C["accent"]))
                p.drawRoundedRect(num, 13, 13)
                p.setPen(qc(C["accent_ink"]))
            else:
                p.setPen(qc(C["mute"] if d < today else C["text"]))
            p.drawText(num, Qt.AlignmentFlag.AlignCenter, str(d.day))

        # all-day strip
        if allday:
            p.setFont(f_hr)
            p.setPen(qc(C["mute"]))
            p.drawText(QRectF(0, self.HDR, tw - 8, self.ALLDAY_H),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "all day")
            per_day: dict = {}
            for d, e in allday:
                per_day.setdefault(d, []).append(e)
            for i, d in enumerate(days):
                evs = per_day.get(d, [])
                n = len(evs)
                for k, e in enumerate(evs[:2]):
                    last_more = k == 1 and n > 2
                    bw = (col_w - 6) / min(n, 2)
                    r = QRectF(tw + i * col_w + 3 + k * bw, self.HDR + 1, bw - 2, self.ALLDAY_H - 2)
                    if last_more:
                        p.setFont(f_time)
                        p.setPen(qc(C["dim"]))
                        p.drawText(r, Qt.AlignmentFlag.AlignCenter, f"+{n - 1}")
                    else:
                        self._block(p, r, e, f_title, f_time)
                        self._hit_events.append((r, e))

        # hour lines and labels, column dividers, clickable slots
        p.setPen(QPen(line, 1))
        for i in range(len(days)):
            x = tw + i * col_w
            p.drawLine(QPointF(x, self.HDR), QPointF(x, self.height()))
        for k in range(hi - lo + 1):
            y = top + k * row_h
            p.setPen(QPen(line, 1))
            p.drawLine(QPointF(tw, y), QPointF(w, y))
            if k < hi - lo or hi < 24:
                p.setFont(f_hr)
                p.setPen(qc(C["mute"]))
                p.drawText(QRectF(0, y - 8, tw - 8, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                           f"{(lo + k) % 24:02d}:00")
            if k < hi - lo:
                for i, d in enumerate(days):
                    slot = dt.datetime.combine(d, dt.time(lo + k, 0))
                    r = QRectF(tw + i * col_w, y, col_w, row_h)
                    self._hit_slots.append((r, slot))
                    if slot == self._hover_slot:
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(_alpha(qc(C["accent"]), 0.10))
                        p.drawRoundedRect(r.adjusted(3, 3, -3, -3), 7, 7)
                        p.setFont(f_title)
                        p.setPen(qc(C["accent"]))
                        p.drawText(r, Qt.AlignmentFlag.AlignCenter, "+")

        # blocks: items that overlap on a day sit side by side
        per_day = {}
        for d, e in timed:
            s = dt.datetime.fromtimestamp(e["start"])
            sh = s.hour + s.minute / 60.0
            dur = ((e.get("end") or 0) - e["start"]) / 3600.0
            eh = min(float(hi), sh + max(dur, 0.6))     # short items still get a readable block
            per_day.setdefault(d, []).append([sh, eh, e, 0, 1])
        for i, d in enumerate(days):
            items = per_day.get(d, [])
            cluster, ends, cl_end = [], [], -1.0
            for it in items + [None]:
                if it is None or (cluster and it[0] >= cl_end):
                    for c in cluster:
                        c[4] = len(ends)
                    cluster, ends, cl_end = [], [], -1.0
                    if it is None:
                        break
                lane = next((k for k, en in enumerate(ends) if en <= it[0]), len(ends))
                if lane == len(ends):
                    ends.append(it[1])
                else:
                    ends[lane] = it[1]
                it[3] = lane
                cluster.append(it)
                cl_end = max(cl_end, it[1])
            for sh, eh, e, lane, lanes in items:
                bw = (col_w - 7) / lanes
                r = QRectF(tw + i * col_w + 3 + lane * bw, top + (sh - lo) * row_h + 1.5,
                           bw - 2, max(20.0, (eh - sh) * row_h - 3))
                self._block(p, r, e, f_title, f_time, _hm(dt.datetime.fromtimestamp(e["start"])))
                self._hit_events.append((r, e))

        # where a dragged item will land
        d = self._drag
        if d and d["start"] is not None and d["day"] in days:
            ev, i = d["ev"], days.index(d["day"])
            s = d["start"]
            if ev.get("all_day"):
                r = QRectF(tw + i * col_w + 3, self.HDR + 1, col_w - 8, self.ALLDAY_H - 2)
                label = ""
            else:
                dur = ((ev.get("end") or ev["start"]) - ev["start"]) / 3600.0
                sh = s.hour + s.minute / 60.0
                r = QRectF(tw + i * col_w + 3, top + (sh - lo) * row_h + 1.5, col_w - 8,
                           max(20.0, min(hi - sh, max(dur, 0.6)) * row_h - 3))
                end = s + dt.timedelta(seconds=max(0.0, (ev.get("end") or ev["start"]) - ev["start"]))
                label = _hm(s) + (f" – {_hm(end)}" if end > s and ev.get("kind") not in KIND_WORD else "")
            self._ghost(p, r, ev, f_title, f_time, label)

        # now line
        if today in days and lo <= now.hour + now.minute / 60.0 <= hi:
            y = top + (now.hour + now.minute / 60.0 - lo) * row_h
            x = tw + days.index(today) * col_w
            p.setPen(QPen(qc(C["bad"]), 1.5))
            p.drawLine(QPointF(x, y), QPointF(x + col_w, y))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(C["bad"]))
            p.drawEllipse(QPointF(x, y), 3.5, 3.5)

    def _ghost(self, p: QPainter, r: QRectF, ev: dict, f_title: QFont, f_time: QFont, label: str):
        """The dragged item at its new place: solid, outlined, with the time it would get."""
        col = self._col(ev)
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_alpha(qc("#000000"), 0.10))
        p.drawRoundedRect(r.translated(0, 3), 8, 8)
        self._block_body(p, r, ev, col, True, f_title, f_time, label)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(col, 1.5))
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 7, 7)
        if label and r.height() < 38:          # too short for two lines: a time tag beside it
            p.setFont(f_time)
            fm = QFontMetrics(f_time)
            tw_ = fm.horizontalAdvance(label) + 14
            tag = QRectF(r.left() + 6, r.top() - 22, tw_, 19)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(C["text"]))
            p.drawRoundedRect(tag, 9.5, 9.5)
            p.setPen(qc(C["surface"]))
            p.drawText(tag, Qt.AlignmentFlag.AlignCenter, label)
        p.restore()

    def _paint_month(self, p: QPainter):
        w = float(self.width())
        weeks = _cal.Calendar(firstweekday=0).monthdatescalendar(self._anchor.year, self._anchor.month)
        while len(weeks) < 6:
            weeks.append([weeks[-1][-1] + dt.timedelta(days=k) for k in range(1, 8)])
        col_w = w / 7.0
        self._geo = {"mode": "month", "col_w": col_w, "weeks": weeks}
        today = dt.date.today()
        line = qc(C["line"])
        f_day, f_num = _f(self, 11.5, QFont.Weight.Medium), _f(self, 12.5, QFont.Weight.DemiBold)
        f_title, f_more = _f(self, 11.5, QFont.Weight.Medium), _f(self, 11)
        p.setFont(f_day)
        p.setPen(qc(C["mute"]))
        for i, nm in enumerate(("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")):
            p.drawText(QRectF(i * col_w, 0, col_w, self.MONTH_HDR - 6), Qt.AlignmentFlag.AlignCenter, nm)
        by_day: dict = {}
        for e in self._events:
            by_day.setdefault(dt.datetime.fromtimestamp(e["start"]).date(), []).append(e)
        fit = int((self.MONTH_ROW - 32) // (self.PILL_H + 2))
        for ri, wk in enumerate(weeks):
            y = self.MONTH_HDR + ri * self.MONTH_ROW
            p.setPen(QPen(line, 1))
            p.drawLine(QPointF(0, y), QPointF(w, y))
            for ci, d in enumerate(wk):
                x = ci * col_w
                cell = QRectF(x, y, col_w, self.MONTH_ROW)
                slot = dt.datetime.combine(d, dt.time(10, 0))
                self._hit_slots.append((cell, slot))
                if ci:
                    p.setPen(QPen(line, 1))
                    p.drawLine(QPointF(x, y), QPointF(x, y + self.MONTH_ROW))
                if slot == self._hover_slot:
                    p.fillRect(cell.adjusted(1, 1, 0, 0), _alpha(qc(C["accent"]), 0.06))
                num = QRectF(x + 6, y + 5, 24, 22)
                p.setFont(f_num)
                if d == today:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(qc(C["accent"]))
                    p.drawRoundedRect(num, 11, 11)
                    p.setPen(qc(C["accent_ink"]))
                else:
                    p.setPen(qc(C["text"] if d.month == self._anchor.month else C["mute"]))
                p.drawText(num, Qt.AlignmentFlag.AlignCenter, str(d.day))
                evs = by_day.get(d, [])
                show = evs if len(evs) <= fit else evs[:fit - 1]
                ey = y + 30
                for e in show:
                    r = QRectF(x + 4, ey, col_w - 8, self.PILL_H)
                    self._block(p, r, e, f_title, f_more)
                    self._hit_events.append((r, e))
                    ey += self.PILL_H + 2
                if len(evs) > len(show):
                    p.setFont(f_more)
                    p.setPen(qc(C["dim"]))
                    p.drawText(QRectF(x + 10, ey, col_w - 14, self.PILL_H),
                               Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, f"+{len(evs) - len(show)} more")
                dg = self._drag
                if dg and dg["day"] == d and dg["start"] is not None:
                    p.setPen(QPen(self._col(dg["ev"]), 1.5, Qt.PenStyle.DashLine))
                    p.setBrush(_alpha(self._col(dg["ev"]), 0.08))
                    p.drawRoundedRect(cell.adjusted(2, 2, -2, -2), 8, 8)
                    self._ghost(p, QRectF(x + 4, y + 30 + len(show) * (self.PILL_H + 2), col_w - 8, self.PILL_H),
                                dg["ev"], f_title, f_more, "")
