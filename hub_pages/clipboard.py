"""Delilah Hub: Clipboard. Everything you've copied on the laptop or sent from your iPhone, newest first.
The same list shows on the pill (Clipboard widget) and in the Delilah app on the phone (Shared › Clipboard)."""
from __future__ import annotations

import time

from PyQt6.QtWidgets import QApplication

import clip_history
import ui_kit as ui
from ui_kit import EmptyState

from hub_pages import kit
from hub_pages.common import Page

_KIND = {"url": ("link", "info", "Link"), "code": ("code", "accent", "Code"), "error": ("bolt", "bad", "Error"),
         "money": ("wallet", "good", "Money"), "text": ("note", "dim", "Text")}


def _ago(t: float) -> str:
    s = time.time() - t
    if s < 60:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)} min ago"
    if s < 86400:
        return f"{int(s // 3600)} h ago"
    lt = time.localtime(t)
    return f"{lt.tm_mday} {time.strftime('%b', lt)}"


class ClipboardPage(Page):
    title = "Clipboard"
    subtitle = "What you've copied on this laptop or sent from your iPhone. Click an item to copy it again."

    def __init__(self):
        super().__init__()
        self.actions.addWidget(ui.button("Clear history", "", self._clear, ico="trash"))
        self.t_all = kit.StatTile("Saved", "clipboard", "accent")
        self.t_today = kit.StatTile("Today", "clock", "info")
        self.t_phone = kit.StatTile("From iPhone", "phone", "good")
        self.t_pin = kit.StatTile("Pinned", "pin", "warn")
        self.body.addWidget(kit.tile_row(self.t_all, self.t_today, self.t_phone, self.t_pin))

        self.search = ui.SearchField("Search clipboard")
        self.search.setFixedWidth(240)
        self.search.textChanged.connect(lambda _: self.refresh(True))
        self.filter = ui.Segmented([("", "All"), ("pinned", "Pinned"), ("url", "Links"), ("code", "Code"),
                                    ("money", "Money"), ("iphone", "From iPhone")], "")
        self.filter.changed.connect(lambda _: self.refresh(True))
        box, v, self.note = kit.panel("History", self.search)
        v.addWidget(self.filter)
        self.items = kit.ItemList(col_w=130)
        self.items.clicked.connect(self._copy)
        self.items.action.connect(lambda key, r: {"copy": self._copy, "pin": self._pin, "remove": self._remove}[key](r))
        v.addWidget(self.items)
        self.empty = EmptyState("clipboard", "Nothing copied yet",
                                "Copy anything on this laptop, or paste into Shared › Clipboard in the Delilah app "
                                "on your iPhone. It shows up here, on the pill and on the phone.")
        v.addWidget(self.empty)
        self.body.addWidget(box)
        privacy = ui.text("Kept on this laptop only: the latest 300 items for up to 30 days, pinned ones until you "
                          "unpin them. Passwords copied from a password manager are never saved.", "small", wrap=True)
        privacy.setStyleSheet(f"color: {ui.C['dim']};")
        self.body.addWidget(privacy)
        self.body.addStretch()
        self._sig = None

    # ------------------------------------------------------------------ actions
    def _copy(self, r):
        if not isinstance(r, dict):
            return
        QApplication.clipboard().setText(r["text"])       # Delilah sees the change and moves it to the top
        self.toast("Copied.")

    def _pin(self, r):
        clip_history.pin(r["id"], not r["pinned"])
        self.toast("Pinned. It stays until you unpin it." if not r["pinned"] else "Unpinned.")
        self.refresh(True)

    def _remove(self, r):
        clip_history.remove(r["id"])
        self.toast("Removed.", "Undo", lambda: (clip_history.add(r["text"], r["source"], r.get("device", "")),
                                                 self.refresh(True)))
        self.refresh(True)

    def _clear(self):
        d = ui.Sheet(self, "Clear clipboard history?",
                     "Removes everything except pinned items, here, on the pill and on the phone.", ico="trash",
                     confirm="Clear", danger=True)
        if d.ask() is None:
            return
        n = clip_history.clear(keep_pinned=True)
        self.toast(f"Cleared {n} item{'s' if n != 1 else ''}.")
        self.refresh(True)

    # ------------------------------------------------------------------ drawing
    def refresh(self, force=False):
        q = self.search.text().strip()
        f = self.filter.current or ""
        sig = (clip_history.version(), q, f, int(time.time() // 60))
        if sig == self._sig and not force:
            return
        self._sig = sig
        rows = clip_history.items(200, q, "" if f == "iphone" else f, "iphone" if f == "iphone" else "")
        st = clip_history.stats()
        self.t_all.set(str(st["total"]), "items in the history")
        self.t_today.set(str(st["today"]), "copied in the last 24 h")
        self.t_phone.set(str(st["from_phone"]), "sent from the iPhone")
        self.t_pin.set(str(st["pinned"]), "kept until unpinned")
        self.note.setText(f"{len(rows)} shown" if (q or f) else (str(st["total"]) if st["total"] else ""))
        out = []
        for r in rows:
            ico, col, label = _KIND.get(r["kind"], _KIND["text"])
            src = (r.get("device") or "iPhone") if r["source"] == "iphone" else "Laptop"
            hint = r["hint"] if r["kind"] in ("money", "url") and r["hint"] else label
            out.append({"title": r["preview"], "icon": "phone" if r["source"] == "iphone" else ico,
                        "color": "good" if r["source"] == "iphone" else col,
                        "sub": f"{src} · {hint}" + (f" · {len(r['text']):,} characters" if len(r["text"]) > 200 else ""),
                        "right": _ago(r["at"]), "pill": ("Pinned", "warn") if r["pinned"] else None,
                        "tip": r["text"][:600] + ("…" if len(r["text"]) > 600 else ""),
                        "actions": [("copy", "Copy", "copy"),
                                    ("pin_off" if r["pinned"] else "pin", "Unpin" if r["pinned"] else "Pin", "pin"),
                                    ("trash", "Remove", "remove")],
                        "data": r})
        self.items.set_rows(out)
        self.empty.setVisible(not rows)
        if not rows and (q or f):
            self.note.setText("no matches")
