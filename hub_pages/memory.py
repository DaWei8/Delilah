"""Delilah Hub: MemoryPage."""
import datetime as dt
import re
import time

from PyQt6.QtWidgets import QApplication

import store
import ui_kit as ui
from ui_kit import Composer, EmptyState

from hub_pages import kit
from hub_pages.common import Page, day_name


# ---------------------------------------------------------------------- Memory
def _parse_fact(t: str):
    m = re.match(r"^(?:that\s+)?(?:my\s+|the\s+)?(.+?)\s+(?:is|are|=)\s+(.+)$", t.strip(), re.I)
    return (m.group(1).strip(), m.group(2).strip()) if m else (t.strip(), t.strip())


class MemoryPage(Page):
    title = "Memory"
    subtitle = "Facts Delilah remembers for you. Ask “what's my gate code?” and she answers from here."

    def __init__(self):
        super().__init__()
        self.t_facts = kit.StatTile("Saved facts", "memory", "accent")
        self.t_recent = kit.StatTile("This week", "plus", "good")
        self.t_last = kit.StatTile("Last change", "clock", "info")
        self.body.addWidget(kit.tile_row(self.t_facts, self.t_recent, self.t_last))
        self.composer = Composer("Remember something. Try “gate code is 4512”",
                                 parse=lambda t: "{} → {}".format(*_parse_fact(t)) if " is " in f" {t} " or " are " in f" {t} " else "")
        self.composer.submitted.connect(self._add)
        self.body.addWidget(self.composer)
        self.search = ui.SearchField("Filter")
        self.search.setFixedWidth(240)
        self.search.textChanged.connect(lambda _: self.refresh(True))
        box, v, self.note = kit.panel("Remembered", self.search)
        self.items = kit.ItemList(col_w=150)
        self.items.clicked.connect(self._edit)
        self.items.action.connect(lambda key, r: {"copy": self._copy, "edit": self._edit, "forget": self._forget}[key](r))
        v.addWidget(self.items)
        self.empty = EmptyState("memory", "Nothing remembered yet",
                                "Type a fact above, or say “Delilah, remember my gate code is 4512”.")
        v.addWidget(self.empty)
        self.body.addWidget(box)
        self.body.addStretch()
        self._sig = None

    def _add(self, t):
        k, v = _parse_fact(t)
        store.remember(k, v)
        self.composer.clear()
        self.toast(f"Remembered {k}.")
        self.refresh(True)

    def _edit(self, r):
        vals = ui.FormDialog.ask(self, "Edit memory", [("value", r["key"].capitalize(), "", False, r["value"])])
        if vals is not None and vals["value"].strip():
            store.remember(r["key"], vals["value"])
            self.toast("Saved.")
            self.refresh(True)

    def _copy(self, r):
        QApplication.clipboard().setText(r["value"])
        self.toast(f"Copied {r['key']}.")

    def _forget(self, r):
        store.forget(r["key"])
        self.toast(f"Forgot {r['key']}.", "Undo", lambda: (store.remember(r["key"], r["value"]), self.refresh(True)))
        self.refresh(True)

    def refresh(self, force=False):
        q = self.search.text().strip().lower()
        with store.db() as con:
            all_rows = [dict(r) for r in con.execute("SELECT * FROM memory ORDER BY key")]
        rows = [r for r in all_rows if q in r["key"].lower() or q in r["value"].lower()]
        sig = (q, tuple((r["key"], r["value"], r["updated_at"]) for r in all_rows), dt.date.today())
        if sig == self._sig and not force:
            return
        self._sig = sig
        week = sum(1 for r in all_rows if r["updated_at"] >= time.time() - 7 * 86400)
        newest = max(all_rows, key=lambda r: r["updated_at"], default=None)
        self.t_facts.set(str(len(all_rows)), "things Delilah can recall" if all_rows else "nothing saved yet")
        self.t_recent.set(str(week), "added or changed in 7 days")
        self.t_last.set(day_name(dt.datetime.fromtimestamp(newest["updated_at"]).date()) if newest else "—",
                        newest["key"][:1].upper() + newest["key"][1:] if newest else "no changes yet")
        self.note.setText(f"{len(rows)} of {len(all_rows)}" if q else str(len(all_rows)) if all_rows else "")
        self.items.set_rows([{
            "title": r["key"][:1].upper() + r["key"][1:], "sub": r["value"], "icon": "memory", "color": "accent",
            "right": f"Updated {day_name(dt.datetime.fromtimestamp(r['updated_at']).date()).lower()}",
            "tip": f"{r['key']}: {r['value']}\nClick to edit.",
            "actions": [("copy", "Copy the value", "copy"), ("edit", "Edit", "edit"), ("trash", "Forget", "forget")],
            "data": r} for r in rows])
        self.empty.setVisible(not rows)
        if not rows and q:
            self.note.setText("no matches")
