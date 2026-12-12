"""Shared helpers for the Hub pages: page template, background jobs, formatting, settings file I/O."""
import paths
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, pyqtSignal
from PyQt6.QtWidgets import QBoxLayout, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

import config
import ui_kit as ui
from ui_kit import ACCENT, C, IconButton, text
from when import clock, extract_when


LOG_PATH = paths.log_file()
MONO_FONT = ui.MONO_FONT

# kept for compatibility with older helpers / pages
COL = {"bg": C["bg"], "card": C["surface"], "line": C["line"], "text": C["text"], "dim": C["dim"], "mute": C["mute"],
       "good": C["good"], "bad": C["bad"], "warn": C["warn"], "alarm": C["alarm"], "info": C["info"]}
ROUTE_COL = {"skill": C["good"], "agent": ACCENT, "rule": C["info"], "calc": C["info"],
             "cache": C["mute"], "router": ACCENT, "routine": C["warn"]}
KIND_COL = {"alarm": C["alarm"], "timer": C["info"], "reminder": C["warn"], "event": ACCENT}
KIND_ICON = {"alarm": "alarms", "timer": "timer", "reminder": "bell", "event": "calendar"}
STATUS_COL = {"pending": C["dim"], "ringing": C["alarm"], "done": C["good"], "dismissed": C["good"],
              "missed": C["warn"], "cancelled": C["mute"]}


# ---------------------------------------------------------------------- helpers
def assistant_running() -> bool:
    """True if the assistant holds its single-instance lock (works on Linux, Windows, and macOS)."""
    if sys.platform == "win32":
        lock = paths.cache("voice-assistant.lock")
        try:
            pid = int(lock.read_text().split()[0])
            import psutil
            return psutil.pid_exists(pid)
        except Exception:
            return paths.cache("delilah-cmd.tcp.json").is_file()
    lock = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "voice-assistant.lock"
    try:
        pid = int(lock.read_text().split()[0])
        if sys.platform == "darwin":
            os.kill(pid, 0)
            return True
        return "assistant.py" in Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="ignore")
    except Exception:
        return False


def fmt_time(ts: float) -> str:
    return clock(dt.datetime.fromtimestamp(ts))


def day_name(d: dt.date) -> str:
    today = dt.date.today()
    if d == today:
        return "Today"
    if d == today + dt.timedelta(days=1):
        return "Tomorrow"
    if d == today - dt.timedelta(days=1):
        return "Yesterday"
    if 0 < (d - today).days < 7:
        return d.strftime("%A")
    return f"{d:%a} {d.day} {d:%b}"


def fmt_ts(ts: float, with_day=True) -> str:
    d = dt.datetime.fromtimestamp(ts)
    return f"{day_name(d.date())} {fmt_time(ts)}" if with_day else fmt_time(ts)


def bucket(ts: float) -> str:
    """Overdue / Today / Tomorrow / This week / Later, for grouping lists by when."""
    d = dt.datetime.fromtimestamp(ts)
    today = dt.date.today()
    if d < dt.datetime.now() - dt.timedelta(minutes=1):
        return "Overdue"
    if d.date() == today:
        return "Today"
    if d.date() == today + dt.timedelta(days=1):
        return "Tomorrow"
    if (d.date() - today).days < 7:
        return "This week"
    return "Later"


BUCKETS = ["Overdue", "Today", "Tomorrow", "This week", "Later"]


class _Sig(QObject):
    done = pyqtSignal(object)


class Job(QRunnable):
    """Run fn in the thread pool, deliver the result on the UI thread."""
    def __init__(self, fn, cb):
        super().__init__()
        self.fn, self.sig = fn, _Sig()
        self.sig.done.connect(cb)

    def run(self):
        try:
            res = self.fn()
        except Exception as e:
            res = e
        try:
            self.sig.done.emit(res)
        except RuntimeError:
            pass  # window closed meanwhile


_JOBS = []


def run_bg(fn, cb):
    j = Job(fn, cb)
    j.setAutoDelete(False)
    _JOBS.append(j)
    if len(_JOBS) > 64:
        del _JOBS[:32]
    QThreadPool.globalInstance().start(j)


