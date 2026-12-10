"""Delilah Hub: ConnectionsPage."""
import subprocess

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout  # noqa: F401

import ui_kit as ui
from ui_kit import C, Elided, IconButton, text

from hub_pages import kit
from hub_pages.common import Page
from hub_pages.schedule import GoogleCalendarCard


# ---------------------------------------------------------------------- Connected apps
class ConnectionsPage(Page):
    title = "Connected apps"
    subtitle = ("Sign in once inside Delilah's own browser. Your password goes only to the app's website. "
                "Delilah reads for you and fills in posts, but you always press Post or Send.")
    SAY = ("“Delilah, read my latest LinkedIn messages”", "“Any new emails?”",
           "“Post on LinkedIn: we just shipped version 2”", "“Write an Instagram caption about my new studio”")

    def __init__(self):
        super().__init__()
        self.actions.addWidget(IconButton("refresh", "Check sign-ins", lambda: self.refresh(True)))
        self.k_on = kit.StatTile("Connected", "check", "good")
        self.k_google = kit.StatTile("Google account", "calendar", "info")
        self.k_off = kit.StatTile("Not connected yet", "apps", "warn")
        self.body.addWidget(kit.tile_row(self.k_on, self.k_google, self.k_off))
        self.grid = ui.FlowGrid(min_col=300, spacing=12, even=False)
        self.body.addWidget(self.grid)
        self.gcal = GoogleCalendarCard(tile=True)   # first tile: the Google login that also covers Gmail
        self.grid.add(self.gcal)
        self._tiles = {}
        self._gnome_google = ""   # Google account in GNOME Online Accounts (covers Gmail)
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

    def _tile(self, a: dict) -> dict:
        import qtawesome as qta
        w = QFrame()
        w.setObjectName("apptile")
        # take the grid column's width; a long line inside must not widen its column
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
        status = Elided("Not signed in", "small")   # one line, "…" when long; full text on hover
        tv.addWidget(status)
        top.addLayout(tv, 1)
        v.addLayout(top)
        v.addWidget(text(a["can"], "small", wrap=True))
        v.addStretch()
        bh = QHBoxLayout()
        bh.setSpacing(8)
        sign = ui.button("Sign in", "primary", lambda _=False, x=a: self._open(x["login"]))
        inbox = ui.button("Open", "ghost", lambda _=False, x=a: self._open_app(x))
        bh.addWidget(sign)
        bh.addWidget(inbox)
        bh.addStretch()
        v.addLayout(bh)
        return {"w": w, "status": status, "sign": sign, "inbox": inbox}

    def _open_app(self, a: dict):
        if a["key"] == "gmail" and self._gnome_google:
            # Gmail is linked through GNOME, not Delilah's browser: open it in the everyday browser
            subprocess.Popen(["xdg-open", "https://mail.google.com/mail/"], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        self._open(a["inbox"] if a["key"] != "gmail" else "https://mail.google.com/mail/")

    def _open(self, url: str):
        win = self.window()
        bp = getattr(win, "pages", {}).get("browser")
        if bp is None:
            return
        win.show_page("browser")
        bp.open_login(url)

    def refresh(self, force: bool = False):
        import connected_apps
        if force:
            win = self.window()
            bp = getattr(win, "pages", {}).get("browser")
            if bp is not None and bp._ensure_profile():
                bp._profile.cookieStore().loadAllCookies()
        import google_account
        st = connected_apps.load_status()
        acct = google_account.account(max_age=0 if force else 60)
        self._gnome_google = acct["email"] if acct else ""
        names = {a["key"]: a["name"] for a in connected_apps.APPS}
        on_keys = [k for k in self._tiles if st.get(k, {}).get("signed_in") or (k == "gmail" and acct)]
        off = [names[k] for k in self._tiles if k not in on_keys]
        n_all = len(self._tiles) + 1                 # + Google Calendar
        n_on = len(on_keys) + (1 if acct else 0)
        self.k_on.set(f"{n_on} of {n_all}", ", ".join((["Google Calendar"] if acct else []) + [names[k] for k in on_keys])
                      or "Sign in to an app below")
        self.k_google.set("Linked" if acct else "Not linked", acct["email"] if acct else "Covers Calendar and Gmail",
                          value_color="good" if acct else "", tip=acct["email"] if acct else "")
        self.k_off.set(str(len(off)), ", ".join(off) if off else "Everything is connected", tip=", ".join(off))
        for key, t in self._tiles.items():
            on = st.get(key, {}).get("signed_in")
            if key == "gmail" and acct:
                # the Google account added for Calendar in GNOME covers Gmail too: no separate sign-in
                t["status"].setText(f"● Connected with Google · {acct['email']}")
                t["status"].setStyleSheet(f"color: {C['good']};")
                t["sign"].setVisible(False)
                t["inbox"].setText("Open Gmail")
                t["inbox"].setVisible(True)
                continue
            t["sign"].setVisible(True)
            if key == "youtube" and not on:
                t["status"].setText("Not signed in · one Google sign-in covers it")
                t["status"].setStyleSheet("")
                t["sign"].setText("Sign in with Google")
                t["inbox"].setVisible(False)
                continue
            if on:
                t["status"].setText("● Signed in")
                t["status"].setStyleSheet(f"color: {C['good']};")
                t["sign"].setText("Switch account")
                t["sign"].setProperty("variant", "ghost")
            elif on is None and key == "whatsapp":
                t["status"].setText("Link with your phone's QR code")
                t["status"].setStyleSheet("")
                t["sign"].setText("Link phone")
            else:
                t["status"].setText("Not signed in")
                t["status"].setStyleSheet("")
                t["sign"].setText("Sign in")
            t["inbox"].setVisible(bool(on) or key == "whatsapp")
