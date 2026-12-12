"""Delilah Hub: InboxPage — email, chat messages and app alerts in one place, sorted by how much they
need you (Urgent / Important / Updates / Casual / Nonsense)."""
import html
import re
import subprocess
from collections import Counter

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QMenu, QVBoxLayout, QWidget

import ui_kit as ui
from ui_kit import C, EmptyState, IconButton, Segmented, text

from hub_pages import kit
from hub_pages.common import Page, fmt_time, fmt_ts, open_google_connect_sheet, run_bg, send_to_delilah
from hub_pages.notifications_page import NotificationsPage, _linkify

_SOURCES = [("all", "All"), ("messages", "Messages"), ("email", "Email"), ("alerts", "Alerts")]
_MSG_HOURS = 24          # the notification index keeps a day of messages


class InboxPage(NotificationsPage):
    title = "Inbox"
    subtitle = "Email, chats and app alerts in one place, sorted by how much they need you."

    def __init__(self):
        Page.__init__(self)
        import mail_triage as mt
        import notifications as nt
        self.mt, self.nt = mt, nt
        self.connect_btn = ui.button("Connect Gmail", "ghost", self._connect_gmail, ico="mail")
        self.actions.addWidget(self.connect_btn)
        self.actions.addWidget(ui.button("Read to me", "primary", self._read_to_me, ico="speak"))
        self.mode = QComboBox()
        self.mode.setToolTip("Auto-reply mode: how Delilah handles incoming chat messages. "
                             "More detail in Settings.")
        for k, title, desc in nt.NOTIFICATION_MODES:
            self.mode.addItem(title.replace(" (Default)", ""), k)
            self.mode.setItemData(self.mode.count() - 1, desc, Qt.ItemDataRole.ToolTipRole)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.actions.addWidget(self.mode)
        self.actions.addWidget(IconButton("refresh", "Check for new email now", self._sync_now))

        # what needs you, at a glance; click a tile to see just that
        self.tiles = {"urgent": kit.StatTile("Urgent", "spark", "bad"),
                      "important": kit.StatTile("Important", "star", "warn"),
                      "email": kit.StatTile("Unread email", "mail", "info"),
                      "messages": kit.StatTile("Conversations", "reply", "accent")}
        for key, t in self.tiles.items():
            t.setCursor(Qt.CursorShape.PointingHandCursor)
            t.mouseReleaseEvent = lambda e, k=key: self._tile_clicked(k)
        self.body.addWidget(kit.tile_row(*self.tiles.values(), min_col=170))

        self.search = ui.SearchField("Filter sender or text")
        self.search.setMinimumWidth(170)
        self.search.setMaximumWidth(260)
        self.search.textChanged.connect(lambda _: self.refresh(True))
        self.source = Segmented(_SOURCES)
        self.source.changed.connect(lambda _: self.refresh(True))
        box, v, self.status = kit.panel("Inbox", self.source, self.search)
        self.filter = Segmented([("all", "Everything")] + [(k, mt.LABELS[k]) for k in mt.CATEGORIES])
        self.filter.changed.connect(lambda _: self.refresh(True))
        v.addWidget(ui.hscroll(self.filter))
        self.list = QVBoxLayout()
        self.list.setSpacing(2)
        v.addLayout(self.list)
        v.addWidget(text("Nothing here is marked read or sent. Move something to another category and Delilah "
                         "files that sender there from then on.", "faint", wrap=True))
        self.body.addWidget(box)
        self.body.addStretch()
        self._sig = None
        self._syncing = False
        self._first = True
        self._open_groups: set = set()
        self._open_all: set = set()
        self._expanded: set = set()      # categories where the user asked to see everything
        self._when = mt.when             # same "16h" / "2d" times for chats and email

    def _tile_clicked(self, key: str):
        """A tile is a shortcut to its filter; clicking it again goes back to everything."""
        if key in ("urgent", "important"):
            self.filter.select("all" if self.filter.current == key else key)
        else:
            self.source.select("all" if self.source.current == key else key)

    # ---- header actions -----------------------------------------------------------------
    def _sync_mode(self):
        cur = self.nt.get_notification_mode()
        i = self.mode.findData(cur)
        if i >= 0 and i != self.mode.currentIndex():
            self.mode.blockSignals(True)
            self.mode.setCurrentIndex(i)
            self.mode.blockSignals(False)

    def _mode_changed(self, i: int):
        k = self.mode.itemData(i)
        if k and k != self.nt.get_notification_mode():
            self.nt.set_notification_mode(k)
            self.toast(f"Auto-reply mode: {self.mode.itemText(i)}.")

    def _read_to_me(self):
        cat, src = self.filter.current, self.source.current
        if src == "email":
            cmd = "read my email" if cat == "all" else f"read my {cat} email"
        elif src == "messages" or src == "alerts":
            cmd = "read my notifications"
        else:
            cmd = "what did I miss"
        if send_to_delilah(cmd):
            self.toast("Delilah is reading your inbox.")
        else:
            self.toast("Delilah isn't running. Start her, then try again.")

    def _connect_gmail(self):
        open_google_connect_sheet(self, self._after_google_connected)

    def _after_google_connected(self):
        import google_account
        has_acct = bool(google_account.account(max_age=0))
        self.connect_btn.setVisible(not has_acct)
        if has_acct:
            self._sync_now()
        else:
            self.refresh(True)

    def _sync_now(self):
        import google_account
        if not google_account.account(max_age=0):
            self.connect_btn.setVisible(True)
            self.status.setText("Connect Gmail above to triage unread email.")
            self.status.setStyleSheet(f"color: {C['dim']};")
            return
        self.connect_btn.setVisible(False)
        if self._syncing:
            return
        self._syncing = True
        self.status.setText("Checking Gmail…")
        self.status.setStyleSheet("")

        def _done(res):
            self._syncing = False
            if isinstance(res, Exception):
                self.status.setText(f"Couldn't reach Gmail: {res}")
                self.status.setStyleSheet(f"color: {C['bad']};")
                return
            n = len(res or [])
            self.toast(f"{n} new email{'s' if n != 1 else ''}." if n else "No new email.")
            self.refresh(True)

        run_bg(self.mt.sync, _done)

    # ---- email actions --------------------------------------------------------------------
    def _open(self, r: dict):
        import paths
        paths.open_url_or_path(self.mt.gmail_url(r))

    def _speak(self, r: dict):
        line = f"From {r['from_name']}: {r['subject']}. {' '.join((r.get('snippet') or '').split()[:40])}"
        try:
            import voice
            voice.speak_async(line)
        except Exception:
            pass
        self.toast(f"Reading the email from {r['from_name']}.")

    def _move(self, r: dict, cat: str, whole_domain: bool = False):
        addr = r.get("from_addr") or ""
        target = "@" + addr.split("@")[-1] if whole_domain and "@" in addr else addr
        self.mt.set_rule(target, cat)
        who = target if whole_domain else (r.get("from_name") or addr)
        self.toast(f"Email from {who} now goes under {self.mt.LABELS[cat]}.")
        self.refresh(True)

    def _move_msg(self, g: dict, cat: str, whole_app: bool = False):
        app = g["app"]
        self.mt.set_rule(self.mt.message_key(app, "*" if whole_app else g["name"]), cat)
        who = f"everything from {app}" if whole_app else f"{g['name']} on {app}"
        self.toast(f"Now sorting {who} under {self.mt.LABELS[cat]}.")
        self.refresh(True)

    # ---- list -----------------------------------------------------------------------------
    def refresh(self, force: bool = False):
        mt = self.mt
        self._sync_mode()
        import google_account
        has_acct = bool(google_account.account())
        self.connect_btn.setVisible(not has_acct)
        if self._first:
            self._first = False
            from hub_pages.common import assistant_running
            # Delilah's live watcher keeps email fresh; without her (or on the very first visit) look now
            if has_acct and (not assistant_running() or not mt.inbox(limit=1, unread_only=False)):
                self._sync_now()
        mails = mt.inbox(limit=500)
        groups = mt.recent_messages(_MSG_HOURS)
        src, cat = self.source.current, self.filter.current
        q = self.search.text().strip().lower()
        newest = max((r["added_at"] for r in mails), default=0)
        sig = (src, cat, q, len(mails), newest, sum(r["read_out"] for r in mails), tuple(sorted(self._expanded)),
               tuple((g["key"], len(g["items"]), g["category"]) for g in groups))
        if sig == self._sig and not force:
            return
        self._sig = sig

        # everything as (category, ts, kind, payload)
        items = []
        if src in ("all", "email"):
            items += [(r["category"], r["ts"], "mail", r) for r in mails]
        if src in ("all", "messages", "alerts"):
            items += [(g["category"], g["latest_ts"], "msg", g) for g in groups
                      if src == "all" or g["source"] == src]
        self.source.set_counts({
            "all": len(mails) + len(groups), "email": len(mails),
            "messages": sum(1 for g in groups if g["source"] == "messages"),
            "alerts": sum(1 for g in groups if g["source"] == "alerts")})
        c = Counter(k for k, *_ in items)
        self.filter.set_counts(dict(c, all=len(items)))
        n_conv = sum(1 for g in groups if g["source"] == "messages")
        every = [(r["category"], "mail") for r in mails] + [(g["category"], "msg") for g in groups]
        for k in ("urgent", "important"):
            n = sum(1 for c_, _ in every if c_ == k)
            n_mail = sum(1 for c_, kind in every if c_ == k and kind == "mail")
            self.tiles[k].set(str(n), f"{n_mail} email · {n - n_mail} chat{'s' if n - n_mail != 1 else ''}" if n
                              else "Nothing waiting", value_color=("bad" if k == "urgent" else "") if n else "",
                              tip=f"Show only {mt.LABELS[k].lower()}")
        self.tiles["email"].set(str(len(mails)), f"Last {mt.WINDOW_DAYS} days" + (f" · newest {mt.when(max(r['ts'] for r in mails))}" if mails else ""),
                                tip="Show only email")
        self.tiles["messages"].set(str(n_conv), "From the last day", tip="Show only chat messages")
        if not self._syncing:
            self.status.setStyleSheet("")
            if newest:
                self.status.setText(f"Last new email {fmt_ts(newest)}")
            elif not has_acct:
                self.status.setText("Click 'Connect Gmail' above to link your Gmail inbox.")
            else:
                self.status.setText("")
        ui.clear_layout(self.list)

        if q:
            def _hit(kind, x):
                if kind == "mail":
                    return q in x["from_name"].lower() or q in x["from_addr"] or q in x["subject"].lower()
                return q in x["name"].lower() or q in x["app"].lower() or any(
                    q in (r.get("body") or "").lower() for r in x["items"])
            items = [it for it in items if _hit(it[2], it[3])]
        if cat != "all":
            items = [it for it in items if it[0] == cat]
        if not items:
            self.list.addWidget(EmptyState(
                "mail", "Nothing here" if (q or cat != "all" or src != "all") else "All caught up",
                "Unread Gmail and the last day of chat messages and app alerts show up here, sorted by "
                "how much they need you."))
            return

        for k in (mt.CATEGORIES if cat == "all" else [cat]):
            grp = sorted((it for it in items if it[0] == k), key=lambda it: -it[1])
            if not grp:
                continue
            cap = 200
            if cat == "all" and k in ("updates", "casual", "nonsense") and k not in self._expanded:
                cap = 3 if k in ("updates", "nonsense") else 6
            h = QHBoxLayout()
            h.setContentsMargins(8, 14, 8, 2)
            h.setSpacing(8)
            dot = QLabel()
            dot.setFixedSize(8, 8)
            dot.setStyleSheet(f"background: {mt.COLORS[k]}; border-radius: 4px;")
            h.addWidget(dot)
            h.addWidget(text(mt.LABELS[k], "micro"))
            h.addWidget(text(str(len(grp)), "faint"))
            if len(grp) > cap and k in ("updates", "nonsense"):
                h.addWidget(ui.Elided("· " + self._summary(k, grp), "faint"), 1)
            else:
                h.addStretch()
            self.list.addLayout(h)
            rows = []

            def flush():
                if rows:
                    lst = kit.ItemList(col_w=64)
                    lst.set_rows(list(rows))
                    lst.clicked.connect(self._row_clicked)
                    lst.action.connect(self._row_action)
                    self.list.addWidget(lst)
                    rows.clear()
            for _, _, kind, x in grp[:cap]:
                rows.append(self._mail_row(x) if kind == "mail" else self._msg_row(x))
                if kind == "msg" and x["key"] in self._open_groups:   # an open conversation sits under its row
                    flush()
                    self.list.addWidget(self._thread(x))
            flush()
            if len(grp) > cap:
                self.list.addWidget(ui.button(f"Show all {len(grp)}", "ghost",
                                              lambda _=False, kk=k: (self._expanded.add(kk), self.refresh(True))),
                                    0, Qt.AlignmentFlag.AlignLeft)

    def _summary(self, k: str, grp: list) -> str:
        who = Counter((x["from_name"] if kind == "mail" else x["name"]) for _, _, kind, x in grp)
        top = [n for n, _ in who.most_common(3)]
        names = ", ".join(top[:-1]) + f" and {top[-1]}" if len(top) > 1 else (top[0] if top else "")
        return f"mostly from {names}; the newest are below"

    # ---- rows -----------------------------------------------------------------------------
    @staticmethod
    def _initials(name: str) -> str:
        parts = [p for p in re.split(r"[^A-Za-z0-9]+", name or "") if p]
        return ((parts[0][:1] + (parts[1][:1] if len(parts) > 1 else parts[0][1:2])) or "?").upper()

    def _mail_row(self, r: dict) -> dict:
        mt = self.mt
        snip = " ".join((r.get("snippet") or "")[:300].split())[:160]
        return {"title": r["subject"] or "(no subject)", "sub": f"{r['from_name']}  ·  {snip}" if snip else r["from_name"],
                "icon": "mail", "color": mt.COLORS[r["category"]], "right": mt.when(r["ts"]),
                "pill": ("Read out", "mute") if r.get("read_out") else None, "data": ("mail", r),
                "actions": [("speak", "Read it aloud", "speak"), ("open", "Open in Gmail", "open"),
                            ("more", "Move to another category", "move")],
                "tip": f"{r['from_name']} <{r['from_addr']}>\n{fmt_ts(r['ts'])}\nSorted as "
                       f"{mt.LABELS[r['category']]}: {r.get('reason') or 'sorted by Delilah'}\nClick to open in Gmail"}

    def _msg_row(self, g: dict) -> dict:
        mt = self.mt
        app, name, n = g["app"], g["name"], len(g["items"])
        prev = self._line(g["items"][0])
        prev = prev[:137] + "…" if len(prev) > 140 else prev
        is_open = g["key"] in self._open_groups
        acts = [("chat", "Hide the messages" if is_open else "Read the messages here", "peek"),
                ("speak", "Read the latest aloud", "speak"), ("reply", "Write a reply to copy", "reply"),
                ("bell_off", "Mute for 1 hour", "mute"), ("more", "Move to another category", "move")]
        if self._first_url(g):
            acts.insert(0, ("open", "Open the latest link", "link"))
        pill = ("Draft ready", "accent") if g["draft_row"] is not None else (f"{n} messages", "info") if n > 1 else None
        return {"title": f"{name} · {app}" if app.lower() not in name.lower() else name,
                "sub": prev, "initials": self._initials(name), "right": mt.when(g["latest_ts"]), "pill": pill,
                "data": ("msg", g), "actions": acts,
                "tip": f"Sorted as {mt.LABELS[g['category']]}: {g.get('reason') or 'sorted by Delilah'}\n"
                       + (f"Click to open {self._chat_app(app)[0]}" if self._chat_app(app)[0]
                          else "Click to close" if is_open else "Click to read the conversation")}

    @staticmethod
    def _first_url(g: dict) -> str:
        for r in g["items"]:
            m = re.search(r"https?://[^\s<>\"')]+", r.get("body") or "", flags=re.I)
            if m:
                return m.group(0).rstrip(".,;:!?")
        return ""

    def _thread(self, g: dict) -> QWidget:
        """The messages of an open conversation, and the reply Delilah drafted if there is one."""
        detail = QFrame()
        detail.setObjectName("notifthread")
        detail.setStyleSheet(f"QFrame#notifthread {{ background: {C['surface']}; border: 1px solid {C['line']}; "
                             f"border-radius: 14px; margin: 2px 8px 8px 54px; }}"
                             "QFrame#notifthread QLabel { background: transparent; border: none; }")
        dv = QVBoxLayout(detail)
        dv.setContentsMargins(16, 12, 16, 14)
        dv.setSpacing(5)
        items = g["items"]
        shown = items if g["key"] in self._open_all else items[:12]
        for r in reversed(shown):    # oldest first, like a chat
            ln = QLabel()
            ln.setWordWrap(True)
            ln.setTextFormat(Qt.TextFormat.RichText)
            line = self._line(r)
            m = re.match(r"^([^:]{1,40}):\s(.+)$", line)
            t = f"<b>{html.escape(m.group(1))}</b>: {_linkify(m.group(2))}" if m else _linkify(line)
            ln.setOpenExternalLinks(True)
            ln.linkHovered.connect(lambda u, lab=ln: lab.setToolTip(u))
            ln.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse |
                                       Qt.TextInteractionFlag.TextSelectableByMouse)
            ln.setText(f"<span style='color:{C['mute']}'>{fmt_time(float(r.get('ts') or 0))}</span>&nbsp;&nbsp;{t}")
            ln.setStyleSheet("font-size: 13px;")
            dv.addWidget(ln)
        if len(items) > len(shown):
            dv.addWidget(ui.button(f"Show all {len(items)}", "ghost",
                                   lambda _=False, k=g["key"]: (self._open_all.add(k), self.refresh(True))),
                         0, Qt.AlignmentFlag.AlignLeft)
        d = g["draft_row"]
        if d is not None and d.get("draft_text"):
            dv.addSpacing(4)
            dv.addWidget(text("Delilah's draft reply", "micro"))
            dv.addWidget(text(" ".join(d["draft_text"].split()), "small", wrap=True))
        b = ui.button("Reply…", "", lambda _=False, x=g: self._reply_row(x["draft_row"] or x["items"][0]), ico="reply")
        dv.addSpacing(4)
        dv.addWidget(b, 0, Qt.AlignmentFlag.AlignLeft)
        return detail

    def _row_clicked(self, data):
        kind, x = data
        if kind == "mail":
            self._open(x)
            return
        if not self._open_chat(x):      # no app to open for this one: show the messages here instead
            self._peek(x)

    def _peek(self, g: dict):
        self._open_groups.symmetric_difference_update({g["key"]})
        self.refresh(True)

    # where a chat app lives on the web, for when it isn't installed on this computer
    _CHAT_WEB = {"whatsapp": "https://web.whatsapp.com", "telegram": "https://web.telegram.org",
                 "slack": "https://app.slack.com", "discord": "https://discord.com/app",
                 "messenger": "https://www.messenger.com", "instagram": "https://www.instagram.com/direct/inbox/",
                 "linkedin": "https://www.linkedin.com/messaging/"}

    def _chat_app(self, app_name: str):
        """(name to show, installed app or None, web address or '') for the app a message came from."""
        low = (app_name or "").lower()
        word = next((w for w in self._CHAT_WEB if w in low), "") or (low.split()[0] if low.split() else "")
        if not word or word in ("app", "system", "notification"):
            return "", None, ""
        if not hasattr(self, "_apps"):
            try:
                import apps
                self._apps = apps.load_apps()
            except Exception:
                self._apps = []
        found = next((a for a in self._apps if word in a.name.lower() and not a.id.startswith("waydroid.")), None) \
            or next((a for a in self._apps if word in a.id.lower() and not a.id.startswith("waydroid.")), None)
        url = self._CHAT_WEB.get(word, "")
        if not found and not url:
            return "", None, ""
        return (found.name if found else f"{word.capitalize()} Web"), found, url

    def _open_chat(self, g: dict) -> bool:
        """Bring up the app the message came from: the desktop app if it's installed, else its web app."""
        name, found, url = self._chat_app(g["app"])
        if found is not None:
            import apps
            run_bg(lambda: apps.launch(found), lambda _r: None)     # finding its window can take a second
        elif url:
            import paths
            paths.open_url_or_path(url)
        else:
            return False
        self.toast(f"Opening {name}.")
        return True

    def _row_action(self, key: str, data):
        kind, x = data
        if key == "move":
            self._move_menu(kind, x)
        elif kind == "mail":
            (self._speak if key == "speak" else self._open)(x)
        elif key == "peek":
            self._peek(x)
        elif key == "speak":
            self._read_group(x)
        elif key == "reply":
            self._reply_row(x["draft_row"] or x["items"][0])
        elif key == "mute":
            self._mute_row(x["items"][0])
        elif key == "link":
            import paths
            paths.open_url_or_path(self._first_url(x))

    def _move_menu(self, kind: str, x: dict):
        mt = self.mt
        m = QMenu(self)
        others = [k for k in mt.CATEGORIES if k != x["category"]]
        if kind == "mail":
            for k in others:
                m.addAction(f"Move to {mt.LABELS[k]}", lambda kk=k: self._move(x, kk))
            dom = (x.get("from_addr") or "").split("@")[-1]
            if dom:
                sub = m.addMenu(f"Everything from @{dom}")
                for k in others:
                    sub.addAction(mt.LABELS[k], lambda kk=k: self._move(x, kk, True))
        else:
            for k in others:
                m.addAction(f"Move {x['name'][:24]} to {mt.LABELS[k]}", lambda kk=k: self._move_msg(x, kk))
            sub = m.addMenu(f"Everything from {x['app']}")
            for k in mt.CATEGORIES:
                sub.addAction(mt.LABELS[k], lambda kk=k: self._move_msg(x, kk, True))
        m.exec(QCursor.pos())