def send_to_delilah(txt: str) -> bool:
    """Hand a typed command to the running Delilah (so it shows on her overlay and she speaks it).
    False when she isn't running."""
    from PyQt6.QtNetwork import QLocalSocket
    sk = QLocalSocket()
    sk.connectToServer("delilah-cmd")
    if not sk.waitForConnected(600):
        return False
    sk.write(txt.encode("utf-8"))
    sk.flush()      # usually writes everything at once; then there's nothing left to wait for
    ok = sk.bytesToWrite() == 0 or sk.waitForBytesWritten(600)
    sk.disconnectFromServer()
    return ok


# compatibility shims for pages that still use the older helper names (Browser)
def label(t, obj=None, wrap=None):
    role = {"dim": "small", "h2": "heading", "h1": "display", "sub": "desc"}.get(obj or "", obj or "body")
    return text(t, role, bool(wrap) if wrap is not None else role in ("small", "desc"))


def button(t, obj=None, cb=None, ico=None):
    if not t and ico:
        return IconButton(ico, "", cb, size=32)
    return ui.button(t, obj or "", cb, ico)


def card(*widgets, layout=None):
    f = QFrame()
    f.setObjectName("panel")
    lay = layout or QVBoxLayout()
    lay.setContentsMargins(18, 16, 18, 16)
    lay.setSpacing(8)
    for w in widgets:
        lay.addWidget(w) if isinstance(w, QWidget) else lay.addLayout(w)
    f.setLayout(lay)
    return f


def panel(title: str = "", right: QWidget | None = None, pad: int = 6):
    """Panel with an optional header row. Returns (frame, body layout)."""
    f = QFrame()
    f.setObjectName("panel")
    v = QVBoxLayout(f)
    v.setContentsMargins(pad, pad, pad, pad)
    v.setSpacing(4)
    if title:
        h = QHBoxLayout()
        h.setContentsMargins(12, 8, 6, 4)
        h.addWidget(text(title, "heading"))
        h.addStretch()
        if right is not None:
            h.addWidget(right)
        v.addLayout(h)
    body = QVBoxLayout()
    body.setSpacing(1)
    v.addLayout(body)
    return f, body


def mono_lead(t: str, width: int = 76, strong: bool = False) -> QLabel:
    lb = text(t, "monoStrong" if strong else "mono")
    lb.setFixedWidth(width)
    return lb


