"""Delilah Hub: OverviewPage."""
import datetime as dt
import time

from PyQt6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer
from PyQt6.QtGui import QFont, QFontMetrics, QPainter
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLineEdit, QPushButton, QSizePolicy, QToolButton, QToolTip, QVBoxLayout, QWidget,
)

import config
import store
import timers as tdb
import ui_kit as ui
from ui_kit import C, Row, Segmented, text

from hub_pages import kit
from hub_pages.common import (
    KIND_COL, KIND_ICON, Page, _centered, _first_name, _fmt_compact, _parse_task, day_name, fmt_time, fmt_ts,
    open_task_target, run_bg, task_link_chip,
)
from hub_pages.kit import _f, qc
from hub_pages.widgets import StateOrb

MAX_TASKS, MAX_NEXT = 6, 6


def _hm(sec: float) -> str:
    m = int(sec // 60)
    return f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"


class TimeBars(QWidget):
    """Where today's time went: one thin bar per app, longest first. Rows are (name, seconds)."""
    ROW = 34

    def __init__(self):
        super().__init__()
        self.rows: list[tuple[str, float]] = []
        self.setMouseTracking(True)

    def set_rows(self, rows):
        self.rows = rows
        self.setFixedHeight(max(1, len(rows)) * self.ROW)
        self.update()

    def event(self, e):
        if e.type() == QEvent.Type.ToolTip:
            i = int(e.pos().y() // self.ROW)
            total = sum(s for _n, s in self.rows) or 1
            tip = (f"{self.rows[i][0]}\n{_hm(self.rows[i][1])} · {round(100 * self.rows[i][1] / total)}% of the time shown"
                   if 0 <= i < len(self.rows) else "")
            QToolTip.showText(e.globalPos(), tip, self)
            return True
        return super().event(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = self.width()
        f_name, f_val = _f(self, 13, QFont.Weight.Medium), _f(self, 12.5)
        name_w = min(170, int(w * 0.34))
        val_w = 86
        top = max((s for _n, s in self.rows), default=1) or 1
        track = QRectF(name_w + 10, 0, max(20, w - name_w - val_w - 20), 8)
        for i, (name, sec) in enumerate(self.rows):
            y = i * self.ROW
            p.setFont(f_name)
            p.setPen(qc(C["text"]))
            p.drawText(QRectF(0, y, name_w, self.ROW), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       QFontMetrics(f_name).elidedText(name, Qt.TextElideMode.ElideRight, name_w))
            r = QRectF(track.left(), y + (self.ROW - 8) / 2, track.width(), 8)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(C["line"]))
            p.drawRoundedRect(r, 4, 4)
            p.setBrush(qc(C["accent"]))
            p.drawRoundedRect(QRectF(r.left(), r.top(), max(8.0, r.width() * sec / top), 8), 4, 4)
            p.setFont(f_val)
            p.setPen(qc(C["dim"]))
            p.drawText(QRectF(w - val_w, y, val_w, self.ROW), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, _hm(sec))


class WeekBars(QWidget):
    """Tracked hours for each of the last seven days; today is the solid bar. Bars are (date, hours)."""

    def __init__(self):
        super().__init__()
        self.bars: list[tuple[dt.date, float]] = []
        self._hover = -1
        self.setFixedHeight(170)
        self.setMouseTracking(True)

    def set_bars(self, bars):
        self.bars = bars
        self.update()

    def _slot(self, x: float) -> int:
        n = len(self.bars)
        i = int(x // (self.width() / n)) if n else -1
        return i if 0 <= i < n else -1

    def mouseMoveEvent(self, e):
        i = self._slot(e.position().x())
        if i != self._hover:
            self._hover = i
            self.update()

    def leaveEvent(self, e):
        self._hover = -1
        self.update()

    def event(self, e):
        if e.type() == QEvent.Type.ToolTip:
            i = self._slot(e.pos().x())
            tip = f"{self.bars[i][0]:%A} {self.bars[i][0].day} {self.bars[i][0]:%B}\n{_hm(self.bars[i][1] * 3600)} tracked" if i >= 0 else ""
            QToolTip.showText(e.globalPos(), tip, self)
            return True
        return super().event(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        n = len(self.bars)
        if not n:
            return
        w, h = self.width(), self.height()
        slot = w / n
        base, top_pad = h - 24.0, 20.0
        peak = max((v for _d, v in self.bars), default=0) or 1
        f_val, f_day = _f(self, 11.5), _f(self, 11.5, QFont.Weight.Medium)
        today = dt.date.today()
        p.setPen(qc(C["line"]))
        p.drawLine(QPointF(0, base + 0.5), QPointF(w, base + 0.5))
        bw = min(34.0, slot - 12)
        for i, (d, v) in enumerate(self.bars):
            cx = i * slot + slot / 2
            bh = (base - top_pad) * v / peak
            col = qc(C["accent"])
            if d != today:
                col.setAlphaF(0.55 if i == self._hover else 0.32)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            if bh >= 1:      # rounded at the top, square where it meets the baseline
                p.save()
                p.setClipRect(QRectF(cx - bw / 2, 0, bw, base))
                p.drawRoundedRect(QRectF(cx - bw / 2, base - bh, bw, bh + 8), 4, 4)
                p.restore()
            p.setFont(f_val)
            p.setPen(qc(C["text"] if d == today or i == self._hover else C["dim"]))
            label = f"{v:.0f}h" if v >= 10 else f"{v:.1f}h" if v >= 0.1 else "–"
            p.drawText(QRectF(cx - slot / 2, base - bh - 18, slot, 16), Qt.AlignmentFlag.AlignCenter, label)
            p.setFont(f_day)
            p.setPen(qc(C["accent"] if d == today else C["mute"]))
            p.drawText(QRectF(cx - slot / 2, base + 5, slot, 16), Qt.AlignmentFlag.AlignCenter,
                       "Today" if d == today else d.strftime("%a"))


class OverviewPage(Page):
    title = "Overview"

    def __init__(self):
        super().__init__()
        # Hero: live orb, greeting, mode tiles and the big "ask" composer with action chips
        self.h1.hide()
        self.sub.hide()
        hero = QVBoxLayout()
        hero.setSpacing(12)
        hero.setContentsMargins(0, 4, 0, 10)
        self.big_orb = StateOrb(108)
        hero.addWidget(self.big_orb, 0, Qt.AlignmentFlag.AlignHCenter)
        self.h1 = text("", "hero")
        self.h1.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.h1.setWordWrap(True)
        hero.addWidget(self.h1)
        self.sub = text("", "desc", wrap=True)
        self.sub.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        hero.addWidget(self.sub)
        hero.addSpacing(10)

        comp = QFrame()
        comp.setObjectName("bigcomposer")
        comp.setMaximumWidth(780)
        cv0 = QVBoxLayout(comp)
        cv0.setContentsMargins(20, 10, 10, 14)
        cv0.setSpacing(8)
        ask_row = QHBoxLayout()
        ask_row.setSpacing(10)
        self.ask_in = QLineEdit()
        self.ask_in.setObjectName("bigask")
        self.ask_in.setPlaceholderText("Ask Delilah anything, e.g. “what's on today?”")
        ask_row.addWidget(self.ask_in, 1)
        self.send_btn = QToolButton()
        self.send_btn.setObjectName("sendbtn")
        self.send_btn.setIcon(ui.icon("send", C["primary_ink"], 20))
        self.send_btn.setIconSize(QSize(20, 20))
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn.setToolTip("Send to Delilah")
        ask_row.addWidget(self.send_btn)
        cv0.addLayout(ask_row)
        chips = ui.FlowGrid(min_col=150, spacing=8)
        for label, ico, cb, primary in (("Play briefing", "speak", self._play_briefing, True),
                                        ("Yesterday recap", "history", self._play_yesterday, False),
                                        ("Clipboard to KB", "clipboard", self._clip_to_kb, False)):
            ch = QPushButton(label)
            ch.setObjectName("chip")
            ch.setProperty("primary", "true" if primary else "false")
            ch.setIcon(ui.icon(ico, C["primary_ink"] if primary else C["dim"], 15))
            ch.setCursor(Qt.CursorShape.PointingHandCursor)
            ch.clicked.connect(cb)
            chips.add(ch)
        cv0.addWidget(chips)
        self._comp = comp
        hero.addLayout(_centered(comp))
        self.body.addLayout(hero)

        self.ring_box = QVBoxLayout()
        self.body.addLayout(self.ring_box)

        # yesterday's recap appears here after you ask for it
        self.recap_box, rv, _ = kit.panel("Yesterday", ui.IconButton("close", "Hide", lambda: self.recap_box.hide(), size=28))
        self.brief_lbl = text("", "small", wrap=True)
        rv.addWidget(self.brief_lbl)
        self.recap_box.hide()
        self.body.addWidget(self.recap_box)

        # the day in four numbers; each tile opens the page behind it
        self.k_time = kit.StatTile("Screen time today", "timer", "accent")
        self.k_tasks = kit.StatTile("Tasks today", "todo", "good")
        self.k_next = kit.StatTile("Next up", "calendar", "info")
        self.k_sys = kit.StatTile("This computer", "cpu", "warn")
        for t, page in ((self.k_time, "history"), (self.k_tasks, "planner"), (self.k_next, "planner"), (self.k_sys, "storage")):
            t.setCursor(Qt.CursorShape.PointingHandCursor)
            t.mouseReleaseEvent = lambda e, k=page: self.window().show_page(k)
        self.body.addWidget(kit.tile_row(self.k_time, self.k_tasks, self.k_next, self.k_sys, min_col=170))

        # tasks beside what's coming up
        row1 = ui.AdaptiveBox(breakpoint=860, spacing=14)
        row1.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.task_filter = Segmented([("open", "Open"), ("all", "All"), ("done", "Done")])
        self.task_filter.changed.connect(lambda _: (setattr(self, "_sig", None), self.refresh()))
        box, v, self.tasks_note = kit.panel("Tasks", self.task_filter, grow=True)
        add_row = QHBoxLayout()
        add_row.setSpacing(6)
        self.quick_task_in = QLineEdit()
        self.quick_task_in.setPlaceholderText("Add a task, e.g. Call Ada 4pm !high")
        self.quick_task_in.returnPressed.connect(self._quick_add_task)
        add_row.addWidget(self.quick_task_in, 1)
        add_row.addWidget(ui.button("Add", "primary", self._quick_add_task))
        v.addLayout(add_row)
        self.task_list = kit.ItemList(col_w=92, clickable=False)
        self.task_list.action.connect(self._task_action)
        v.addWidget(self.task_list)
        self.tasks_empty = text("", "faint")
        v.addWidget(self.tasks_empty)
        v.addStretch()
        v.addWidget(ui.button("Open Planner", "link", lambda: self.window().show_page("planner")), 0, Qt.AlignmentFlag.AlignLeft)
        row1.box.addWidget(box, 3)

        box, v, self.next_note = kit.panel("Up next", grow=True)
        self.next_list = kit.ItemList(col_w=84)
        self.next_list.clicked.connect(lambda _d: self.window().show_page("planner"))
        v.addWidget(self.next_list)
        self.next_empty = text("Nothing scheduled.", "faint")
        v.addWidget(self.next_empty)
        v.addStretch()
        row1.box.addWidget(box, 2)
        self.body.addWidget(row1)

        # where the time went
        row2 = ui.AdaptiveBox(breakpoint=860, spacing=14)
        row2.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        box, v, self.apps_note = kit.panel("Where your time went",
                                           ui.button("Full history", "link", lambda: self.window().show_page("history")), grow=True)
        self.app_bars = TimeBars()
        v.addWidget(self.app_bars)
        self.apps_empty = text("Nothing tracked yet today.", "faint")
        v.addWidget(self.apps_empty)
        v.addStretch()
        row2.box.addWidget(box, 3)
        box, v, self.week_note = kit.panel("Last 7 days", grow=True)
        self.bar_7d = WeekBars()
        v.addWidget(self.bar_7d)
        v.addStretch()
        row2.box.addWidget(box, 2)
        self.body.addWidget(row2)
        self.body.addStretch()
        self._events, self._weather_t, self._weather_desc, self._sig = [], 0.0, "", None
        self._sys, self._sys_t, self._yday = None, 0.0, (None, {})

    def _quick_add_task(self):
        t = self.quick_task_in.text().strip()
        if not t:
            return
        title, due, prio, _ = _parse_task(t)
        store.add_todo(title, due, prio, source="local", url=store.extract_url(t))
        self.quick_task_in.clear()
        self.toast(f"Added “{title}”.")
        self._sig = None
        self.refresh()

    def _task_action(self, key: str, t: dict):
        if key == "link":
            open_task_target(t, self)
            return
        if t.get("done"):
            with store.db() as con:
                con.execute("UPDATE todos SET done=0, completed_at=0 WHERE id=?", (t["id"],))
            self.toast(f"“{t['title']}” is open again.")
        else:
            store.complete_todo(todo_id=t["id"])
            self.toast(f"Done: “{t['title']}”.")
        self._sig = None
        self.refresh()

    def _yesterday(self) -> dict:
        """Yesterday's numbers, worked out once a day."""
        today = dt.date.today()
        if self._yday[0] != today:
            try:
                import self_review
                self._yday = (today, self_review.yesterday_analytics() or {})
            except Exception:
                self._yday = (today, {})
        return self._yday[1]

    def _on_sys(self, snap):
        if isinstance(snap, dict):
            self._sys = snap
            self._show_sys()

    def _show_sys(self):
        s = self._sys
        if not s:
            self.k_sys.set("—", "Measuring…")
            return
        cpu, ram = float(s.get("cpu_pct") or 0), float(s.get("mem_pct") or 0)
        free = float(s.get("mem_total_gb") or 0) - float(s.get("mem_used_gb") or 0)
        busy = (s.get("top_cpu") or [{}])[0].get("name", "")
        self.k_sys.set(f"{cpu:.0f}% CPU", f"RAM {ram:.0f}% used · {free:.1f} GB free",
                       value_color="bad" if cpu >= 90 else "", sub_color="bad" if ram >= 85 else "",
                       tip=f"Busiest right now: {busy}" if busy else "")

    def refresh(self):
        now = dt.datetime.now()
        part = "morning" if now.hour < 12 else "afternoon" if now.hour < 17 else "evening"
        name = _first_name()
        self.h1.setText(f"Good {part}, {name}" if name else f"Good {part}")
        if time.time() - self._sys_t > 30:      # measuring CPU takes a moment, so defer off frame-0 paint
            first_sys = (self._sys_t == 0)
            self._sys_t = time.time()
            def _kick_sys():
                import sysmon
                run_bg(sysmon.snapshot, self._on_sys)
            if first_sys:
                QTimer.singleShot(250, _kick_sys)
            else:
                _kick_sys()
        tdb.init_db()
        with tdb._con() as con:
            rows = [dict(r) for r in con.execute(
                "SELECT * FROM timers WHERE status IN ('pending','ringing') ORDER BY fire_at LIMIT 20")]
        start = dt.datetime.combine(dt.date.today(), dt.time()).timestamp()
        all_open = store.list_todos(include_done=False)
        ring = [r for r in rows if r["status"] == "ringing"]
        with store.db() as con:
            n_hist = con.execute("SELECT COUNT(*) FROM history WHERE ts >= ?", (start,)).fetchone()[0]
            n_done = con.execute("SELECT COUNT(*) FROM todos WHERE done=1 AND completed_at >= ?", (start,)).fetchone()[0]
        sig = (n_hist, n_done, tuple((t["id"], t["title"], t["due"], t["priority"], t.get("url", "")) for t in all_open),
               tuple((r["id"], r["fire_at"], r["status"]) for r in rows),
               len(self._events), now.hour * 60 + now.minute, self.task_filter.current)
        if sig != self._sig:
            self._sig = sig
            today_str = dt.date.today().isoformat()
            with store.db() as con:
                work_rows = con.execute(
                    "SELECT app, SUM(seconds) AS s FROM work_log WHERE day = ? GROUP BY app ORDER BY s DESC LIMIT 6",
                    (today_str,)).fetchall()
                tot_sec = float(con.execute("SELECT COALESCE(SUM(seconds), 0) FROM work_log WHERE day = ?",
                                            (today_str,)).fetchone()[0])
                d7_rows = con.execute(
                    "SELECT day, COALESCE(SUM(seconds), 0) FROM work_log WHERE day >= ? GROUP BY day ORDER BY day",
                    ((dt.date.today() - dt.timedelta(days=6)).isoformat(),)).fetchall()
            done_today = [t for t in store.list_todos(include_done=True)
                          if t.get("done") and (t.get("completed_at") or 0) >= start]

            ui.clear_layout(self.ring_box)
            for r in ring:
                self.ring_box.addWidget(Row(
                    f"{r['label']} is ringing", "Say “stop” or “snooze”, or use the buttons.",
                    leading=ui.icon_label("alarms", C["alarm"], 20), tone="alarm",
                    trailing=[ui.button(f"Snooze {config.ALARM_SNOOZE_MIN} min", "", lambda _=False, x=r: self._snooze(x)),
                              ui.button("Stop", "primary", lambda _=False, x=r: self._stop(x))]))

            # tiles
            apps = [(a or "Desktop", float(s)) for a, s in work_rows if float(s) >= 30]
            self.k_time.set(_hm(tot_sec) if tot_sec >= 60 else "0 min",
                            f"Mostly {apps[0][0]}" if apps else "Nothing tracked yet",
                            tip="Open History")
            tot_t = len(all_open) + len(done_today)
            overdue = [t for t in all_open if t.get("due") and t["due"] < time.time()]
            self.k_tasks.set(f"{len(done_today)} of {tot_t} done" if tot_t else "None",
                             (f"{len(overdue)} overdue · " if overdue else "") + f"{len(all_open)} still open"
                             if all_open else "All clear" if tot_t else "Add one below",
                             sub_color="bad" if overdue else "", tip="Open the Planner")
            sched = [(r["fire_at"], r["kind"], r["label"], ("repeats " + r["repeat"]) if r["repeat"] else "")
                     for r in rows if r["status"] == "pending"]
            sched += [(e["start"], "event", e["title"], e.get("location") or "")
                      for e in self._events if e["start"] >= time.time() - 1800]
            sched += [(t["due"], "task", t["title"], "") for t in all_open if t.get("due") and t["due"] >= time.time()]
            sched.sort()
            if sched:
                ts, _k, ttl, _x = sched[0]
                d = dt.datetime.fromtimestamp(ts).date()
                self.k_next.set(fmt_time(ts) if d == now.date() else f"{day_name(d)} {fmt_time(ts)}", ttl, tip=ttl)
            else:
                self.k_next.set("Nothing", "Your schedule is clear")
            self._show_sys()

            # tasks
            fmode = self.task_filter.current
            shown = all_open if fmode == "open" else done_today if fmode == "done" else all_open + done_today
            prio_rank = {"urgent": 0, "high": 1}
            shown = sorted(shown, key=lambda t: (bool(t.get("done")), prio_rank.get(t.get("priority"), 2),
                                                 t.get("due") or 9e18))
            self.task_list.set_rows([self._task_row(t) for t in shown[:MAX_TASKS]])
            self.tasks_note.setText(f"{MAX_TASKS} of {len(shown)}" if len(shown) > MAX_TASKS else "")
            self.tasks_empty.setVisible(not shown)
            self.tasks_empty.setText({"open": "Nothing open. Enjoy it.", "done": "Nothing ticked off yet today.",
                                      "all": "No tasks yet. Add one above."}[fmode])

            # up next
            self.next_list.set_rows([{
                "title": ttl, "icon": KIND_ICON.get(kind, "todo"), "color": KIND_COL.get(kind, "accent"),
                "sub": " · ".join(x for x in (day_name(dt.datetime.fromtimestamp(ts).date()), kind.capitalize(), extra) if x),
                "right": fmt_time(ts), "tip": "Open the Planner",
            } for ts, kind, ttl, extra in sched[:MAX_NEXT]])
            self.next_note.setText(f"{MAX_NEXT} of {len(sched)}" if len(sched) > MAX_NEXT else "")
            self.next_empty.setVisible(not sched)

            # time
            if not apps:      # nothing yet today: show yesterday so the card isn't blank
                apps = [(a or "Desktop", float(s)) for a, s in (self._yesterday().get("top_apps") or [])[:6] if float(s) >= 30]
                self.apps_note.setText("Yesterday" if apps else "")
            else:
                self.apps_note.setText(f"Today · {_hm(tot_sec)}")
            self.app_bars.set_rows(apps)
            self.app_bars.setVisible(bool(apps))
            self.apps_empty.setVisible(not apps)
            d7 = {d: float(sec) / 3600.0 for d, sec in d7_rows}
            days = [dt.date.today() - dt.timedelta(days=o) for o in range(6, -1, -1)]
            self.bar_7d.set_bars([(d, d7.get(d.isoformat(), 0.0)) for d in days])
            wk = self._yesterday().get("vs_week_pct")
            self.week_note.setText(f"Yesterday {'+' if wk >= 0 else ''}{wk}% vs your week" if wk is not None else
                                   f"{sum(d7.values()):.0f} h tracked")

        n_today = sum(1 for r in rows if dt.datetime.fromtimestamp(r["fire_at"]).date() == now.date())
        n_today += sum(1 for e in self._events if dt.datetime.fromtimestamp(e["start"]).date() == now.date()
                       and e["start"] >= time.time() - 1800)
        w_bit = f" · {self._weather_desc}" if self._weather_desc and "unavailable" not in self._weather_desc.lower() else ""
        self.sub.setText(
            f"{now:%A} {now.day} {now:%B} · "
            + (f"{n_today} event{'s' if n_today != 1 else ''} today" if n_today else "Clear schedule")
            + w_bit
        )
        self.sub.show()

        if time.time() - self._weather_t > 600:
            self._weather_t = time.time()
            import context
            import gcal
            run_bg(context.weather, self._on_weather)
            t0 = time.time()
            run_bg(lambda: gcal.list_events(t0 - 1800, t0 + 2 * 86400), self._on_events)

    @staticmethod
    def _task_row(t: dict) -> dict:
        done, due = bool(t.get("done")), t.get("due") or 0
        late = bool(due and due < time.time() and not done)
        bits = []
        if done:
            bits.append(f"Completed {fmt_time(t['completed_at'])}" if t.get("completed_at") else "Completed")
        elif due:
            bits.append(("Was due " if late else "Due ") + fmt_ts(due))
        else:
            bits.append("No due time")
        if t.get("origin"):
            bits.append(f"from {t['origin']}")
        prio = t.get("priority")
        row = {"title": t["title"], "sub": " · ".join(bits), "sub_color": "bad" if late else "",
               "check": "done" if done else True, "data": t,
               "color": "good" if done else "bad" if prio == "urgent" else "warn" if prio == "high" else "accent",
               "pill": None if done else ("Urgent", "bad") if prio == "urgent" else ("High", "warn") if prio == "high" else None,
               "tip": t.get("reason") or ""}
        if not done:
            lc = task_link_chip(t)
            if lc:
                row["link_chip"] = lc
        return row

    def _stop(self, r):
        tdb.finish_alarm(r, "dismissed")
        self.toast("Alarm stopped.")
        self._sig = None
        self.refresh()

    def _snooze(self, r):
        tdb.snooze_alarm(r, config.ALARM_SNOOZE_MIN)
        self.toast(f"Snoozed for {config.ALARM_SNOOZE_MIN} minutes.")
        self._sig = None
        self.refresh()

    def _on_weather(self, w):
        if isinstance(w, dict) and w:
            today = w["days"][0] if w.get("days") else {}
            sub = f"{round(w['temp'])}°C {w['sky'].capitalize()} in {w['place']}"
            if today:
                sub += f" (H {round(today['max'])}° L {round(today['min'])}°)"
            self._weather_desc = sub
            self._sig = None
            self.refresh()
        else:
            self._weather_desc = ""

    def _on_events(self, ev):
        if isinstance(ev, list):
            self._events = ev
            self._sig = None
            self.refresh()

    def _play_briefing(self):
        self.toast("Preparing your briefing…")

        def _build():
            import skills
            return skills.Skills(tdb).daily_briefing().text

        def _done(msg):
            if isinstance(msg, Exception):
                self.toast(f"Briefing error: {msg}")
                return
            txt = str(msg)
            self.toast(txt[:200])
            w = self.window()
            if hasattr(w, "update_trace"):
                w.update_trace("done", "Daily Briefing", txt, steps=["briefing", "weather", "todo", "calendar"])
            try:
                import voice
                voice.speak_async(txt)
            except Exception:
                pass

        run_bg(_build, _done)

    def _play_yesterday(self):
        self.toast("Building yesterday's analytics…")

        def _build():
            import self_review
            return self_review.yesterday_productivity_summary(force=True)

        def _done(msg):
            if isinstance(msg, Exception) or not msg:
                return
            txt = str(msg)
            self.brief_lbl.setText(txt)
            self.recap_box.show()
            try:
                import voice
                voice.speak_async(txt)
            except Exception:
                pass

        run_bg(_build, _done)

    def _clip_to_kb(self):
        import clipboard
        import kb
        clip = clipboard.read_clipboard(max_chars=6000)
        if not clip:
            self.toast("Clipboard is empty.")
            return
        first = next((ln.strip() for ln in clip.splitlines() if ln.strip()), "")
        title = (first[:48] or "Clipboard Note").rstrip(".,?!")
        kb.add_note(title, clip)
        store.log_event("kb_note_added", f"clipboard: {title}")
        self.toast(f"Saved “{title}” to Knowledge Base.")
        w = self.window()
        if hasattr(w, "_update_shell"):
            w._update_shell()
