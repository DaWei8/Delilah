"""Delilah Hub: GoogleCalendarCard, SchedulePage (the Planner: tasks, events, alarms, reminders, timers)."""
import datetime as dt
import re
import subprocess
import time

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QCursor, QIcon
from PyQt6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QMenu, QScrollArea, QSizePolicy, QVBoxLayout,
)

import config
import timers as tdb
import ui_kit as ui
from ui_kit import C, Chip, Composer, Elided, EmptyState, IconButton, Row, Section, Segmented, text
from when import When, clock, extract_when, fmt_duration, parse_duration

import store
from hub_pages import kit
from hub_pages.calendar_grid import CalendarGrid
from hub_pages.common import (
    BUCKETS, KIND_COL, KIND_ICON, Page, STATUS_COL, _parse_task, _reveal_settings, bucket, day_name, fmt_time,
    fmt_ts, mono_lead, open_task_target, run_bg, task_link_chip,
)

PRIO_LABEL = {"urgent": "Urgent", "high": "High"}


def _prio_col(p: str) -> str:
    return {"urgent": C["bad"], "high": C["warn"]}.get(p or "", "#8b5cf6")


# ---------------------------------------------------------------------- Alarms & reminders
def _parse_alarm(kind: str, t: str):
    """-> (When|None, label, preview)."""
    if kind == "timer":
        secs = parse_duration(t)
        lab = re.sub(r"\b(?:for\s+)?(?:\d+(?:\.\d+)?|an?|one|two|three|five|ten|half an?)\s*(?:seconds?|secs?|minutes?|mins?|hours?|hrs?)\b",
                     "", t, flags=re.I).strip(" ,.")
        if not secs:
            return None, lab, ""
        return When(dt.datetime.now() + dt.timedelta(seconds=secs), True, duration=secs), lab, fmt_duration(secs)
    w, rest = extract_when(t)
    lab = re.sub(r"^(?:to|for|about)\s+", "", rest.strip(" ,."), flags=re.I)
    if not w:
        return None, lab, ""
    prev = w.spoken()
    if w.ambiguous:
        prev += " (add am/pm)"
    return w, lab, prev


# ---------------------------------------------------------------------- Calendar
def _parse_event(t: str):
    """'Lunch with Ada Friday 1pm for 1 hour at Yellow Chilli' -> (title, start, end, location, all_day, preview)."""
    loc = ""
    m = re.search(r"\s+(?:at|in)\s+([A-Z][\w'&\- ]+)$", t)
    if m and not re.match(r"^\d", m.group(1)):
        loc, t = m.group(1).strip(), t[:m.start()]
    dur = 0.0
    md = re.search(r"\bfor\s+((?:\d+(?:\.\d+)?|an?|one|two|three|half an?)\s*(?:hours?|hrs?|minutes?|mins?)(?:\s+and\s+\d+\s*(?:minutes?|mins?))?)\b", t, re.I)
    if md:
        dur = parse_duration(md.group(1)) or 0
        t = (t[:md.start()] + t[md.end():]).strip()
    w, rest = extract_when(t)
    title = rest.strip(" ,.") or "Event"
    title = title[:1].upper() + title[1:]
    if not w:
        return title, None, None, loc, False, ""
    all_day = not w.has_time
    if all_day:
        start = dt.datetime.combine(w.dt.date(), dt.time())
        end = start + dt.timedelta(days=1)
        prev = f"{day_name(start.date())} · all day"
    else:
        start = w.dt
        end = start + dt.timedelta(seconds=dur or config.CALENDAR_DEFAULT_DURATION_MIN * 60)
        prev = f"{day_name(start.date())} · {clock(start).rsplit(' ', 1)[0]}–{clock(end)}"
    if loc:
        prev += f" · {loc}"
    return title, start.timestamp(), end.timestamp(), loc, all_day, prev