# ---------------------------------------------------------------------- page template
class Page(QWidget):
    """Title + description on the left, actions on the right, body below. Pages start at the left edge
    and use the whole width of the window."""
    title = ""
    subtitle = ""
    wide = False
    scrolls = True

    def __init__(self):
        super().__init__()
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.column = QWidget()
        self.column.setMinimumWidth(0)
        self.column.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        outer.addWidget(self.column, 1)
        col = QVBoxLayout(self.column)
        col.setContentsMargins(40, 30, 40, 40)
        col.setSpacing(22)
        self._col = col
        top = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        top.setSpacing(16)
        self._top = top
        head = QVBoxLayout()
        head.setSpacing(4)
        self.h1 = text(self.title, "display")
        head.addWidget(self.h1)
        self.sub = text(self.subtitle, "desc", wrap=True)
        self.sub.setVisible(bool(self.subtitle))
        head.addWidget(self.sub)
        top.addLayout(head, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        top.addLayout(self.actions)
        top.setAlignment(self.actions, Qt.AlignmentFlag.AlignTop)
        col.addLayout(top)
        self.body = QVBoxLayout()
        self.body.setSpacing(18)
        col.addLayout(self.body, 1)

    ACTION_H = 44

    def _tidy_actions(self):
        """Every header action the same height, centred on one line: pill buttons, round icon
        buttons and dropdowns all line up whatever each page puts there."""
        h = self.ACTION_H
        for i in range(self.actions.count()):
            it = self.actions.itemAt(i)
            wd = it.widget()
            if wd is None or wd.property("_tidied"):
                continue
            wd.setProperty("_tidied", True)
            if isinstance(wd, ui.IconButton):
                wd.setFixedSize(h, h)
            else:
                if isinstance(wd, QPushButton):     # style first: the theme's min-height would undo the size
                    # scoped to the button itself: a bare rule would also squash its dropdown menu
                    own = wd.styleSheet()
                    size = f"min-height: {h - 2}px; max-height: {h - 2}px; border-radius: {h // 2}px;"
                    wd.setStyleSheet(f"{own} QPushButton {{ {size} }}" if "{" in own
                                     else f"QPushButton {{ {own} {size} }}")
                wd.setFixedHeight(h)
            self.actions.setAlignment(wd, Qt.AlignmentFlag.AlignVCenter)

    def showEvent(self, e):
        super().showEvent(e)
        self._tidy_actions()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        w = self.width()
        side = 40 if w >= 960 else 24 if w >= 620 else 14
        self._col.setContentsMargins(side, 24 if w >= 620 else 16, side, 40)
        # header actions drop under the title whenever they would leave less than 340px for the title & subtitle
        act_w = self.actions.sizeHint().width() if self.actions.count() else 0
        min_row_w = max(680, act_w + 340 + 2 * side)
        want = QBoxLayout.Direction.TopToBottom if w < min_row_w else QBoxLayout.Direction.LeftToRight
        if self._top.direction() != want:
            self._top.setDirection(want)
            self._top.setAlignment(self.actions, Qt.AlignmentFlag.AlignLeft if want == QBoxLayout.Direction.TopToBottom
                                   else Qt.AlignmentFlag.AlignTop)

    def refresh(self):
        pass

    def toast(self, msg, action="", cb=None):
        ui.toast(self, msg, action, cb)


# ---------------------------------------------------------------------- Overview
def _centered(w: QWidget) -> QHBoxLayout:
    """Centre a max-width widget while letting it grow up to that width."""
    w.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    h = QHBoxLayout()
    h.setContentsMargins(0, 0, 0, 0)
    h.addStretch(1)
    h.addWidget(w, 100)
    h.addStretch(1)
    return h


_NAME_CACHE: list[str] = []


def _first_name() -> str:
    """First name from ~/.config/delilah/profile.md ('- Name: …'), or ''."""
    try:
        import persona
        return persona.user_name()
    except Exception:
        return ""


def _fmt_compact(sec: float) -> str:
    m = max(0, int(round(sec / 60.0)))
    if m < 1:
        return f"{max(1, int(round(sec)))}s"
    if m < 60:
        return f"{m}m"
    h, rem = divmod(m, 60)
    return f"{h}h {rem}m" if rem else f"{h}h"


# ---------------------------------------------------------------------- To-Do
def task_link_chip(t: dict) -> tuple[str, str, str] | None:
    """Return (chip_label, tooltip, icon_name) for a task's link or origin chat/email, or None."""
    import store
    url = (t.get("url") or "").strip() or store.extract_url(t.get("title", ""))
    if url:
        lbl = store.short_url_label(url)
        return (lbl, f"Open {url}", "mail_open" if lbl == "Open email" else "open")
    origin = (t.get("origin") or "").strip()
    src = (t.get("source") or "").strip().lower()
    if src == "email" or origin.lower().startswith("gmail"):
        parts = [p.strip() for p in origin.split("·") if p.strip()]
        who = parts[-1] if len(parts) > 1 else ""
        return ("Open email", f"Find email from {who or 'sender'} in Gmail", "mail_open")
    if origin:
        app_part = origin.split("·", 1)[0].strip()
        if any(k in app_part.lower() for k in ("whatsapp", "telegram", "slack", "discord", "signal")):
            short_app = app_part.split()[0]
            return (f"Open {short_app}", f"Open {origin} to view original message & link", "chat")
    return None


def open_task_target(t: dict, widget=None):
    """Open a task's direct URL in browser, or jump to its source email/chat app."""
    import urllib.parse
    import paths
    import store
    url = (t.get("url") or "").strip() or store.extract_url(t.get("title", ""))
    if url:
        paths.open_url_or_path(url)
        return
    origin = (t.get("origin") or "").strip()
    src = (t.get("source") or "").strip().lower()
    parts = [p.strip() for p in origin.split("·") if p.strip()]
    who = parts[-1] if len(parts) > 1 else ""
    if src == "email" or origin.lower().startswith("gmail"):
        q = urllib.parse.quote(who or t.get("title", ""))
        g_url = f"https://mail.google.com/mail/u/0/#search/{q}"
        paths.open_url_or_path(g_url)
        return
    if origin:
        app_name = parts[0]
        try:
            import apps
            idx = apps.AppIndex()
            matched, _ = idx.match(app_name)
            if not matched:
                matched, _ = idx.match(app_name.split()[0])
            if matched:
                if not apps.focus_running_app(matched):
                    apps.launch(matched)
                if widget is not None and hasattr(widget, "toast") and who:
                    widget.toast(f"Opened {app_name} — check “{who}” for the link")
                return
        except Exception:
            pass
    if widget is not None and hasattr(widget, "toast"):
        widget.toast("No link attached yet — use ⋮ → Set link to add one.")


def _parse_task(t: str):
    """'Send invoice to Ada tomorrow 5pm !high' -> (title, due_ts, priority, preview)."""
    import store
    found_url = store.extract_url(t)
    t_clean = t
    if found_url:
        # Remove raw URL from display title while keeping it as task url
        for tok in t.split():
            if store.extract_url(tok):
                t_clean = t_clean.replace(tok, " ").strip()
    prio = "high" if re.search(r"(?:^|\s)!(?:high|h|!)\b|\s!$", t_clean, re.I) else "normal"
    if re.search(r"(?:^|\s)!(?:urgent|u)\b|\b(?:urgent|asap)\b", t_clean, re.I):
        prio = "urgent"
    t2 = re.sub(r"(?:^|\s)!(?:urgent|high|h|u|!)?\b|\b(?:urgent|asap)\b", " ", t_clean, flags=re.I).strip()
    w, rest = extract_when(t2)
    title = (rest if w else t2).strip(" ,.") or t2 or found_url
    title = title[:1].upper() + title[1:]
    due = w.dt.timestamp() if w else 0.0
    bits = []
    if w:
        bits.append(w.spoken() if w.has_time else day_name(w.dt.date()))
    if prio == "high":
        bits.append("high priority")
    if prio == "urgent":
        bits.append("urgent · reminders before")
    if found_url:
        bits.append(f"link: {store.short_url_label(found_url)}")
    return title, due, prio, " · ".join(bits)


def _reveal_settings(widget):
    """GNOME opens Settings *under* the focused Hub (background launches can't take focus).
    Without Delilah's shell extension to raise it, step the Hub aside so Settings shows."""
    if not sys.platform.startswith("linux"):
        return
    import gcal

    def _go():
        if not gcal.can_raise_windows():
            win = widget.window()
            if win is not None:
                win.showMinimized()
    QTimer.singleShot(1500, _go)


def open_google_connect_sheet(widget, on_changed=None):
    """Cross-platform Google account setup sheet (Gmail App Password + Google Calendar iCal / OAuth2,
    plus 1-click GNOME Online Accounts shortcut on Linux GNOME desktops)."""
    from PyQt6.QtWidgets import QFileDialog, QHBoxLayout, QLineEdit, QVBoxLayout
    import gcal
    import google_account
    import google_sync
    import paths

    while True:
        d = ui.Sheet(
            widget,
            "Connect Google account",
            "Link Gmail (for Inbox & Finance) and Google Calendar. Everything stays 100% local on this "
            f"{paths.os_label()} computer — Gmail is opened read-only and nothing is ever sent automatically.",
            ico="mail",
            confirm="Connect & Verify",
            cancel="Close",
            width=540,
            scroll=500,
        )

        # Connected accounts summary
        local_rows = google_account.local_accounts()
        goa_rows = google_account._list_goa_accounts() if google_account.has_gnome_online_accounts() else []
        oa_on = google_sync.is_connected()
        oa_email = google_sync.connected_email() if oa_on else ""

        removed_email: list[str] = []
        disconnected_oa: list[bool] = []
        opened_goa: list[bool] = []
        ran_oauth: list[bool] = []

        if local_rows or goa_rows or oa_on:
            d.add_group("Connected accounts")
            for r in local_rows:
                row = QHBoxLayout()
                row.setSpacing(8)
                col = QVBoxLayout()
                col.setSpacing(1)
                col.addWidget(ui.text(r["email"], "body"))
                tags = []
                if r.get("app_password"):
                    tags.append("Gmail & Finance")
                if r.get("ical_url"):
                    tags.append("Google Calendar (iCal)")
                col.addWidget(ui.text(" · ".join(tags) or "Saved locally", "sheethint"))
                row.addLayout(col, 1)
                row.addWidget(ui.IconButton(
                    "trash",
                    f"Disconnect {r['email']}",
                    lambda _=False, em=r["email"]: (removed_email.append(em), d.reject()),
                    size=30,
                ))
                d.form.addLayout(row)
            if oa_on:
                row = QHBoxLayout()
                row.setSpacing(8)
                col = QVBoxLayout()
                col.setSpacing(1)
                col.addWidget(ui.text(oa_email or "Google OAuth account", "body"))
                col.addWidget(ui.text("Google Calendar, Tasks & Gmail (OAuth2)", "sheethint"))
                row.addLayout(col, 1)
                row.addWidget(ui.IconButton(
                    "trash",
                    "Disconnect Google OAuth",
                    lambda _=False: (disconnected_oa.append(True), d.reject()),
                    size=30,
                ))
                d.form.addLayout(row)
            for g in goa_rows:
                d.add_note(f"● {g['email']}  (linked via GNOME Online Accounts)")

        # Linux GNOME 1-click option when available
        if google_account.has_gnome_online_accounts():
            d.add_group("GNOME Online Accounts (1-click on Linux)")
            grow = QHBoxLayout()
            grow.addWidget(ui.button(
                "Open GNOME Online Accounts",
                "ghost",
                lambda: (opened_goa.append(True), d.reject()),
                ico="open",
            ))
            grow.addStretch()
            d.form.addLayout(grow)

        # Direct cross-platform Gmail + Calendar setup (works on macOS, Windows, Linux with zero cloud keys)
        prefill = local_rows[0] if local_rows else {}
        d.add_group(
            "Gmail & Calendar (works on macOS, Windows & Linux)",
            ui.button(
                "Create App Password ↗",
                "ghost",
                lambda: paths.open_url_or_path("https://myaccount.google.com/apppasswords"),
            ),
        )
        d.add_text(
            "email",
            "Google / Gmail address",
            "name@example.com",
            value=prefill.get("email", ""),
            required="Enter your Gmail address.",
        )
        pw_in = d.add_text(
            "app_password",
            "16-character Google App Password",
            "abcd efgh ijkl mnop" if not prefill.get("app_password") else "Saved (leave blank to keep current)",
            hint="Click 'Create App Password ↗' above (requires 2-Step Verification on your Google Account), "
                 "name it 'Delilah', and paste the 16-letter code here.",
        )
        pw_in.setEchoMode(QLineEdit.EchoMode.Password)

        cal_btn_row = QHBoxLayout()
        cal_btn_row.addWidget(ui.button(
            "Open Google Calendar Settings ↗",
            "ghost",
            lambda: paths.open_url_or_path("https://calendar.google.com/calendar/u/0/r/settings"),
        ))
        cal_btn_row.addStretch()
        d.add_group("Google Calendar sync (optional)")
        d.form.addLayout(cal_btn_row)
        d.add_text(
            "ical_url",
            "Secret address in iCal format",
            "https://calendar.google.com/calendar/ical/.../basic.ics",
            value=prefill.get("ical_url", ""),
            hint="In Google Calendar Settings → click your calendar on the left → scroll to 'Integrate calendar' → "
                 "copy 'Secret address in iCal format' so Delilah can read your schedule.",
        )

        # Optional two-way OAuth Desktop Client JSON flow for power users
        d.add_group("Two-way OAuth2 (optional advanced)")
        oa_row = QHBoxLayout()
        oa_row.setSpacing(8)

        def _pick_and_run_oauth():
            fn, _ = QFileDialog.getOpenFileName(
                d, "Select Google OAuth Desktop Client JSON", str(Path.home()), "JSON files (*.json)"
            )
            if not fn:
                return
            ok, msg = google_sync.import_client_secrets(fn)
            if not ok:
                ui.toast(widget, msg)
                return
            ran_oauth.append(True)
            d.reject()

        if google_sync.CREDS_PATH.is_file():
            oa_row.addWidget(ui.button(
                "Sign in with Browser (OAuth)",
                "ghost",
                lambda: (ran_oauth.append(True), d.reject()),
                ico="open",
            ))
        oa_row.addWidget(ui.button("Import OAuth client JSON…", "ghost", _pick_and_run_oauth))
        oa_row.addStretch()
        d.form.addLayout(oa_row)

        d.fit()
        vals = d.ask()

        if removed_email:
            google_account.remove_local_account(removed_email[0])
            ui.toast(widget, f"Disconnected {removed_email[0]}.")
            if on_changed:
                on_changed()
            continue
        if disconnected_oa:
            google_sync.disconnect_oauth()
            ui.toast(widget, "Disconnected Google OAuth.")
            if on_changed:
                on_changed()
            continue
        if opened_goa:
            gcal.connect_google()
            _reveal_settings(widget)
            ui.toast(widget, "GNOME Online Accounts opened — choose Google and sign in.")
            if on_changed:
                on_changed()
            return
        if ran_oauth:
            ui.toast(widget, "Finish Google sign-in in your browser…")

            def _oa_done(res):
                if isinstance(res, Exception):
                    ui.toast(widget, f"Google OAuth failed: {res}")
                    return
                ok, msg = res
                ui.toast(widget, msg)
                if ok and on_changed:
                    on_changed()

            run_bg(google_sync.connect_interactive, _oa_done)
            return
        if not vals:
            return

        ui.toast(widget, f"Verifying {vals['email']}…")

        def _verify_and_save():
            return google_account.save_local_account(
                vals["email"],
                app_password=vals.get("app_password", ""),
                ical_url=vals.get("ical_url", ""),
                verify_imap=True,
            )

        def _saved(res):
            if isinstance(res, Exception):
                ui.toast(widget, f"Couldn't connect Google account: {res}")
                return
            ok, msg = res
            ui.toast(widget, msg)
            if ok and on_changed:
                on_changed()

        run_bg(_verify_and_save, _saved)
        return


def _apply_notif_mode_choice(widget, mode_key: str, on_done=None):
    import notifications
    m = notifications.set_notification_mode(mode_key)
    save_user_config_keys({"notification_mode": f"notification_mode = {json.dumps(m)}"})
    title = next((t for k, t, _ in notifications.NOTIFICATION_MODES if k == m), m)
    if on_done:
        on_done()
    ui.toast(widget, f"Notification mode: {title} (active immediately)")


_NOTIF_ICONS = {
    "read_only": "speak",
    "urgent_only": "bell",
    "answer_very_urgent": "spark",
    "answer_urgent": "edit",
    "read_and_respond": "reply",
    "answer_all": "check",
    "ignore": "bell_off",
}


def _build_notif_mode_buttons(box: QVBoxLayout, parent_widget, on_selected, surface: str = "card"):
    """Notification mode as a dropdown that opens in place. Closed, it shows only the chosen mode;
    clicking it reveals the others below, and picking one applies it and closes the list.
    surface="raised" inside a white panel (Settings)."""
    import notifications
    ui.clear_layout(box)
    cur = notifications.get_notification_mode()
    modes = list(notifications.NOTIFICATION_MODES)
    if cur not in {k for k, _t, _d in modes}:
        cur = modes[0][0]
    modes.sort(key=lambda m: m[0] != cur)             # the chosen one first, the rest in their usual order
    lst = QVBoxLayout()
    lst.setSpacing(6)
    others: list[QFrame] = []
    chevron = QLabel()
    hint = text("", "optiondesc")
    state = {"open": False}

    def set_open(on: bool):
        state["open"] = on
        for r in others:
            r.setVisible(on)
        chevron.setPixmap(ui.icon("chev_up" if on else "chev_down", C["sel_ink"], 18).pixmap(18, 18))
        hint.setText("Choose how Delilah handles notifications" if on else f"{len(others)} other modes")
        head.setToolTip("Hide the other modes" if on else "Show the other modes")

    for mkey, mtitle, mdesc in modes:
        active = mkey == cur
        row = QFrame()
        row.setObjectName("optiontile")
        row.setProperty("active", "true" if active else "false")
        row.setProperty("surface", surface)
        row.setCursor(Qt.CursorShape.PointingHandCursor)
        row.setFocusPolicy(Qt.FocusPolicy.TabFocus)         # Tab to it, Space or Enter to use it
        h = QHBoxLayout(row)
        h.setContentsMargins(12, 10, 16, 10)
        h.setSpacing(12)
        ic = QLabel()
        ic.setObjectName("optionicon")
        ic.setFixedSize(34, 34)
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ic.setPixmap(ui.icon(_NOTIF_ICONS.get(mkey, "bell"), C["sel_ink"] if active else C["dim"], 16).pixmap(16, 16))
        h.addWidget(ic)
        tv = QVBoxLayout()
        tv.setSpacing(1)
        tv.addWidget(text(mtitle.replace(" (Default)", ""), "optiontitle"))
        tv.addWidget(text(mdesc, "optiondesc", wrap=True))
        h.addLayout(tv, 1)
        if active:
            head = row
            h.addWidget(hint)
            chevron.setFixedSize(20, 20)
            h.addWidget(chevron)
            act = lambda: set_open(not state["open"])
        else:
            others.append(row)
            act = lambda k=mkey: _apply_notif_mode_choice(parent_widget, k, on_selected)   # rebuilds, closed
        for w in row.findChildren(QLabel):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        def _click(e, fn=act, r=row):
            if e.button() == Qt.MouseButton.LeftButton and r.rect().contains(e.position().toPoint()):
                fn()

        def _key(e, fn=act, r=row):
            if e.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                fn()
            elif e.key() == Qt.Key.Key_Escape and state["open"]:
                set_open(False)
                head.setFocus()
            else:
                QFrame.keyPressEvent(r, e)

        row.mouseReleaseEvent = _click
        row.keyPressEvent = _key
        lst.addWidget(row)
    box.addLayout(lst)
    set_open(False)


def _sync_theme_globals():
    global ACCENT
    ACCENT = C["accent"]
    # every page module imported its own ACCENT: point them all at the new theme colour
    for name, mod in list(sys.modules.items()):
        if (name in ("__main__", "hub") or name.startswith("hub_pages.")) and "ACCENT" in vars(mod):
            mod.ACCENT = ACCENT
    COL.update({"bg": C["bg"], "card": C["surface"], "line": C["line"], "text": C["text"], "dim": C["dim"],
                "mute": C["mute"], "good": C["good"], "bad": C["bad"], "warn": C["warn"], "alarm": C["alarm"], "info": C["info"]})
    ROUTE_COL.update({"skill": C["good"], "agent": ACCENT, "rule": C["info"], "calc": C["info"],
                      "cache": C["mute"], "router": ACCENT, "routine": C["warn"]})
    KIND_COL.update({"alarm": C["alarm"], "timer": C["info"], "reminder": C["warn"], "event": ACCENT})
    STATUS_COL.update({"pending": C["dim"], "ringing": C["alarm"], "done": C["good"], "dismissed": C["good"],
                       "missed": C["warn"], "cancelled": C["mute"]})


def _toml_open(text_: str, depth: int = 0, quote: str = "") -> tuple[int, str]:
    """Scan one line of TOML: how many [ { are still open after it, and which multi-line string
    (if any) it leaves open. Lets the writers below treat a value spread over lines as one thing."""
    i, n = 0, len(text_)
    while i < n:
        ch = text_[i]
        if quote:
            if text_.startswith(quote, i):
                i += len(quote)
                quote = ""
                continue
            if ch == "\\" and quote == '"""':
                i += 1
        elif text_.startswith('"""', i) or text_.startswith("'''", i):
            quote = text_[i:i + 3]
            i += 3
            continue
        elif ch in "\"'":
            j = i + 1
            while j < n and text_[j] != ch:
                j += 2 if (text_[j] == "\\" and ch == '"') else 1
            i = j
        elif ch == "#":
            break
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        i += 1
    return max(0, depth), quote


def _rewrite_user_config(updates: dict[str, str | None]):
    """Set (value = a full `key = …` line) or remove (value = None) top-level keys in the user's
    config.toml. Comments, tables and every other key are kept as they are. A value that runs over
    several lines is replaced whole. The result is parsed before anything is written, and the file is
    swapped in atomically, so a bad save can never leave a broken settings file behind."""
    import tomllib
    p = config.USER_CONFIG
    p.parent.mkdir(parents=True, exist_ok=True)
    raw = p.read_text() if p.exists() else USER_CONFIG_TEMPLATE
    lines = raw.splitlines()
    out: list[str] = []
    seen: set[str] = set()
    in_table = False
    i = 0

    def pending() -> list[str]:
        add = [ln for k, ln in updates.items() if ln is not None and k not in seen]
        seen.update(k for k, ln in updates.items() if ln is not None)
        return add

    while i < len(lines):
        ln = lines[i]
        st = ln.strip()
        if st.startswith("[") and not in_table:
            add = pending()                         # new keys go above the first table
            if add:
                while out and not out[-1].strip():
                    out.pop()
                out.extend(add + [""])
            in_table = True
        if not in_table:
            m = re.match(r"^(#\s*)?([A-Za-z0-9_-]+)\s*=(.*)$", st)
            key = m.group(2).lower() if m else ""
            hit = next((k for k in updates if k.lower() == key), None)
            commented = bool(m and m.group(1))
            if hit is not None and not (commented and (updates[hit] is None or hit in seen)):
                if not commented:                   # swallow the rest of a multi-line value
                    depth, quote = _toml_open(m.group(3))
                    while (depth or quote) and i + 1 < len(lines):
                        i += 1
                        depth, quote = _toml_open(lines[i], depth, quote)
                if updates[hit] is not None and hit not in seen:
                    out.append(updates[hit])
                    seen.add(hit)
                i += 1
                continue
        out.append(ln)
        i += 1
    out.extend(pending())
    new = "\n".join(out).rstrip() + "\n"
    try:
        data = tomllib.loads(new)
    except Exception as e:
        raise ValueError(f"the settings file would not be readable ({e})") from None
    for k, ln in updates.items():
        if (ln is None) == (k.lower() in {x.lower() for x in data}):
            raise ValueError(f"could not {'remove' if ln is None else 'set'} {k}")
    tmp = p.with_name(p.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(new)
    os.replace(tmp, p)
    os.chmod(p, 0o600)


def remove_user_config_key(key: str):
    """Drop a top-level `key = …` so the default applies again (comments and tables are kept)."""
    if config.USER_CONFIG.exists():
        _rewrite_user_config({key: None})


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v)
    if isinstance(v, list):
        return "[" + ", ".join(json.dumps(str(x)) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{json.dumps(str(k))} = {json.dumps(str(x))}" for k, x in v.items()) + " }"
    raise ValueError(f"can't save {type(v).__name__}")


def save_user_config_keys(updates: dict[str, str]):
    """Persist top-level keys into ~/.config/delilah/config.toml (chmod 0600). Each value is the
    whole line, e.g. {"theme": 'theme = "blue"'}."""
    _rewrite_user_config({k: (ln if "=" in ln else f"{k} = {ln}") for k, ln in updates.items()})


USER_CONFIG_TEMPLATE = """# Delilah settings: uncomment and change what you like, then restart Delilah.
# Every setting and its default is listed in the Hub's Settings page.

# voice_speed = 1.05
# wake_min_confidence = 0.55      # raise if she wakes by herself
# ui_sounds = true
# ui_sound_volume = 0.8
# alarm_snooze_min = 9
# calendar_default_alert_min = 15
# context_sources = ["window", "selection", "clipboard", "system", "weather", "history"]

# [aliases]
# "my editor" = "visual studio code"
"""
