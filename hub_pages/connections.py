"""Delilah Hub: ConnectionsPage (Connected apps)."""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout

import paths
import ui_kit as ui
from ui_kit import C, Elided, IconButton, text

from hub_pages import kit
from hub_pages.common import Page, open_google_connect_sheet
from hub_pages.schedule import GoogleCalendarCard


class ConnectionsPage(Page):
    title = "Connected apps"
    subtitle = (
        "Connect your Google account for Gmail, Calendar, and Finance, or launch your apps directly in your "
        "default browser. Passwords stay 100% local and Delilah never sends messages or emails automatically."
    )
    SAY = (
        "“Hey Delilah, any new emails?”",
        "“What's on my calendar today?”",
        "“Post on LinkedIn: we just shipped version 2”",
        "“Write an Instagram caption about my new studio”",
    )

    def __init__(self):
        super().__init__()
        self.actions.addWidget(ui.button("Connect Google", "primary", self._connect_google, ico="mail"))
        self.actions.addWidget(IconButton("refresh", "Refresh status", lambda: self.refresh(True)))
        self.k_on = kit.StatTile("Connected", "check", "good")
        self.k_google = kit.StatTile("Google account", "calendar", "info")
        self.k_off = kit.StatTile("Available apps", "apps", "accent")
        self.body.addWidget(kit.tile_row(self.k_on, self.k_google, self.k_off))
        self.grid = ui.FlowGrid(min_col=300, spacing=12, even=False)
        self.body.addWidget(self.grid)
        self.gcal = GoogleCalendarCard(tile=True)
        self.gcal.connected_changed.connect(lambda _on: self.refresh(True))
        self.grid.add(self.gcal)
        self._tiles = {}
        self._google_email = ""
        import connected_apps
        for a in connected_apps.APPS:
            self._tiles[a["key"]] = self._tile(a)
            self.grid.add(self._tiles[a["key"]]["w"])
        box, v, _ = kit.panel("Try saying")
        tips = ui.FlowGrid(min_col=320, spacing=6, even=True)
        for t in self.SAY:
            tips.add(text(t, "small"))
        v.addWidget(tips)
        self.body.addWidget(box)
        self.body.addStretch()

    def _connect_google(self):
        open_google_connect_sheet(self, lambda: (self.refresh(True), self.gcal.refresh()))

    def _tile(self, a: dict) -> dict:
        import qtawesome as qta
        w = QFrame()
        w.setObjectName("apptile")
        w.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        v = QVBoxLayout(w)
        v.setContentsMargins(16, 16, 16, 14)
        v.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(12)
        ic = QLabel()
        ic.setObjectName("appicon")
        ic.setFixedSize(44, 44)
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        try:
            ic.setPixmap(qta.icon(a["icon"], color=a["color"] if a["key"] != "x" else C["text"]).pixmap(22, 22))
        except Exception:
            pass
        top.addWidget(ic)
        tv = QVBoxLayout()
        tv.setSpacing(2)
        tv.addWidget(text(a["name"], "heading"))
        status = Elided("Opens in your default browser", "small")
        tv.addWidget(status)
        top.addLayout(tv, 1)
        v.addLayout(top)
        v.addWidget(text(a["can"], "small", wrap=True))
        v.addStretch()
        bh = QHBoxLayout()
        bh.setSpacing(8)
        if a["key"] == "gmail":
            sign = ui.button("Connect Gmail", "primary", self._connect_google)
            inbox = ui.button("Open Gmail", "ghost", lambda: paths.open_url_or_path("https://mail.google.com/mail/"))
        else:
            sign = ui.button("Open in browser", "primary", lambda _=False, x=a: self._open_app(x))
            inbox = ui.button("Sign in", "ghost", lambda _=False, x=a: paths.open_url_or_path(x["login"]))
        bh.addWidget(sign)
        bh.addWidget(inbox)
        bh.addStretch()
        v.addLayout(bh)
        return {"w": w, "status": status, "sign": sign, "inbox": inbox}

    def _open_app(self, a: dict):
        url = "https://mail.google.com/mail/" if a["key"] == "gmail" else (a.get("inbox") or a.get("login") or "")
        paths.open_url_or_path(url)

    def refresh(self, force: bool = False):
        import connected_apps
        import gcal
        import google_account

        st = connected_apps.load_status()
        acct = google_account.account(max_age=0 if force else 60)
        any_em = google_account.any_connected_email()
        cal_st = gcal.status(max_age=0 if force else 30)
        cal_on = bool(cal_st.get("google"))
        self._google_email = (acct["email"] if acct else any_em) or ""

        names = {a["key"]: a["name"] for a in connected_apps.APPS}
        on_keys = [k for k in self._tiles if st.get(k, {}).get("signed_in") or (k == "gmail" and acct)]
        n_all = len(self._tiles) + 1
        n_on = len(on_keys) + (1 if cal_on else 0)

        self.k_on.set(
            f"{n_on} of {n_all}",
            ", ".join((["Google Calendar"] if cal_on else []) + [names[k] for k in on_keys])
            or "Connect Google or open an app below",
        )
        self.k_google.set(
            "Linked" if self._google_email else "Not linked",
            self._google_email if self._google_email else "Covers Gmail, Finance & Calendar",
            value_color="good" if self._google_email else "",
            tip=self._google_email,
        )
        self.k_off.set(str(n_all), "Opens directly in your system browser")

        for key, t in self._tiles.items():
            on = st.get(key, {}).get("signed_in")
            if key == "gmail":
                if acct:
                    t["status"].setText(f"● Connected · {acct['email']}")
                    t["status"].setStyleSheet(f"color: {C['good']};")
                    t["sign"].setText("Manage")
                    t["sign"].setVisible(True)
                    t["inbox"].setText("Open Gmail")
                    t["inbox"].setVisible(True)
                else:
                    t["status"].setText("Not connected yet · powers Inbox & Finance")
                    t["status"].setStyleSheet("")
                    t["sign"].setText("Connect Gmail")
                    t["sign"].setVisible(True)
                    t["inbox"].setText("Open Gmail")
                    t["inbox"].setVisible(True)
                continue
            if on:
                t["status"].setText("● Active in browser")
                t["status"].setStyleSheet(f"color: {C['good']};")
                t["sign"].setText("Open")
                t["inbox"].setVisible(False)
            elif key == "whatsapp":
                t["status"].setText("Opens WhatsApp Web in your default browser")
                t["status"].setStyleSheet("")
                t["sign"].setText("Open WhatsApp")
                t["inbox"].setVisible(False)
            else:
                t["status"].setText("Opens in your default browser")
                t["status"].setStyleSheet("")
                t["sign"].setText(f"Open {names[key]}")
                t["inbox"].setVisible(False)
