"""Delilah Hub: DataPage."""
import paths
import json
import subprocess
from pathlib import Path

from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QPlainTextEdit

import config
import store
import ui_kit as ui
from ui_kit import C, EmptyState, text

from hub_pages import kit
from hub_pages.common import LOG_PATH, MONO_FONT, Page, fmt_ts


# ---------------------------------------------------------------------- Data
class DataPage(Page):
    title = "Data"
    subtitle = "Everything Delilah keeps, all on this computer. Nothing here is sent anywhere."

    FILES = [("delilah.db", "History, memory, to-dos and the activity log", "data"),
             ("kb.db", "Knowledge Base index", "kb"),
             ("timers.db", "Alarms, timers and reminders", "alarms"),
             ("cache.json", "Shortcuts learned from repeated requests", "spark"),
             ("routines.json", "Voice routines (“work mode” and so on)", "chevron")]

    def __init__(self):
        super().__init__()
        self.actions.addWidget(ui.button("Open data folder", "", lambda: subprocess.Popen(
            ["xdg-open", str(paths.data_dir())], start_new_session=True), ico="folder"))
        self.t_files = kit.StatTile("On this computer", "data", "accent")
        self.t_cache = kit.StatTile("Learned shortcuts", "spark", "info")
        self.t_events = kit.StatTile("Latest activity", "logs", "good")
        self.body.addWidget(kit.tile_row(self.t_files, self.t_cache, self.t_events))

        box, v, self.files_note = kit.panel("Storage")
        self.storage = kit.ItemList(col_w=150)
        self.storage.clicked.connect(lambda f: subprocess.Popen(["xdg-open", str(f.parent)], start_new_session=True))
        v.addWidget(self.storage)
        self.body.addWidget(box)

        box, v, self.cache_note = kit.panel("Learned shortcuts")
        self.shortcuts = kit.ItemList(col_w=70, clickable=False)
        self.shortcuts.action.connect(lambda _k, key: self._forget(key))
        v.addWidget(self.shortcuts)
        self.no_shortcuts = EmptyState("spark", "No shortcuts yet", "When you repeat a request, Delilah learns it "
                                                                    "and answers instantly next time.")
        v.addWidget(self.no_shortcuts)
        self.body.addWidget(box)

        box, v, _n = kit.panel("Routines", ui.button("Save routines", "primary", self._save_routines, ico="check"))
        v.addWidget(text("Say a routine's name, e.g. “Delilah, work mode”, and she runs its steps in order. "
                         "Edit the JSON below; it's checked before saving.", "small", wrap=True))
        self.routines = QPlainTextEdit()
        self.routines.setFont(QFont(MONO_FONT, 10))
        self.routines.setMinimumHeight(220)
        self.routines.setFrameShape(QPlainTextEdit.Shape.NoFrame)
        v.addWidget(self.routines)
        self.body.addWidget(box)

        box, v, self.events_note = kit.panel("Activity log")
        self.events = kit.ItemList(col_w=170, clickable=False)
        v.addWidget(self.events)
        self.no_events = EmptyState("logs", "No activity yet", "Alarms firing, events added and similar moments "
                                                               "are logged here.")
        v.addWidget(self.no_events)
        self.body.addWidget(box)
        self.body.addStretch()
        self._loaded_routines, self._sig = False, None

    def _style(self):
        self.routines.setStyleSheet(f"QPlainTextEdit {{ background: {C['field']}; border: 1px solid {C['line']}; "
                                    f"border-radius: 14px; padding: 12px; }}")

    @staticmethod
    def _size(n: int) -> str:
        return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{n / 1024:.0f} KB" if n >= 1024 else f"{n} bytes"

    def refresh(self, force=False):
        files = [(paths.data(n), d, i) for n, d, i in self.FILES] + \
                [(config.USER_CONFIG, "Your settings overrides", "settings"), (LOG_PATH, "Assistant log", "logs")]
        try:
            cache = json.loads((paths.data("cache.json")).read_text())
        except Exception:
            cache = {}
        with store.db() as con:
            ev = [dict(r) for r in con.execute("SELECT * FROM events ORDER BY id DESC LIMIT 40")]
        if not self._loaded_routines:
            p = paths.data("routines.json")
            self.routines.setPlainText(p.read_text() if p.exists() else "{}")
            self._loaded_routines = True
        sig = (tuple((f.stat().st_size if f.exists() else -1) for f, _, _ in files), len(cache), ev[0]["id"] if ev else 0)
        if sig == self._sig and not force:
            return
        if self._sig is None:
            self._style()               # first draw, or the theme changed
        self._sig = sig
        sizes = {f: f.stat().st_size for f, _, _ in files if f.exists()}
        biggest = max(sizes, key=sizes.get, default=None)
        self.t_files.set(self._size(sum(sizes.values())), f"{len(sizes)} files, none of it sent anywhere")
        hits = sum(v.get("hits", 0) for v in cache.values())
        self.t_cache.set(str(len(cache)), f"used {hits} time{'' if hits == 1 else 's'}" if cache else "none learned yet")
        self.t_events.set(fmt_ts(ev[0]["ts"]) if ev else "—",
                          ev[0]["kind"].replace("_", " ").capitalize() if ev else "nothing logged yet")
        self.files_note.setText(f"{biggest.name} is the largest" if biggest and len(sizes) > 1 else "")
        self.storage.set_rows([{
            "title": f.name, "sub": f"{desc}  ·  {str(f.parent).replace(str(Path.home()), '~')}", "icon": ico,
            "color": "accent" if f in sizes else "mute",
            "right": [fmt_ts(f.stat().st_mtime) if f in sizes else "not created yet", self._size(sizes[f]) if f in sizes else "—"],
            "tip": f"{f}\nClick to open its folder.", "data": f} for f, desc, ico in files])
        items = sorted(cache.items(), key=lambda kv: -kv[1].get("hits", 0))
        self.cache_note.setText(str(len(items)) if items else "")
        self.shortcuts.set_rows([{
            "title": f"“{k}”", "icon": "spark", "color": "info",
            "sub": " → ".join(f"{s['action']} {s['target']}" for s in v["steps"]) if "steps" in v
            else f"{v.get('action')} {v.get('target')}",
            "right": f"{v.get('hits', 0)}×", "actions": [("trash", "Forget this shortcut", "forget")], "data": k}
            for k, v in items])
        self.no_shortcuts.setVisible(not items)
        self.events_note.setText(f"latest {min(25, len(ev))}" if ev else "")
        self.events.set_rows([{
            "title": e["kind"].replace("_", " ").capitalize(), "sub": e["detail"] or "", "right": fmt_ts(e["ts"]),
            "icon": "bell" if "alarm" in e["kind"] or "reminder" in e["kind"] else "calendar" if "calendar" in e["kind"]
            else "logs", "color": "bad" if "error" in e["kind"] else "warn" if "alarm" in e["kind"] else "dim",
            "tip": e["detail"] or ""} for e in ev[:25]])
        self.no_events.setVisible(not ev)

    def _forget(self, key):
        p = paths.data("cache.json")
        data = json.loads(p.read_text())
        old = data.pop(key, None)
        p.write_text(json.dumps(data, indent=2))

        def undo():
            d = json.loads(p.read_text())
            d[key] = old
            p.write_text(json.dumps(d, indent=2))
            self.refresh(True)
        self.toast(f"Forgot “{key}”.", "Undo", undo)
        self.refresh(True)

    def _save_routines(self):
        try:
            data = json.loads(self.routines.toPlainText())
            assert isinstance(data, dict), "the top level must be an object of routine names"
        except Exception as e:
            self.toast(f"Not saved. The JSON has a problem: {e}")
            return
        (paths.data("routines.json")).write_text(json.dumps(data, indent=2))
        self.toast("Routines saved. Delilah uses them from the next request.")
