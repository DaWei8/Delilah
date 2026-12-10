"""Delilah Hub: NotificationsPage."""
import html
import re
import subprocess

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

import store
import ui_kit as ui
from ui_kit import ACCENT, C, Chip, EmptyState, IconButton, Row, Section, Segmented, text

from hub_pages.common import Page, _build_notif_mode_buttons, fmt_time, mono_lead


_URL_RE = re.compile(r"(https?://[^\s<>\"]+|www\.[^\s<>\"]+)", re.I)


def _linkify(raw: str) -> str:
    """Escape a message for rich text, turning web addresses into clickable links. Long addresses
    are shown shortened (full address on hover) so they can't stretch the row."""
    out, pos = [], 0
    for m in _URL_RE.finditer(raw):
        url = m.group(1).rstrip(".,;:!?)\"'”’")
        end = m.start(1) + len(url)
        out.append(html.escape(raw[pos:m.start(1)]))
        href = url if url.lower().startswith("http") else "https://" + url
        shown = re.sub(r"^https?://(www\.)?", "", url, flags=re.I)
        if len(shown) > 60:
            shown = shown[:57] + "…"
        out.append(f"<a href='{html.escape(href, quote=True)}' "
                   f"style='color:{C['info']}; text-decoration:none'>{html.escape(shown)}</a>")
        pos = end
    out.append(html.escape(raw[pos:]))
    return "".join(out)