class GoogleCalendarCard(QFrame):
    """Connect Google Calendar in one click (via GNOME Online Accounts: GNOME keeps the login, so no
    API keys or files), see what is linked, and pick where new events go.

    compact=True: a one-line pill for a page header (logo, status, calendar picker, settings button).
    tile=True: an app tile for the Apps grid, styled like the Gmail / LinkedIn tiles."""
    connected_changed = pyqtSignal(bool)
    POLL_MS, POLL_FOR_SEC = 3000, 300

    def __init__(self, compact: bool = False, tile: bool = False):
        super().__init__()
        self.compact, self.tile = compact, tile
        if tile:
            self._build_tile()
            return
        self.setObjectName("linkcard")
        self.setProperty("state", "unknown")
        h = QHBoxLayout(self)
        h.setContentsMargins(*((10, 6, 6, 6) if compact else (16, 14, 16, 14)))
        h.setSpacing(10 if compact else 14)
        self.ic = QLabel()
        self.ic.setObjectName("linkicon")
        self.ic.setFixedSize(*((30, 30) if compact else (42, 42)))
        self.ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if compact:
            self._build_compact(h)
            return
        h.addWidget(self.ic, 0, Qt.AlignmentFlag.AlignTop)
        # text beside the controls when wide; controls drop below the text when narrow
        ab = ui.AdaptiveBox(breakpoint=760, spacing=12)
        tv = QVBoxLayout()
        tv.setSpacing(2)
        self.title = text("Google Calendar", "heading")
        self.sub = text("Checking…", "small", wrap=True)
        tv.addWidget(self.title)
        tv.addWidget(self.sub)
        ab.box.addLayout(tv, 1)
        ctrl = QHBoxLayout()
        ctrl.setSpacing(10)
        self.target_lbl = text("New events go to", "small")
        self.target = QComboBox()
        self.target.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.target.activated.connect(self._pick_target)
        self.btn = ui.button("  Connect Google Calendar", "primary", self._connect)
        self.btn.setIcon(QIcon(ui.google_logo(16)))
        self.manage = ui.button("Manage", "ghost", self._manage)
        for w in (self.target_lbl, self.target, self.btn, self.manage):
            ctrl.addWidget(w)
        ctrl.addStretch(0)
        ab.box.addLayout(ctrl)
        h.addWidget(ab, 1)
        self._init_state()

    def _build_tile(self):
        self.setObjectName("apptile")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 16, 16, 14)
        v.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(12)
        self.ic = QLabel()
        self.ic.setObjectName("appicon")
        self.ic.setFixedSize(44, 44)
        self.ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(self.ic)
        tv = QVBoxLayout()
        tv.setSpacing(2)
        self.title = text("Google Calendar", "heading")
        self.sub = Elided("Checking…", "small")
        tv.addWidget(self.title)
        tv.addWidget(self.sub)
        top.addLayout(tv, 1)
        v.addLayout(top)
        v.addWidget(text("Reads all your Google calendars and adds new events to the one you pick.", "small",
                         wrap=True))
        v.addStretch()
        bh = QHBoxLayout()
        bh.setSpacing(8)
        self.target_lbl = None
        self.target = QComboBox()
        self.target.setToolTip("New events go to this calendar")
        self.target.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.target.activated.connect(self._pick_target)
        self.btn = ui.button("Sign in with Google", "primary", self._connect)
        self.manage = IconButton("settings", "Manage Google accounts", self._manage, size=32)
        bh.addWidget(self.target, 1)
        bh.addWidget(self.btn)
        bh.addWidget(self.manage)
        v.addLayout(bh)
        self._init_state()

    def _build_compact(self, h: QHBoxLayout):
        """One slim line: logo (green dot when linked) · name · "Adds to: X ▾" · settings."""
        from PyQt6.QtWidgets import QMenu, QToolButton
        self.setObjectName("gcalpill")
        h.setContentsMargins(8, 0, 8, 0)
        h.setSpacing(6)
        self.ic.setObjectName("gcalicon")
        self.ic.setFixedSize(28, 28)
        h.addWidget(self.ic, 0, Qt.AlignmentFlag.AlignVCenter)
        self.title = text("Google Calendar", "body")
        self.title.setStyleSheet("font-weight: 600; font-size: 13px;")
        h.addWidget(self.title, 0, Qt.AlignmentFlag.AlignVCenter)
        self.sub = text("", "faint")                 # status lives in the dot + tooltip; kept for _show
        self.sub.setVisible(False)
        self.target_lbl = None
        self.target = QComboBox()                     # the model behind the picker (never shown)
        self.target.setVisible(False)
        self.target.activated.connect(self._pick_target)
        self.pick = QToolButton()
        self.pick.setObjectName("gcalpick")
        self.pick.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.pick.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pick.setToolTip("New events go to this calendar")
        self.pick_menu = QMenu(self.pick)
        self.pick.setMenu(self.pick_menu)
        self.btn = ui.button("Connect", "primary", self._connect)
        self.btn.setFixedHeight(28)
        self.manage = IconButton("settings", "Manage Google accounts", self._manage, size=28)
        self.manage.setStyleSheet("QToolButton#iconbtn { min-width: 28px; min-height: 28px; border: none; "
                                  "background: transparent; border-radius: 14px; }"
                                  f"QToolButton#iconbtn:hover {{ background: {C['field']}; }}")
        for w in (self.pick, self.btn, self.manage):
            h.addWidget(w, 0, Qt.AlignmentFlag.AlignVCenter)
        self.setFixedHeight(44)                      # the page header lines everything up at 44
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self._init_state()

    @staticmethod
    def _short_cal(name: str) -> str:
        """Google names your main calendar after your email: show it as "Main"."""
        return "Main" if "@" in (name or "") else (name or "")

    def _sync_pick(self):
        if not getattr(self, "pick", None):
            return
        self.pick.setVisible(self.manage.isVisible() and self.target.count() > 0)
        self.pick_menu.clear()
        cur = self.target.currentIndex()
        for k in range(self.target.count()):
            nm = self.target.itemData(k) or self.target.itemText(k)
            act = self.pick_menu.addAction(("✓  " if k == cur else "     ") + self._short_cal(nm) +
                                           (f"  ({nm})" if "@" in nm else ""))
            act.triggered.connect(lambda _=False, i=k: (self.target.setCurrentIndex(i), self._pick_target(i),
                                                        self._sync_pick()))
        label = self._short_cal(self.target.itemData(cur) or "") if cur >= 0 else ""
        fm = self.pick.fontMetrics()
        self.pick.setText(fm.elidedText(f"Adds to: {label}", Qt.TextElideMode.ElideRight, 130) + "  ▾")

    def _init_state(self):
        self._cals: list[dict] = []
        self._poll = QTimer(self)
        self._poll.setInterval(self.POLL_MS)
        self._poll.timeout.connect(self.refresh)
        self._poll_until = 0.0
        self._was = None
        self.refresh()

    def refresh(self):
        import gcal
        if time.time() > self._poll_until:
            self._poll.stop()
        run_bg(lambda: gcal.status(max_age=0), self._show)

    def _show(self, st):
        if isinstance(st, Exception) or not isinstance(st, dict):
            st = {"google": False, "calendars": [], "error": str(st)}
        on = bool(st.get("google"))
        self.setProperty("state", "connected" if on else "off")
        for w in (self, self.ic):
            w.style().unpolish(w)
            w.style().polish(w)
        self.ic.setPixmap(ui.google_logo(18 if self.compact else 22))
        if self.tile:
            self.btn.setVisible(not on)
            self.sub.setStyleSheet(f"color: {C['good']};" if on else "")
        if self.target_lbl is not None:
            self.target_lbl.setVisible(on)
        self.target.setVisible(on and not self.compact)
        self.manage.setVisible(on)
        self.btn.setVisible(not on)
        if on:
            self._poll.stop()
            g = [c for c in st["calendars"] if c.get("provider") == "google"]
            accts = ", ".join(st.get("accounts") or [])
            full = (f"Connected · {accts} · {len(g)} calendar{'s' if len(g) != 1 else ''}. "
                    "Delilah reads all of them and adds events to the one you pick.")
            short = f"Connected · {len(g)} calendar{'s' if len(g) != 1 else ''}"
            self.sub.setText(f"● {short} · {accts}" if self.tile else short if self.compact else full)
            self.setToolTip(full if self.compact else "")
            self._cals = st["calendars"]
            self.target.blockSignals(True)
            self.target.clear()
            for c in self._cals:
                tag = "Google" if c.get("provider") == "google" else "this computer"
                self.target.addItem(c["name"] if (self.compact or self.tile) else f"{c['name']} ({tag})", c["name"])
                self.target.setItemData(self.target.count() - 1, f"{c['name']} ({tag})", Qt.ItemDataRole.ToolTipRole)
            tgt = (st.get("write_target") or {}).get("name", "")
            i = self.target.findData(tgt)
            self.target.setCurrentIndex(max(0, i))
            self.target.blockSignals(False)
            fm = self.target.fontMetrics()
            widest = max(fm.horizontalAdvance(self.target.itemText(k)) for k in range(self.target.count()))
            if self.compact:
                pass
            elif not self.tile:
                self.target.setMinimumWidth(min(220, widest + 48) if self.compact else min(360, widest + 64))
        elif self.compact or self.tile:
            self.sub.setText("Waiting for sign-in…" if self._poll.isActive() else "Not connected")
            self.setToolTip("Sign in once with Google; Delilah can then read your events and plan new ones.")
        elif self._poll.isActive():
            self.sub.setText("Waiting for you to finish signing in to Google in the window that opened…")
        elif st.get("error") and not st.get("calendars"):
            self.sub.setText("GNOME Calendar couldn't be reached, so events are kept on this computer for now.")
        else:
            self.sub.setText("Not connected. Sign in once with Google; Delilah can then read your events "
                             "and plan new ones. No keys or setup files needed.")
        if self.compact:
            self._sync_pick()
        if self._was is False and on:
            self.window().toast("Google Calendar connected") if hasattr(self.window(), "toast") else None
        if self._was is not None and self._was != on:
            self.connected_changed.emit(on)
        self._was = on

    def _connect(self):
        import gcal
        gcal.connect_google()
        self._poll_until = time.time() + self.POLL_FOR_SEC
        self._poll.start()
        self.sub.setText("Waiting for sign-in…" if (self.compact or self.tile) else
                         "Settings → Online Accounts is open: click Google, sign in, and keep Calendar switched on.")
        _reveal_settings(self)

    def _manage(self):
        subprocess.Popen(["gnome-control-center", "online-accounts"], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._poll_until = time.time() + self.POLL_FOR_SEC
        self._poll.start()

    def _pick_target(self, i):
        import gcal
        name = self.target.itemData(i) or ""
        gcal.set_write_calendar(name)
        if hasattr(self.window(), "toast"):
            self.window().toast(f"New events will go to {name}")


class SchedulePage(Page):
    """The Planner: tasks, calendar events, alarms, reminders and timers together, because they're all
    things with a date and time. Tasks with a time sit on the calendar next to your events."""
    title = "Planner"
    subtitle = ("Tasks, events, alarms, reminders and timers in one place. Urgent tasks get spoken reminders "
                "before they're due, and urgent messages become tasks with a time Delilah picks.")

    LATER_ROWS = 5
    _KINDS = ("Task", "Event", "Alarm", "Reminder", "Timer")
    _PLACEHOLDER = {
        "Task": "Add a task… try “Send invoice to Ada tomorrow 5pm !urgent”",
        "Event": "Add an event… try “Lunch with Ada Friday 1pm for 1 hour at Yellow Chilli”",
        "Alarm": "Wake me at… try “6:30am weekdays gym”",
        "Reminder": "Remind me… try “call Ada tomorrow at 5pm”",
        "Timer": "Count down… try “8 minutes pasta”",
    }

    def __init__(self):
        super().__init__()
        # Google Calendar status sits in the header as a compact pill, not a full-width card
        self.gcal_card = GoogleCalendarCard(compact=True)
        self.gcal_card.setMinimumWidth(0)
        self.gcal_card.setMaximumWidth(440)
        self.gcal_card.connected_changed.connect(lambda _: self.refresh(True))
        self.actions.addWidget(self.gcal_card)
        self.actions.addWidget(IconButton("refresh", "Refresh", lambda: self.refresh(True)))

        self.k_tasks = kit.StatTile("Due today", "todo", "accent")
        self.k_urgent = kit.StatTile("Urgent", "spark", "bad")
        self.k_today = kit.StatTile("Today's events", "calendar", "info")
        self.k_alarm = kit.StatTile("Alarms & reminders", "alarms", "warn")
        self.body.addWidget(kit.tile_row(self.k_tasks, self.k_urgent, self.k_today, self.k_alarm, min_col=170))

        # one composer for everything with a time; the picker says what to make
        self.kind = QComboBox()
        self.kind.addItems(list(self._KINDS))
        self.kind.setFixedWidth(124)
        self.kind.currentTextChanged.connect(self._kind_changed)
        self.composer = Composer("", parse=self._preview, leading=self.kind)
        self.composer.submitted.connect(self._add)
        self._kind_changed("Task")
        self.body.addWidget(self.composer)

        # calendar card: the dates on show, prev/today/next, week/month (controls drop below when narrow)
        cal_box, cal_v = self._card()
        cal_bar_w = ui.AdaptiveBox(breakpoint=560, spacing=8)
        self.cal_title = text("", "heading")
        cal_bar_w.box.addWidget(self.cal_title, 1)
        nav = QHBoxLayout()
        nav.setSpacing(6)
        nav.addWidget(IconButton("back", "Previous", lambda: self._shift_cal(-1), size=32))
        self.today_btn = ui.button("Today", "ghost", lambda: self._shift_cal(0))
        nav.addWidget(self.today_btn)
        nav.addWidget(IconButton("forward", "Next", lambda: self._shift_cal(1), size=32))
        nav.addSpacing(6)
        self.cal_mode = Segmented([("week", "Week"), ("month", "Month")], current="week")
        self.cal_mode.changed.connect(self._mode_changed)
        nav.addWidget(self.cal_mode)
        nav.addStretch()
        cal_bar_w.box.addLayout(nav)
        cal_v.addWidget(cal_bar_w)
        self.cal_grid = CalendarGrid()
        self.cal_grid.slot_clicked.connect(self._on_slot_click)
        self.cal_grid.event_clicked.connect(self._on_item_click)
        self.cal_grid.event_moved.connect(self._on_item_moved)
        self.cal_grid.move_blocked.connect(lambda _e, why: self.toast(why))
        cal_v.addWidget(self.cal_grid)
        self.cal_hint = text("Click an empty slot to add an event there, or anything on the calendar to act on it.", "faint")
        cal_v.addWidget(self.cal_hint)
        self.body.addWidget(cal_box)

        # agenda card: everything by day, filterable by kind
        ag_box, ag_v = self._card()
        bar_w = ui.AdaptiveBox(breakpoint=620, spacing=10)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(text("Agenda", "heading"))
        self.agenda_note = text("", "faint")
        head.addWidget(self.agenda_note)
        head.addStretch()
        bar_w.box.addLayout(head, 1)
        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.search = ui.SearchField("Filter")
        self.search.setMaximumWidth(200)
        self.search.textChanged.connect(lambda _: self._render(True))
        tools.addWidget(self.search)
        self.past_btn = ui.button("Show past", "ghost", self._toggle_past)
        tools.addWidget(self.past_btn)
        bar_w.box.addLayout(tools)
        ag_v.addWidget(bar_w)
        self.filter = Segmented([("all", "All"), ("task", "Tasks"), ("event", "Events"), ("alarm", "Alarms"),
                                 ("reminder", "Reminders"), ("timer", "Timers"), ("done", "Done")])
        self.filter.changed.connect(lambda _: (setattr(self, "_later_open", False), self._render(True)))
        ag_v.addWidget(ui.hscroll(self.filter))
        self.list = QVBoxLayout()
        self.list.setSpacing(4)
        ag_v.addLayout(self.list)
        self.body.addWidget(ag_box)
        self.body.addStretch()
        self._events: list[dict] = []
        self._remote_tasks: list[dict] = []
        self._loaded, self._anchor, self._show_past, self._sig = 0.0, dt.date.today(), False, None
        self._later_open = False
        self.view = self.filter      # old To-Do page name, used by "show my completed tasks"
        self._set_cal_title()

    @staticmethod
    def _card():
        box = QFrame()
        box.setObjectName("panel")
        box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        v = QVBoxLayout(box)
        v.setContentsMargins(18, 14, 18, 16)
        v.setSpacing(12)
        return box, v

    # ---------------------------------------------------------------- composer
    def _kind_changed(self, k):
        self.composer.input.setPlaceholderText(self._PLACEHOLDER[k])
        self.composer._preview(self.composer.input.text())

    def _preview(self, t: str) -> str:
        k = self.kind.currentText().lower()
        if k == "task":
            return _parse_task(t)[3]
        return _parse_event(t)[5] if k == "event" else _parse_alarm(k, t)[2]

    def _add(self, t):
        kind = self.kind.currentText().lower()
        if kind == "task":
            title, due, prio, _ = _parse_task(t)
            found_url = store.extract_url(t)
            import google_sync
            remote_id = google_sync.push_google_task(title, due) if google_sync.is_connected() else ""
            store.add_todo(title, due, prio, source="Google Tasks" if remote_id else "local", remote_id=remote_id, url=found_url)
            self.composer.clear()
            extra = {"urgent": " Delilah will remind you before it's due.", "high": " You'll get a reminder 30 minutes before."}
            self.toast(f"Added “{title}”." + (extra.get(prio, "") if due else ""))
            self._render(True)
            return
        if kind == "event":
            import gcal
            title, start, end, loc, all_day, _ = _parse_event(t)
            if start is None:
                self.toast("Add when it is, e.g. “Friday 1pm”.")
                return
            self.composer.clear()
            self.toast("Adding to your calendar…")
            run_bg(lambda: gcal.add_event(title, start, end, loc, all_day=all_day), self._event_added)
            return
        w, lab, _ = _parse_alarm(kind, t)
        if not w:
            self.toast("I couldn't find a time in that. Try “tomorrow 6:30am” or “in 20 minutes”.")
            return
        if w.ambiguous:
            self.toast("Add am or pm so the time is clear, e.g. “7am”.")
            return
        tdb.init_db()
        ts = w.dt.timestamp()
        with tdb._con() as con:
            con.execute("INSERT INTO timers (fire_at, label, kind, repeat, status, created_at, anchor)"
                        " VALUES (?,?,?,?, 'pending', ?, ?)",
                        (ts, lab[:1].upper() + lab[1:] if lab else kind.capitalize(), kind, w.repeat, time.time(), ts))
        self.composer.clear()
        self.toast(f"{kind.capitalize()} set for {fmt_duration(w.duration) if kind == 'timer' else w.spoken()}.")
        self._render(True)

    def _event_added(self, res):
        if isinstance(res, dict) and res.get("ok"):
            self.toast(f"Added to {res.get('calendar')}.")
            self.refresh(True)
        else:
            self.toast(f"Couldn't add the event: {res.get('error') if isinstance(res, dict) else res}")

    # ---------------------------------------------------------------- calendar
    def _set_cal_title(self):
        a = self._anchor
        if self.cal_mode.current == "month":
            label = a.strftime("%B %Y")
            here = (a.year, a.month) == (dt.date.today().year, dt.date.today().month)
        else:
            mon = a - dt.timedelta(days=a.weekday())
            sun = mon + dt.timedelta(days=6)
            label = (f"{mon.day} – {sun.day} {sun.strftime('%B %Y')}" if mon.month == sun.month else
                     f"{mon.day} {mon.strftime('%b')} – {sun.day} {sun.strftime('%b %Y')}")
            here = mon <= dt.date.today() <= sun
        self.cal_title.setText(label)
        self.today_btn.setEnabled(not here)

    def _mode_changed(self, m: str):
        self.cal_grid.set_mode(m)
        self._set_cal_title()

    def _shift_cal(self, delta: int):
        if delta == 0:
            self._anchor = dt.date.today()
        elif self.cal_mode.current == "month":
            m = self._anchor.month + delta
            self._anchor = dt.date(self._anchor.year + (m - 1) // 12, (m - 1) % 12 + 1, 1)
        else:
            self._anchor = self._anchor + dt.timedelta(days=7 * delta)
        self.cal_grid.set_anchor(self._anchor)
        self._set_cal_title()

    def _on_slot_click(self, slot_dt):
        self.kind.setCurrentText("Event")
        from when import clock
        when_str = f"{slot_dt:%A} {slot_dt.day} {slot_dt:%B} {clock(slot_dt, short=True).replace(' ', '').lower()}"
        self.composer.input.setText(f"Meeting on {when_str}")
        self.composer.input.setFocus()
        self.composer.input.setSelection(0, 7)
        p = self.composer.parentWidget()     # bring the composer into view if the page is scrolled past it
        while p is not None and not isinstance(p, QScrollArea):
            p = p.parentWidget()
        if p is not None:
            p.ensureWidgetVisible(self.composer, 0, 80)

    def _on_item_click(self, e):
        """Anything on the calendar opens a small menu of what you can do with it."""
        m = QMenu(self)
        head = m.addAction((e.get("title") or "Event").removeprefix("☐ ")[:48])
        head.setEnabled(False)
        m.addSeparator()
        if e.get("_task"):
            t = e["_task"]
            m.addAction("Mark done", lambda: self._complete(t))
            if task_link_chip(t):
                m.addAction("Open link / source", lambda: open_task_target(t, self))
            m.addAction("Set or edit link…", lambda: self._edit_task_link(t))
            m.addAction("Change when it's due…", lambda: self._reschedule(t))
            self._prio_menu(m.addMenu("Priority"), t)
            m.addSeparator()
            m.addAction("Delete task", lambda: self._delete_task(t)).setProperty("danger", True)
        elif e.get("_timer"):
            m.addAction(f"Cancel this {e['_timer']['kind']}", lambda: self._cancel(e["_timer"])).setProperty("danger", True)
        else:
            m.addAction("Delete event…", lambda: self._delete_event(e)).setProperty("danger", True)
        m.exec(QCursor.pos())

    # ---------------------------------------------------------------- drag to move
    @staticmethod
    def _when_word(ts: float, all_day: bool = False) -> str:
        d = dt.datetime.fromtimestamp(ts)
        day = f"{d:%a} {d.day} {d:%b}"
        return day if all_day else f"{day}, {clock(d, short=True)}"

    def _on_item_moved(self, e: dict, new_start: float, undo: bool = False):
        """An item dropped somewhere else on the calendar: save its new time (same length), with Undo."""
        title = (e.get("title") or "Event").removeprefix("☐ ")
        old_start = e["start"]
        say = f"Moved “{title[:40]}” to {self._when_word(new_start, e.get('all_day'))}" + \
              (" (this time only)." if e.get("rid") is not None else ".")
        back = (lambda: self._on_item_moved(dict(e, start=new_start, end=(e.get("end") or old_start) - old_start + new_start),
                                            old_start, undo=True))
        if e.get("_task"):
            t = e["_task"]
            store.update_todo(t["id"], due=new_start, auto_due=0, reason="" if undo else "you moved it on the calendar")
            self.toast("Moved back." if undo else say, *(() if undo else ("Undo", back)))
            self._render(True)
            return
        if e.get("_timer"):
            r = e["_timer"]
            with tdb._con() as con:
                n = con.execute("UPDATE timers SET fire_at=? WHERE id=? AND status='pending'", (new_start, r["id"])).rowcount
            if not n:
                self.toast(f"That {r['kind']} already went off, so it can't move.")
            else:
                self.toast("Moved back." if undo else say, *(() if undo else ("Undo", back)))
            self._render(True)
            return
        # a calendar event: show it in place straight away, then save (GNOME Calendar / Google sync after)
        dur = max(0.0, (e.get("end") or old_start) - old_start)
        live = next((x for x in self._events if x is e or (x.get("uid") == e.get("uid") and x.get("start") == old_start)), None)
        if live is not None:
            live["start"], live["end"] = new_start, new_start + dur
            self._render(True)
        import gcal

        def done(res):
            ok, why = res if isinstance(res, tuple) else (False, str(res))
            if ok:
                self.toast("Moved back." if undo else say, *(() if undo else ("Undo", back)))
            else:
                if live is not None:
                    live["start"], live["end"] = old_start, old_start + dur
                self.toast({"repeating": "Repeating events can't be dragged yet. Change this one in Google Calendar.",
                            "readonly": f"“{e.get('calendar', 'That calendar')}” is read-only, so its events can't move."}
                           .get(why, "Couldn't move that event. Try again in a moment."))
            self.refresh(True)
        run_bg(lambda: gcal.move_event(e.get("uid", ""), e.get("calendar", ""), new_start, new_start + dur,
                                       bool(e.get("all_day")), e.get("rid")), done)

    def _prio_menu(self, m, t):
        if task_link_chip(t):
            m.addAction("Open link / source", lambda: open_task_target(t, self))
        m.addAction("Set or edit link…", lambda: self._edit_task_link(t))
        m.addSeparator()
        for label, prio in (("Urgent: remind me 1 h, 15 min before and when due", "urgent"),
                            ("High: remind me 30 min before", "high"), ("Normal: remind me when due", "normal")):
            a = m.addAction(label, lambda p=prio: self._set_prio(t, p))
            a.setCheckable(True)
            a.setChecked((t.get("priority") or "normal") == prio)

    def _edit_task_link(self, t: dict):
        from PyQt6.QtWidgets import QInputDialog
        cur = (t.get("url") or "").strip()
        val, ok = QInputDialog.getText(self, "Task link", "Application or reference URL:", text=cur)
        if not ok:
            return
        clean = store.extract_url(val.strip()) or val.strip()
        if clean and not clean.lower().startswith(("http://", "https://")):
            clean = "https://" + clean
        store.update_todo(t["id"], url=clean)
        self.toast("Link saved on task." if clean else "Link removed.")
        self._render(True)

    # ---------------------------------------------------------------- task actions
    def _complete(self, r):
        done = store.complete_todo(todo_id=r["id"])
        if done and done.get("remote_id") and not str(done["remote_id"]).startswith(("alert:", "http")):
            import google_sync
            google_sync.complete_google_task(done["remote_id"])
        self.toast(f"Done: “{r['title']}”.", "Undo", lambda: self._reopen(r))
        self._render(True)

    def _reopen(self, r):
        with store.db() as con:
            con.execute("UPDATE todos SET done=0, completed_at=0 WHERE id=?", (r["id"],))
        self._render(True)

    def _delete_task(self, r):
        store.delete_todo(r["id"])

        def undo():
            with store.db() as con:
                con.execute("INSERT INTO todos (id, title, due, priority, done, source, remote_id, created_at, "
                            "completed_at, reason, origin) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            (r["id"], r["title"], r["due"], r["priority"], r["done"], r["source"],
                             r.get("remote_id", ""), r["created_at"], r.get("completed_at", 0),
                             r.get("reason", ""), r.get("origin", "")))
            self._render(True)
        self.toast(f"Deleted “{r['title']}”.", "Undo", undo)
        self._render(True)

    def _set_prio(self, r, prio: str):
        store.update_todo(r["id"], priority=prio, remind_count=0)
        self.toast(f"“{r['title']}” is now {PRIO_LABEL.get(prio, 'normal').lower()} priority.")
        self._render(True)

    def _reschedule(self, r):
        cur = fmt_ts(r["due"]) if r.get("due") else ""
        vals = ui.FormDialog.ask(self, "When is it due?", [
            ("when", "Due", "tomorrow 3pm, Friday, in 2 hours — leave empty for no time", False, cur)], "Save")
        if vals is None:
            return
        txt = vals["when"].strip()
        if not txt:
            store.update_todo(r["id"], due=0, auto_due=0, reason="")
            self._render(True)
            return
        w, _ = extract_when(txt)
        if not w:
            self.toast("I couldn't read that time. Try “tomorrow 3pm”.")
            return
        store.update_todo(r["id"], due=w.dt.timestamp(), auto_due=0, reason="you set this time")
        self.toast(f"Due {w.spoken()}.")
        self._render(True)

    # ---------------------------------------------------------------- actions
    def _toggle_past(self):
        self._show_past = not self._show_past
        self.past_btn.setText("Hide past" if self._show_past else "Show past")
        self._render(True)

    def _cancel(self, r):
        with tdb._con() as con:
            con.execute("UPDATE timers SET status='cancelled' WHERE id=?", (r["id"],))

        def undo():
            with tdb._con() as con:
                con.execute("UPDATE timers SET status='pending' WHERE id=?", (r["id"],))
            self._render(True)
        self.toast(f"Cancelled {r['kind']} “{r['label']}”.", "Undo", undo)
        self._render(True)

    def _stop(self, r):
        tdb.finish_alarm(r, "dismissed")
        self._render(True)

    def _snooze(self, r):
        tdb.snooze_alarm(r, config.ALARM_SNOOZE_MIN)
        self.toast(f"Snoozed for {config.ALARM_SNOOZE_MIN} minutes.")
        self._render(True)

    def _delete_event(self, e):
        if not ui.Confirm.ask(self, "Delete event?", f"“{e['title']}” on {fmt_ts(e['start'])} will be removed from "
                                                     f"{e.get('calendar', 'your calendar')}. This can't be undone.", "Delete event"):
            return
        import gcal
        run_bg(lambda: gcal.delete_event(e["uid"], e.get("calendar", "")),
               lambda ok: (self.toast("Event deleted." if ok is True else "Couldn't delete that event."), self.refresh(True)))

    # ---------------------------------------------------------------- data
    def refresh(self, force=False):
        if force or time.time() - self._loaded >= 60:
            self._loaded = time.time()
            import gcal
            if force:
                gcal._cache["t"] = 0
            now = time.time()
            run_bg(lambda: gcal.list_events(now - 7 * 86400, now + 35 * 86400), self._events_loaded)

            def fetch_tasks():
                import google_sync
                rem = gcal.list_eds_tasks()
                if google_sync.is_connected():
                    rem = rem + google_sync.fetch_google_tasks()
                return rem
            run_bg(fetch_tasks, self._tasks_loaded)
        self._render(force)

    def _tasks_loaded(self, res):
        if not isinstance(res, Exception):
            self._remote_tasks = list(res or [])
            self._render(True)

    def _events_loaded(self, events):
        if isinstance(events, Exception):
            self.toast(f"Calendar sync note: {events}")
            events = []
        self._events = list(events or [])
        self._render(True)

    def _render(self, force=False):
        tdb.init_db()
        with tdb._con() as con:
            up = [dict(r) for r in con.execute("SELECT * FROM timers WHERE status IN ('pending','ringing') ORDER BY fire_at")]
            past = [dict(r) for r in con.execute(
                "SELECT * FROM timers WHERE status NOT IN ('pending','ringing') ORDER BY fire_at DESC LIMIT 30")] \
                if self._show_past else []
        now = time.time()
        q = self.search.text().strip().lower()
        events = [e for e in self._events if (e.get("end") or e["start"]) >= now - 60]
        tasks = store.list_todos(include_done=False)
        local_titles = {t["title"].lower() for t in tasks}
        remote = [dict(t, _remote=True) for t in self._remote_tasks if t["title"].lower() not in local_titles]
        if q:
            events = [e for e in events if q in e["title"].lower()]
            tasks = [t for t in tasks if q in t["title"].lower() or q in (t.get("origin") or "").lower()]
            remote = [t for t in remote if q in t["title"].lower()]
            up = [r for r in up if q in (r["label"] or "").lower()]
        today = dt.date.today()
        end_today = dt.datetime.combine(today, dt.time(23, 59, 59)).timestamp()
        counts = {k: sum(1 for r in up if r["kind"] == k) for k in ("alarm", "timer", "reminder")}
        counts["event"] = len(events)
        counts["task"] = len(tasks) + len(remote)
        counts["all"] = len(up) + len(events) + counts["task"]
        n_today = sum(1 for e in self._events if dt.datetime.fromtimestamp(e["start"]).date() == today)
        due_today = [t for t in tasks if t["due"] and t["due"] <= end_today]
        overdue = [t for t in due_today if t["due"] < now]
        n_urg = sum(1 for t in tasks if t.get("priority") == "urgent")
        self.k_tasks.set(str(len(due_today)), f"{len(overdue)} overdue" if overdue else "Nothing overdue",
                         sub_color="bad" if overdue else "")
        self.k_urgent.set(str(n_urg), "Open urgent tasks" if n_urg else "Nothing urgent",
                          value_color="bad" if n_urg else "")
        nxt = next((e for e in events if dt.datetime.fromtimestamp(e["start"]).date() == today and e["start"] > now), None)
        self.k_today.set(str(n_today), f"Next: {nxt['title']} at {fmt_time(nxt['start'])}" if nxt else
                         f"{today:%A} {today.day} {today:%b}", tip=nxt["title"] if nxt else "")
        n_ar = counts["alarm"] + counts["reminder"]
        nxt_ar = next((r for r in up if r["kind"] in ("alarm", "reminder") and r["status"] == "pending"), None)
        self.k_alarm.set(str(n_ar), f"{counts['timer']} timer{'s' if counts['timer'] != 1 else ''} running"
                         if counts["timer"] else f"Next: {fmt_ts(nxt_ar['fire_at'])}" if nxt_ar else "None set")
        self.filter.set_counts(counts)

        f = self.filter.current
        has_timer = any(r["kind"] == "timer" for r in up)
        sig = (f, q, self._show_past, tuple((r["id"], r["status"], r["fire_at"]) for r in up), len(past),
               tuple((e.get("uid"), e["start"]) for e in self._events), int(now) // 5 if has_timer else 0,
               tuple((t["id"], t["due"], t["priority"], t["title"], t.get("url", "")) for t in tasks), len(remote), int(now) // 60)
        if sig == self._sig and not force:
            return
        self._sig = sig

        # the grid shows events plus alarms and reminders (timers are countdowns, not appointments)
        grid_items = list(self._events) + [
            {"start": r["fire_at"], "end": r["fire_at"] + 1800, "title": r["label"], "kind": r["kind"],
             "color": KIND_COL[r["kind"]], "_timer": r}
            for r in up if r["kind"] in ("alarm", "reminder")] + [
            {"start": t["due"], "end": t["due"] + 1800, "title": t["title"], "kind": "task",
             "all_day": dt.datetime.fromtimestamp(t["due"]).strftime("%H:%M") == "00:00",
             "color": _prio_col(t.get("priority")), "_task": t}
            for t in tasks if t["due"]]
        self.cal_grid.set_events(grid_items)

        ui.clear_layout(self.list)
        if f == "done":
            self._render_done(q)
            return
        ringing = [r for r in up if r["status"] == "ringing"]
        if ringing:
            sec = Section("Ringing now")
            for r in ringing:
                sec.add(Row(r["label"], "Say “stop” or “snooze”.", leading=mono_lead(fmt_time(r["fire_at"]), 84, True),
                            tone="alarm", trailing=[ui.button(f"Snooze {config.ALARM_SNOOZE_MIN} min", "", lambda _=False, x=r: self._snooze(x)),
                                                    ui.button("Stop", "primary", lambda _=False, x=r: self._stop(x))]))
            self.list.addWidget(sec)

        items = []   # (sort_ts, bucket_ts, kind, payload)
        anytime = []
        if f in ("all", "task"):
            for t in tasks + remote:
                if t.get("due"):
                    # urgent first within the same moment
                    items.append((t["due"] - (1 if t.get("priority") == "urgent" else 0), t["due"], "task", t))
                else:
                    anytime.append(t)
        if f in ("all", "event"):
            items += [(e["start"], max(e["start"], now), "event", e) for e in events]
        items += [(r["fire_at"], r["fire_at"], r["kind"], r) for r in up
                  if r["status"] != "ringing" and f in ("all", r["kind"])]
        groups: dict[str, list] = {}
        for it in sorted(items, key=lambda x: x[0]):
            groups.setdefault(bucket(it[1]), []).append(it)
        n_shown = len(items) + len(anytime)
        self.agenda_note.setText(f"{n_shown} coming up" if n_shown else "")
        for name in BUCKETS:
            rows = groups.get(name)
            if rows:
                self._group(name, [self._task_row(x, name) if kind == "task" else
                                   self._event_row(x, name) if kind == "event" else self._timer_row(x, name)
                                   for _ts, _b, kind, x in rows], C["bad"] if name == "Overdue" else "")
        if anytime:
            anytime.sort(key=lambda x: ({"urgent": 0, "high": 1}.get(x.get("priority"), 2), -x.get("created_at", 0)))
            self._group("Anytime", [self._task_row(t, "Anytime") for t in anytime])

        if not items and not ringing and not anytime:
            what = {"all": "tasks, events, alarms, reminders or timers", "task": "tasks", "event": "events", "alarm": "alarms",
                    "timer": "timers", "reminder": "reminders"}[f]
            self.list.addWidget(EmptyState(KIND_ICON.get(f, "calendar"), f"No {what} coming up",
                                           "Pick a type above and type one in, or ask Delilah: “add pay rent tomorrow, urgent”, “wake me up at 6:30”, "
                                           "“remind me to call Mum at 5”, “lunch with Ada Friday 1pm”."))
        past = [r for r in past if f in ("all", r["kind"])]
        if past:
            self._group("Past", [{
                "title": r["label"], "icon": KIND_ICON[r["kind"]], "color": "mute",
                "sub": f"{day_name(dt.datetime.fromtimestamp(r['fire_at']).date())} · {r['kind'].capitalize()}",
                "right": fmt_time(r["fire_at"]), "pill": (r["status"].capitalize(), STATUS_COL.get(r["status"], C["dim"])),
            } for r in past])

    def _group(self, name: str, rows: list[dict], color: str = ""):
        """A day heading and its rows, inside the agenda card."""
        h = QHBoxLayout()
        h.setContentsMargins(8, 12, 8, 0)
        h.setSpacing(8)
        lbl = text(name, "micro")
        if color:
            lbl.setStyleSheet(f"color: {color};")
        h.addWidget(lbl)
        h.addWidget(text(str(len(rows)), "faint"))
        h.addStretch()
        self.list.addLayout(h)
        more = len(rows) - self.LATER_ROWS if name == "Later" and not self._later_open and not self.search.text() else 0
        lst = kit.ItemList(col_w=84, clickable=False)
        lst.set_rows(rows[:self.LATER_ROWS] if more > 2 else rows)
        lst.action.connect(self._row_action)
        self.list.addWidget(lst)
        if more > 2:     # the far future stays folded so the next few days are what you see
            b = ui.button(f"Show {more} more", "ghost", self._open_later)
            self.list.addWidget(b, 0, Qt.AlignmentFlag.AlignLeft)

    def _open_later(self):
        self._later_open = True
        self._render(True)

    def _row_action(self, key: str, data):
        kind, x = data
        if kind == "task":
            if key == "link":
                open_task_target(x, self)
            elif key == "check":
                self._complete(x)
            elif key == "when":
                self._reschedule(x)
            elif key == "prio":
                m = QMenu(self)
                self._prio_menu(m, x)
                m.exec(QCursor.pos())
            elif key == "del":
                self._delete_task(x)
        elif kind == "done":
            (self._reopen if key == "check" else self._delete_task)(x)
        elif kind == "event":
            self._delete_event(x)
        else:
            self._cancel(x)

    def _render_done(self, q: str):
        with store.db() as con:
            rows = [dict(r) for r in con.execute(
                "SELECT * FROM todos WHERE done=1 ORDER BY completed_at DESC LIMIT 200")]
        rows = [r for r in rows if not q or q in r["title"].lower()]
        self.agenda_note.setText(f"{len(rows)} completed" if rows else "")
        if not rows:
            self.list.addWidget(EmptyState("todo", "Nothing completed yet", "Tasks you tick off appear here."))
            return
        self._group("Completed", [{
            "title": r["title"], "check": "done", "color": "good", "data": ("done", r),
            "sub": f"Completed {fmt_ts(r['completed_at'])}" if r.get("completed_at") else "Completed",
            "actions": [("trash", "Delete", "del")],
        } for r in rows])

    def _task_row(self, t: dict, group: str) -> dict:
        remote = bool(t.get("_remote"))
        due = t.get("due") or 0
        has_time = due and dt.datetime.fromtimestamp(due).strftime("%H:%M") != "00:00"
        late = bool(due and due < time.time())
        meta = ["Task"]
        if due and group in ("This week", "Later", "Overdue"):
            meta.insert(0, day_name(dt.datetime.fromtimestamp(due).date()))
        if late:
            mins = int((time.time() - due) // 60)
            meta.append(f"overdue {mins} min" if mins < 120 else f"overdue {mins // 60} h" if mins < 2880
                        else f"overdue {mins // 1440} days")
        if t.get("origin"):
            meta.append(f"from {t['origin']}")
        elif t.get("source") and t["source"] not in ("local",):
            meta.append(t["source"])
        if t.get("auto_due"):
            meta.append("time picked by Delilah")
        elif t.get("reason"):
            meta.append(t["reason"] if t["reason"].startswith("Delilah") else f"why: {t['reason']}")
        row = {"title": t["title"], "sub": " · ".join(meta), "sub_color": "bad" if late else "",
               "color": _prio_col(t.get("priority")), "data": ("task", t),
               "right": fmt_time(due) if has_time else "All day" if due else "",
               "tip": (f"Due {fmt_ts(due) if due else 'anytime'}" + (f"\n{t['reason']}" if t.get("reason") else ""))}
        if t.get("priority") in PRIO_LABEL:
            row["pill"] = (PRIO_LABEL[t["priority"]], _prio_col(t["priority"]))
        lc = task_link_chip(t)
        if lc:
            row["link_chip"] = lc
        if remote:
            row["icon"] = "todo"
        else:
            row["check"] = True
            acts = [("clock", "Change when it's due", "when"), ("more", "Link & priority", "prio"),
                    ("trash", "Delete task", "del")]
            if lc:
                acts.insert(0, (lc[2], lc[1], "link"))
            row["actions"] = acts
        return row

    def _event_row(self, e, group: str) -> dict:
        meta = ["Event"]
        if group in ("This week", "Later"):
            meta.insert(0, day_name(dt.datetime.fromtimestamp(e["start"]).date()))
        if not e.get("all_day") and e.get("end"):
            meta.append(f"until {fmt_time(e['end'])}")
        if e.get("location"):
            meta.append(e["location"])
        if e.get("calendar"):
            meta.append(e["calendar"])
        return {"title": e["title"], "sub": " · ".join(meta), "icon": KIND_ICON["event"], "color": KIND_COL["event"],
                "right": "All day" if e.get("all_day") else fmt_time(e["start"]), "data": ("event", e),
                "actions": [("trash", "Delete event", "del")]}

    def _timer_row(self, r, group: str) -> dict:
        if r["kind"] == "timer":
            meta = f"Timer · {fmt_duration(max(0, r['fire_at'] - time.time()))} left"
        else:
            meta = r["kind"].capitalize()
            if r["repeat"]:
                meta += f" · repeats {r['repeat']}"
            if group in ("This week", "Later"):
                meta = f"{day_name(dt.datetime.fromtimestamp(r['fire_at']).date())} · " + meta
        if r["snoozes"]:
            meta += f" · snoozed {r['snoozes']}×"
        return {"title": r["label"], "sub": meta, "icon": KIND_ICON[r["kind"]], "color": KIND_COL[r["kind"]],
                "right": fmt_time(r["fire_at"]), "data": (r["kind"], r),
                "actions": [("trash", f"Cancel this {r['kind']}", "del")]}