# ---------------------------------------------------------------------- Notifications & Queue Modes
class NotificationsPage(Page):
    title = "Notifications"
    subtitle = "How Delilah reads and replies to incoming messages, grouped by conversation. Up to 3 are read in full; 4 or more are summarized. Messages older than 24 hours are deleted."

    def __init__(self):
        super().__init__()
        self.actions.addWidget(ui.button("Clear index", "ghost", self._clear_idx, ico="trash"))
        self.actions.addWidget(IconButton("refresh", "Refresh", lambda: self.refresh(True)))

        kpi_g = ui.FlowGrid(min_col=170, spacing=12)
        self.k_total = ui.GradientHeroCard("Indexed", "0", "Recent notifications", 0.0, "sky", "bell", compact=True)
        self.k_urg = ui.GradientHeroCard("Urgent", "0", "High-priority alerts", 0.0, "rose", "spark", compact=True)
        self.k_draft = ui.GradientHeroCard("Drafts ready", "0", "Auto-drafted replies", 0.0, "emerald", "edit", compact=True)
        for c in (self.k_total, self.k_urg, self.k_draft):
            kpi_g.add(c)
        self.body.addWidget(kpi_g)



        lh = QHBoxLayout()
        lh.setContentsMargins(0, 10, 0, 0)
        lh.addWidget(text("Messages", "title"))
        lh.addStretch()
        self.body.addLayout(lh)
        bar_w = ui.AdaptiveBox(breakpoint=600, spacing=10)
        self.filter = Segmented([("all", "All"), ("urgent", "Urgent"), ("drafts", "Drafts ready")])
        self.filter.changed.connect(lambda _: self.refresh(True))
        bar_w.box.addWidget(self.filter, 0, Qt.AlignmentFlag.AlignLeft)
        bar_w.box.addStretch()
        self.search = ui.SearchField("Filter sender or message")
        self.search.setMinimumWidth(200)
        self.search.setMaximumWidth(300)
        self.search.textChanged.connect(lambda _: self.refresh(True))
        bar_w.box.addWidget(self.search)
        self.body.addWidget(bar_w)

        self.list = QVBoxLayout()
        self.list.setSpacing(14)
        self.body.addLayout(self.list)
        self.body.addStretch()
        self._sig = None
        self._open_groups: set = set()   # conversations expanded by the user (kept across refreshes)
        self._open_all: set = set()      # conversations showing every message, not just the latest 12

         # mode picker: a heading and borderless tiles straight on the page (no panel around them)
        mh = QVBoxLayout()
        mh.setSpacing(2)
        mh.addWidget(text("Auto-reply mode", "title"))
        mh.addWidget(text("Pick one. It applies straight away.", "small"))
        self.body.addLayout(mh)
        self.mode_box = QVBoxLayout()
        self.mode_box.setContentsMargins(0, 0, 0, 0)
        self.body.addLayout(self.mode_box)

       

    def _clear_idx(self):
        import store
        n = store.clear_notifications_index()
        self.toast(f"Cleared {n} indexed notification{'s' if n != 1 else ''}.")
        self.refresh(True)

    def _read_row(self, r: dict):
        sender = r.get("sender") or r.get("app") or "Message"
        body = " ".join((r.get("body") or r.get("summary") or "").split())
        spoken = f"Message from {sender}: {body}" if body else f"Notification from {sender}."
        try:
            import voice
            voice.speak_async(spoken)
        except Exception:
            pass
        self.toast(f"Reading message from {sender}.")

    def _reply_row(self, r: dict):
        sender = r.get("sender") or r.get("app") or "Contact"
        app = r.get("app") or ""
        draft = (r.get("draft_text") or "").strip()
        vals = ui.FormDialog.ask(
            self,
            f"Reply to {sender}",
            [("msg", "Reply message", "Type your reply…", True, draft)],
            "Copy & Prepare",
        )
        if vals and vals["msg"].strip():
            QApplication.clipboard().setText(vals["msg"].strip())
            self.toast(f"Reply for {sender} ({app or 'message'}) copied to clipboard.")

    def _mute_row(self, r: dict):
        sender = r.get("sender") or r.get("app") or "sender"
        try:
            import notifications
            if hasattr(notifications, "mute_sender"):
                notifications.mute_sender(sender, 3600)
        except Exception:
            pass
        self.toast(f"Muted {sender} for 1 hour.")

    def refresh(self, force: bool = False):
        import notifications
        import store
        cur_mode = notifications.get_notification_mode()
        fmode = self.filter.current
        q = self.search.text().strip().lower()
        all_rows = store.list_notifications_index(limit=600)
        sig = (cur_mode, fmode, q, len(all_rows), all_rows[0].get("id") if all_rows else 0,
               all_rows[0].get("read_state") if all_rows else "")
        if sig == self._sig and not force:
            return
        self._sig = sig

        _build_notif_mode_buttons(self.mode_box, self, lambda: self.refresh(True))
        ui.clear_layout(self.list)
        n_urg = sum(1 for r in all_rows if r.get("urgency") in ("urgent", "very_urgent"))
        n_dr = sum(1 for r in all_rows if r.get("draft_status") == "cached" or r.get("draft_text"))
        self.k_total.set_data(str(len(all_rows)), "Indexed messages", min(1.0, len(all_rows) / 20.0))
        self.k_urg.set_data(str(n_urg), "Urgent or very urgent", n_urg / max(1, len(all_rows)))
        self.k_draft.set_data(str(n_dr), "Cached reply drafts", n_dr / max(1, len(all_rows)))
        self.filter.set_counts({"urgent": n_urg, "drafts": n_dr})

        rows = all_rows
        if fmode == "urgent":
            rows = [r for r in rows if r.get("urgency") in ("urgent", "very_urgent")]
        elif fmode == "drafts":
            rows = [r for r in rows if r.get("draft_status") == "cached" or r.get("draft_text")]
        if q:
            rows = [
                r for r in rows
                if q in (r.get("sender") or "").lower()
                or q in (r.get("app") or "").lower()
                or q in (r.get("body") or "").lower()
            ]

        if not rows:
            self.list.addWidget(EmptyState(
                "bell", "No matching notifications" if (q or fmode != "all") else "No indexed notifications yet",
                "Incoming WhatsApp, Telegram, email, and system alerts appear here with urgency & cached drafts.",
            ))
            return

        import notifications as _nt
        groups = _nt.group_notifications(rows)
        sec = Section("Conversations", len(groups))
        urg_map = {
            "very_urgent": ("Very urgent", C["bad"]),
            "urgent": ("Urgent", C["warn"]),
        }
        for g in groups:
            sec.add(self._group_card(g, urg_map))
        self.list.addWidget(sec)

    # ---- one card per conversation -----------------------------------------------------
    @staticmethod
    def _line(r: dict) -> str:
        body = " ".join((r.get("body") or r.get("summary") or "").split())
        return body or "(no message text)"

    def _group_card(self, g: dict, urg_map: dict, extra_chips=None, extra_actions=None) -> QWidget:
        app, name, items = g["app"], g["name"], g["items"]
        latest = items[0]
        n = len(items)
        title_txt = f"{name} · {app}" if app.lower() not in name.lower() else name
        prev = self._line(latest)
        if len(prev) > 110:
            prev = prev[:107] + "…"
        meta = prev if n == 1 else f"{prev}   ·  +{n - 1} more"
        if g["draft_row"] is not None and g["draft_row"].get("draft_text"):
            d = " ".join(g["draft_row"]["draft_text"].split())
            meta += f"\nDraft: “{d[:95]}{'…' if len(d) > 95 else ''}”"

        alow = app.lower()
        if "whatsapp" in alow:
            bcode, bcol = "WA", "#10b981"
        elif "telegram" in alow:
            bcode, bcol = "TG", "#0ea5e9"
        elif "mail" in alow or "gmail" in alow:
            bcode, bcol = "EM", "#6366f1"
        else:
            bcode, bcol = (app[:2] or "AP").upper(), "#8b5cf6"
        lead_w = QWidget()
        ll = QHBoxLayout(lead_w)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(8)
        badge = QLabel(bcode)
        badge.setFixedSize(26, 26)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setStyleSheet(f"background: {bcol}; color: #ffffff; border-radius: 13px; "
                            f"font-size: 9.5px; font-weight: 700;")
        ll.addWidget(badge)
        ll.addWidget(mono_lead(getattr(self, "_when", fmt_time)(g["latest_ts"]), 58))

        chips = [Chip(f"{n} message{'s' if n != 1 else ''}", C["info"] if n > 1 else C["mute"], 30)]
        if g["urgency"] in urg_map:
            ulbl, ucol = urg_map[g["urgency"]]
            chips.append(Chip(ulbl, ucol, 32))
        if g["draft_row"] is not None:
            chips.append(Chip("Draft ready", ACCENT, 34))
        chips += list(extra_chips or [])

        acts = [
            IconButton("speak", "Read the latest aloud", lambda _=False, x=g: self._read_group(x), size=28),
            IconButton("reply", "Draft / Copy reply", lambda _=False, x=g: self._reply_row(x["draft_row"] or x["items"][0]), size=28),
            IconButton("bell_off", "Mute 1 hour", lambda _=False, x=latest: self._mute_row(x), size=28),
        ] + list(extra_actions or [])
        urls = [u for r in items for u in re.findall(r"https?://[^\s<>\"')]+", r.get("body") or "", flags=re.I)]
        if urls:
            u0 = urls[0].rstrip(".,;:!?")
            acts.insert(0, IconButton("open", "Open the latest link", lambda _=False, u=u0: subprocess.Popen(
                ["xdg-open", u], start_new_session=True), size=28))

        box = QWidget()
        bv = QVBoxLayout(box)
        bv.setContentsMargins(0, 0, 0, 0)
        bv.setSpacing(4)
        head = Row(title_txt, meta, leading=lead_w, lead_width=94, trailing=chips, actions=acts,
                   data=g["key"] if n > 1 else None)
        bv.addWidget(head)
        if n > 1:
            detail = QFrame()
            detail.setObjectName("notifthread")
            detail.setStyleSheet(f"QFrame#notifthread {{ background: transparent; border-left: 2px solid {C['line']};"
                                 f" margin-left: 46px; }}")
            dv = QVBoxLayout(detail)
            dv.setContentsMargins(14, 2, 8, 6)
            dv.setSpacing(3)
            show_all = g["key"] in self._open_all
            shown = items if show_all else items[:12]
            for r in shown:
                ln = QLabel()
                ln.setWordWrap(True)
                ln.setTextFormat(Qt.TextFormat.RichText)
                t = _linkify(self._line(r))
                m = re.match(r"^([^:]{1,40}):\s(.+)$", self._line(r))
                if m:   # group chats: "Author: message" -> bold author
                    t = f"<b>{html.escape(m.group(1))}</b>: {_linkify(m.group(2))}"
                ln.setOpenExternalLinks(True)          # links open in the everyday browser
                ln.linkHovered.connect(lambda u, lab=ln: lab.setToolTip(u))   # full address on hover
                ln.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse |
                                           Qt.TextInteractionFlag.TextSelectableByMouse)
                ln.setText(f"<span style='color:{C['mute']}; font-family:monospace'>"
                           f"{fmt_time(float(r.get('ts') or 0))}</span>&nbsp;&nbsp;{t}")
                ln.setStyleSheet("font-size: 12.5px;")
                dv.addWidget(ln)
            if len(items) > len(shown):
                more = ui.button(f"Show all {len(items)}", "ghost",
                                 lambda _=False, k=g["key"]: (self._open_all.add(k), self.refresh(True)))
                dv.addWidget(more, 0, Qt.AlignmentFlag.AlignLeft)
            detail.setVisible(g["key"] in self._open_groups)
            bv.addWidget(detail)

            def _toggle(_k, d=detail, k=g["key"]):
                if k in self._open_groups:
                    self._open_groups.discard(k)
                else:
                    self._open_groups.add(k)
                d.setVisible(k in self._open_groups)
            head.clicked.connect(_toggle)
        return box

    def _read_group(self, g: dict):
        items = g["items"][:3]
        lines = [self._line(r) for r in reversed(items)]
        spoken = f"{len(g['items'])} message{'s' if len(g['items']) != 1 else ''} from {g['name']}. " + \
            ". ".join(lines)
        try:
            import voice
            voice.speak_async(spoken[:600])
        except Exception:
            pass
        self.toast(f"Reading the latest from {g['name']}.")
