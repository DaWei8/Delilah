"""Delilah Hub: AutomationsPage — "when <trigger>, do <actions>", plus the editor."""
import time

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QApplication, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout,
                             QWidget)

import automations as au
import ui_kit as ui
from ui_kit import ACCENT, C, Chip, EmptyState, IconButton, Row, Section, text

from hub_pages import kit
from hub_pages.common import Page, fmt_ts, send_to_delilah

TEMPLATES = [
    ("Morning briefing", "Weekdays at 8: your day, weather and email",
     {"trigger": {"type": "time", "at": "08:00", "days": [0, 1, 2, 3, 4]},
      "actions": [{"type": "command", "text": "daily briefing"}, {"type": "command", "text": "read my email"}]}),
    ("Urgent email alert", "Read urgent email out loud the moment it lands",
     {"trigger": {"type": "email", "category": "urgent"},
      "actions": [{"type": "say", "text": au.READ_IT["email"]}, {"type": "notify", "text": "{from}: {subject}"}]}),
    ("Meeting heads-up", "10 minutes before each calendar event",
     {"trigger": {"type": "calendar", "minutes_before": 10},
      "actions": [{"type": "say", "text": "{title} starts in {minutes} minutes."}]}),
    ("Stretch break", "Every 50 minutes, a nudge to move",
     {"trigger": {"type": "interval", "minutes": 50}, "cond": {"days": [0, 1, 2, 3, 4], "start": "09:00", "end": "18:00"},
      "actions": [{"type": "say", "text": "Time to stand up and stretch."}]}),
    ("Low battery", "Warn me below 20%",
     {"trigger": {"type": "battery", "below": 20},
      "actions": [{"type": "say", "text": "Battery is at {percent} percent. Time to plug in."}]}),
    ("New PDF in Downloads", "Tell me when a PDF finishes downloading",
     {"trigger": {"type": "file", "folder": "~/Downloads", "pattern": "*.pdf"},
      "actions": [{"type": "notify", "text": "New PDF: {file}"}]}),
    ("Good night", "Say “good night” to wind down",
     {"trigger": {"type": "voice", "phrase": "good night"},
      "actions": [{"type": "command", "text": "pause the music"}, {"type": "say", "text": "Good night. Sleep well."}]}),
    ("From another app", "A webhook that reads out what it's sent",
     {"trigger": {"type": "webhook"}, "actions": [{"type": "say", "text": "{text}"}]}),
]

TRIGGER_FIELDS = {     # type -> [(key, label, placeholder)]
    "time": [("at", "Time", "08:30 or 7pm"), ("days", "Days", "every day, weekdays, weekends, or mon, wed, fri")],
    "interval": [("minutes", "Every … minutes", "30")],
    "voice": [("phrase", "When I say", "good morning")],
    "email": [("category", "Category", ""), ("sender", "From (optional)", "name, address or @domain"),
              ("contains", "Mentioning (optional)", "invoice")],
    "notification": [("app", "App (optional)", "WhatsApp, Telegram, Slack…"), ("sender", "From (optional)", "Mum"),
                     ("contains", "Mentioning (optional)", "urgent")],
    "app_open": [("app", "App", "Spotify")],
    "calendar": [("minutes_before", "Minutes before", "10"), ("contains", "Only events mentioning (optional)", "")],
    "battery": [("below", "Below … %", "20")],
    "file": [("folder", "Folder", "~/Downloads"), ("pattern", "Only files like (optional)", "*.pdf")],
    "web": [("url", "Website or RSS feed", "https://example.com/feed"), ("every_min", "Check every … minutes", "15")],
    "webhook": [],
    "startup": [],
}
ACTION_HINT = {"say": "What should I say? e.g. Email from {from}: {subject}", "notify": "Notification text",
               "open": "App name, link or folder", "command": "Anything you'd ask me, e.g. read my email",
               "webhook": "https://… (gets the event as JSON)", "wait": "Seconds", "shell": "e.g. notify-send hi"}
TRIGGER_ICON = {"time": "clock", "interval": "timer", "voice": "mic", "email": "mail", "notification": "bell",
                "app_open": "apps", "calendar": "calendar", "battery": "power", "file": "folder", "web": "open",
                "webhook": "webhook", "startup": "power"}


def _days_from(txt: str) -> list:
    t = (txt or "").strip().lower()
    if not t or t in ("every day", "daily", "everyday", "all"):
        return []
    return au._days(t)


def _days_to(days: list) -> str:
    d = au.describe_days(days)
    return "" if d == "every day" else d.replace("every ", "")


class AutomationEditor(ui.Sheet):
    def __init__(self, parent, a: dict | None = None):
        self.a = dict(a or {})
        super().__init__(parent, "Edit automation" if self.a.get("id") else "New automation",
                         "Say it in a sentence and let Delilah fill it in, or set it up below.",
                         ico="bolt", width=600)
        dh = QHBoxLayout()
        dh.setSpacing(8)
        self.describe = QLineEdit()
        self.describe.setPlaceholderText("every weekday at 9 open Slack and read my email")
        dh.addWidget(self.describe, 1)
        fill = ui.button("Fill in", "", self._fill_from_sentence)
        fill.setAutoDefault(False)
        dh.addWidget(fill)
        self.add_field("Describe it", dh, optional=True)

        self.name = QLineEdit(self.a.get("name", ""))
        self.name.setPlaceholderText("Morning routine")
        self.add_field("Name", self.name)

        when = QVBoxLayout()
        when.setSpacing(8)
        self.ttype = QComboBox()
        for k, lbl in au.TRIGGERS.items():
            self.ttype.addItem(lbl, k)
        self.ttype.currentIndexChanged.connect(lambda _: self._build_trigger_fields())
        when.addWidget(self.ttype)
        self.tbox = QVBoxLayout()
        self.tbox.setSpacing(6)
        when.addLayout(self.tbox)
        self.tfields: dict = {}
        self.add_field("When", when)

        ch = QHBoxLayout()
        ch.setSpacing(8)
        self.c_days = QLineEdit()
        self.c_days.setPlaceholderText("Only on… (e.g. weekdays)")
        self.c_start = QLineEdit()
        self.c_start.setPlaceholderText("Only from 09:00")
        self.c_end = QLineEdit()
        self.c_end.setPlaceholderText("until 18:00")
        for w in (self.c_days, self.c_start, self.c_end):
            ch.addWidget(w)
        self.add_field("Only when", ch, optional=True)

        then = QVBoxLayout()
        then.setSpacing(6)
        self.abox = QVBoxLayout()
        self.abox.setSpacing(6)
        then.addLayout(self.abox)
        self.arows: list = []
        ah = QHBoxLayout()
        add = ui.button("Add step", "ghost", lambda: self._add_action({"type": "say", "text": ""}), ico="plus")
        add.setAutoDefault(False)
        ah.addWidget(add)
        ah.addStretch()
        then.addLayout(ah)
        self.err = self.add_field("Then", then, "Fill in details from the trigger with {from}, {subject}, {text}, "
                                                "{title}, {file}, {time}.")
        self._first = self.describe if not self.a.get("id") else self.name
        self._load(self.a)

    def _problem(self, msg: str):
        """Show what's wrong (or, with '', the usual hint) under the steps."""
        self._hint(self.err, msg, bool(msg))

    def _submit(self):
        if self.describe.hasFocus() and self.describe.text().strip():    # Enter in "Describe it" fills in, not saves
            return self._fill_from_sentence()
        self._save()

    # ---- fields
    def _load(self, a: dict):
        tr = a.get("trigger") or {"type": "time", "at": "09:00", "days": []}
        i = self.ttype.findData(tr.get("type"))
        self.ttype.blockSignals(True)
        self.ttype.setCurrentIndex(max(0, i))
        self.ttype.blockSignals(False)
        self._build_trigger_fields(tr)
        c = a.get("cond") or {}
        self.c_days.setText(_days_to(c.get("days") or []))
        self.c_start.setText(c.get("start", ""))
        self.c_end.setText(c.get("end", ""))
        for r in self.arows:
            r["w"].setParent(None)
        self.arows = []
        for x in a.get("actions") or [{"type": "say", "text": ""}]:
            self._add_action(x)

    def _build_trigger_fields(self, tr: dict | None = None):
        tr = tr or {}
        ui.clear_layout(self.tbox)
        self.tfields = {}
        k = self.ttype.currentData()
        for key, lbl, ph in TRIGGER_FIELDS.get(k, []):
            row = QHBoxLayout()
            lab = QLabel(lbl)
            lab.setFixedWidth(170)
            row.addWidget(lab)
            if key == "category":
                w = QComboBox()
                w.addItem("Any", "")
                for c in ("urgent", "important", "updates", "casual", "nonsense"):
                    w.addItem(c.title(), c)
                w.setCurrentIndex(max(0, w.findData(tr.get("category", ""))))
            else:
                w = QLineEdit()
                w.setPlaceholderText(ph)
                val = tr.get(key, "")
                if key == "days":
                    val = _days_to(val or [])
                w.setText(str(val) if val not in (None, "") else "")
            row.addWidget(w, 1)
            self.tbox.addLayout(row)
            self.tfields[key] = w
        if k == "webhook":
            url = au.webhook_url(self.a) if self.a.get("token") else ""
            self.tbox.addWidget(text(f"Address: {url}" if url else
                                     "Delilah gives it its own private address when you save. Anything that "
                                     "calls it (Zapier, n8n, a script) starts this automation; its message is {text}.",
                                     "small", wrap=True))
        self.fit()

    def _add_action(self, x: dict):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        num = QLabel(str(len(self.arows) + 1))
        num.setFixedWidth(16)
        h.addWidget(num)
        combo = QComboBox()
        for k, lbl in au.ACTIONS.items():
            combo.addItem(lbl, k)
        combo.setCurrentIndex(max(0, combo.findData(x.get("type", "say"))))
        combo.setFixedWidth(190)
        h.addWidget(combo)
        ed = QLineEdit(x.get("text", ""))
        ed.setPlaceholderText(ACTION_HINT.get(x.get("type", "say"), ""))
        combo.currentIndexChanged.connect(lambda _=0, c=combo, e=ed: e.setPlaceholderText(ACTION_HINT.get(c.currentData(), "")))
        h.addWidget(ed, 1)
        rec = {"w": w, "type": combo, "text": ed, "num": num}
        h.addWidget(IconButton("close", "Remove this step", lambda _=False, r=rec: self._remove_action(r), size=28))
        self.arows.append(rec)
        self.abox.addWidget(w)
        self.fit()

    def _remove_action(self, r):
        if r in self.arows:
            self.arows.remove(r)
            r["w"].setParent(None)
            for i, x in enumerate(self.arows):      # keep the step numbers in order
                x["num"].setText(str(i + 1))
            self.fit()

    def _fill_from_sentence(self):
        s = self.describe.text().strip()
        if not s:
            return
        r = au.parse_sentence(s)
        a = dict(self.a)
        if r["trigger"]:
            a["trigger"] = r["trigger"]
        if r["actions"]:
            a["actions"] = r["actions"]
        if not self.name.text().strip():
            self.name.setText((r["about"][:1].upper() + r["about"][1:])[:40])
        a["cond"] = self._collect().get("cond")
        self._load(a)
        self.name.setFocus()
        self._problem("" if r["trigger"] and r["actions"] else "I filled in what I understood. Check the rest.")

    def _collect(self) -> dict:
        k = self.ttype.currentData()
        tr = {"type": k}
        for key, w in self.tfields.items():
            val = w.currentData() if isinstance(w, QComboBox) else w.text().strip()
            if key == "days":
                tr["days"] = _days_from(val)
            elif key == "at":
                import re
                m = re.search(au._TIME_RE, val.lower())
                tr["at"] = (au._parse_clock(m) if m and m.group(0).strip() else None) or "09:00"
            elif key in ("minutes", "minutes_before", "below", "every_min"):
                try:
                    tr[key] = int(float(val))
                except ValueError:
                    pass
            elif val:
                tr[key] = val
        if k == "voice" and tr.get("phrase"):
            tr["phrase"] = tr["phrase"].lower().strip(" .!?\"“”")
        cond = {}
        if self.c_days.text().strip():
            cond["days"] = _days_from(self.c_days.text())
        if self.c_start.text().strip() and self.c_end.text().strip():
            import re
            ts = [au._parse_clock(re.search(au._TIME_RE, x.text().lower())) for x in (self.c_start, self.c_end)]
            if all(ts):
                cond["start"], cond["end"] = ts
        acts = [{"type": r["type"].currentData(), "text": r["text"].text().strip()} for r in self.arows
                if r["text"].text().strip() or r["type"].currentData() in ("notify",)]
        out = dict(self.a)
        out.update({"name": self.name.text().strip(), "trigger": tr, "cond": cond, "actions": acts})
        return out

    def _save(self):
        a = self._collect()
        if not a["name"]:
            a["name"] = au.describe_trigger(a["trigger"])[:40]
        problem = au.validate(a)
        if problem:
            self._problem(problem)
            return
        try:
            self.saved_id = au.save(a)
        except ValueError as e:
            self._problem(str(e))
            return
        self.accept()

    @staticmethod
    def edit(parent, a: dict | None = None) -> int | None:
        d = AutomationEditor(parent, a)
        return getattr(d, "saved_id", None) if d.exec() == QDialog.DialogCode.Accepted else None


EXAMPLES = [
    "Every weekday at 9 open Slack and read my email",
    "When I say good night, pause the music",
    "When battery drops below 20%, tell me to plug in",
    "Every 50 minutes remind me to stretch",
]


def _tag(word: str, color: str) -> QLabel:
    """The small WHEN / THEN label in front of each half of an automation."""
    t = QLabel(word)
    t.setFixedSize(46, 18)
    t.setAlignment(Qt.AlignmentFlag.AlignCenter)
    t.setStyleSheet(f"color: {color}; background: {ui.rgba(color, 0.13)}; border-radius: 6px; font-size: 10px; "
                    "font-weight: 700; letter-spacing: 0.6px;")
    return t


def _then(actions: list) -> str:
    acts = [au.describe_action(x) for x in actions or []]
    if not acts:
        return "Nothing yet"
    return (acts[0][:1].upper() + acts[0][1:]) + "".join(f", then {x}" for x in acts[1:])


def _when(a: dict) -> str:
    return au.describe({"trigger": a.get("trigger"), "cond": a.get("cond"), "actions": []}).removesuffix(" → (nothing yet)")


class AutomationsPage(Page):
    title = "Automations"
    subtitle = ("“When this happens, do that.” Describe one in plain words, start from a template, or say "
                "“Delilah, create an automation”.")

    def __init__(self):
        super().__init__()
        self.actions.addWidget(ui.button("Create by voice", "ghost", self._by_voice, ico="mic"))
        self.actions.addWidget(ui.button("New automation", "primary", lambda: self._edit(None), ico="plus"))

        self.k_on = kit.StatTile("Switched on", "bolt", "accent")
        self.k_runs = kit.StatTile("Times run", "play", "info")
        self.k_health = kit.StatTile("Health", "check", "good")
        self.body.addWidget(kit.tile_row(self.k_on, self.k_runs, self.k_health))

        # create: type it, see what Delilah understood before you save
        box, v, _ = kit.panel("Create an automation")
        self.composer = ui.Composer("Describe it: every weekday at 9 open Slack and read my email", button_text="Create")
        self.composer.submitted.connect(self._quick_create)
        self.composer.input.textChanged.connect(self._show_understood)
        v.addWidget(self.composer)
        self.understood = QWidget()
        uh = QHBoxLayout(self.understood)
        uh.setContentsMargins(6, 0, 6, 0)
        uh.setSpacing(8)
        self.u_when_tag, self.u_then_tag = _tag("WHEN", ACCENT), _tag("THEN", C["good"])
        self.u_when, self.u_then = ui.Elided("", "small"), ui.Elided("", "small")
        uh.addWidget(self.u_when_tag)
        uh.addWidget(self.u_when, 2)
        uh.addWidget(self.u_then_tag)
        uh.addWidget(self.u_then, 3)
        v.addWidget(self.understood)
        self.understood.hide()
        self.examples = ui.FlowGrid(min_col=300, spacing=6, even=True)
        for e in EXAMPLES:
            b = ui.button(f"“{e}”", "ghost", lambda _=False, t=e: self._use_example(t))
            b.setToolTip("Put this in the box so you can change it")
            b.setStyleSheet("text-align: left;")
            self.examples.add(b)
        v.addWidget(self.examples)
        v.addWidget(text("Automations never send or post messages for you.", "faint"))
        self.body.addWidget(box)

        box, v, self.list_note = kit.panel("Your automations")
        self.list = QVBoxLayout()
        self.list.setSpacing(2)
        v.addLayout(self.list)
        self.body.addWidget(box)

        box, v, note = kit.panel("Start from a template")
        note.setText("Opens ready to edit")
        grid = ui.FlowGrid(min_col=230, spacing=10, even=True)
        for name, desc, spec in TEMPLATES:
            grid.add(self._template_tile(name, desc, spec))
        v.addWidget(grid)
        self.body.addWidget(box)

        self.runs_box, v, self.runs_note = kit.panel("Recent runs")
        self.runs = kit.ItemList(col_w=120, clickable=False)
        v.addWidget(self.runs)
        self.body.addWidget(self.runs_box)
        self.body.addStretch()
        self._sig = None

    # ---- creating
    def _show_understood(self, t: str):
        """Under the box, what Delilah makes of the sentence so far."""
        r = au.parse_sentence(t) if t.strip() else {"trigger": None, "actions": []}
        self.understood.setVisible(bool(t.strip()))
        self.examples.setVisible(not t.strip())
        ok_w, ok_t = bool(r["trigger"]), bool(r["actions"])
        self.u_when.setText(au.describe_trigger(r["trigger"]) if ok_w else "Say when: “every day at 8”, “when I get an email”…")
        self.u_then.setText(_then(r["actions"]) if ok_t else "Say what to do: “read my email”, “open Slack”…")
        for lbl, ok in ((self.u_when, ok_w), (self.u_then, ok_t)):
            lbl.setStyleSheet("" if ok else f"color: {C['mute']};")
            lbl.setToolTip(lbl._full if ok else "")

    def _use_example(self, t: str):
        self.composer.input.setText(t)
        self.composer.input.setFocus()

    def _quick_create(self, t: str):
        r = au.parse_sentence(t)
        a = {"name": "", "trigger": r["trigger"], "actions": r["actions"]}
        about = r["about"]
        a["name"] = (about[:1].upper() + about[1:])[:40]
        if r["trigger"] and r["actions"] and not au.validate(a):
            au.save(a)
            self.composer.clear()
            self.toast(f"Saved: {au.describe(a)}")
            self.refresh(True)
            return
        if r["trigger"] and r["actions"]:
            self.toast(au.validate(a))
            return
        if AutomationEditor.edit(self, a):
            self.composer.clear()
            self.refresh(True)

    def _by_voice(self):
        if send_to_delilah("create an automation"):
            self.toast("Delilah is listening. Answer her questions out loud.")
        else:
            self.toast("Delilah isn't running. Start her, then try again.")

    def _edit(self, a: dict | None):
        if AutomationEditor.edit(self, a):
            self.toast("Automation saved.")
            self.refresh(True)

    def _template_tile(self, name: str, desc: str, spec: dict) -> QWidget:
        w = QFrame()
        w.setObjectName("tpl")
        w.setStyleSheet(f"QFrame#tpl {{ background: {C['surface']}; border: 1px solid {C['line']}; border-radius: 16px; }}"
                        f"QFrame#tpl:hover {{ border-color: {ACCENT}; background: {C['hover']}; }}"
                        "QFrame#tpl QLabel { background: transparent; border: none; }")
        w.setCursor(Qt.CursorShape.PointingHandCursor)
        w.setToolTip(f"{_when(spec)}\n→ {_then(spec['actions'])}")
        h = QHBoxLayout(w)
        h.setContentsMargins(12, 12, 12, 12)
        h.setSpacing(10)
        h.addWidget(self._icon_dot(spec["trigger"]["type"], ACCENT), 0, Qt.AlignmentFlag.AlignTop)
        v = QVBoxLayout()
        v.setSpacing(2)
        v.addWidget(text(name, "heading"))
        v.addWidget(text(desc, "small", wrap=True))
        v.addStretch()
        h.addLayout(v, 1)
        w.mouseReleaseEvent = lambda e, s=spec, n=name: self._edit(dict(s, name=n))
        return w

    @staticmethod
    def _icon_dot(trigger_type: str, color: str) -> QLabel:
        ic = QLabel()
        ic.setFixedSize(34, 34)
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ic.setPixmap(ui.icon(TRIGGER_ICON.get(trigger_type, "bolt"), color, 16).pixmap(16, 16))
        ic.setStyleSheet(f"background: {ui.rgba(color, 0.13)}; border-radius: 17px;")
        return ic

    # ---- list
    def _run(self, a: dict):
        if send_to_delilah(f"run automation #{a['id']}"):
            self.toast(f"Running {a['name']}.")
        else:
            self.toast("Delilah isn't running, so automations can't run right now.")

    def _toggle(self, a: dict, on: bool):
        au.set_enabled(a["id"], on)
        self.toast(f"{a['name']} is {'on' if on else 'off'}.")
        self.refresh(True)

    def _delete(self, a: dict):
        if ui.Confirm.ask(self, "Delete automation?", f"“{a['name']}” will stop running and be removed.",
                          "Delete", danger=True):
            au.delete(a["id"])
            self.refresh(True)

    def _copy_hook(self, a: dict):
        QApplication.clipboard().setText(au.webhook_url(a))
        self.toast("Webhook address copied. It works on this computer; use a tunnel to reach it from the internet.")

    def refresh(self, force: bool = False):
        autos = au.all_automations()
        runs = au.recent_runs(12)
        sig = (len(autos), max((a["updated"] for a in autos), default=0), sum(a["runs"] for a in autos),
               tuple(a["enabled"] for a in autos), runs[0]["id"] if runs else 0, int(time.time()) // 3600)
        if sig == self._sig and not force:
            return
        self._sig = sig
        on = sum(1 for a in autos if a["enabled"])
        failed = [a for a in autos if (a.get("last_result") or "").startswith("error")]
        last = max((a["last_run"] or 0 for a in autos), default=0)
        self.k_on.set(str(on), f"of {len(autos)} automation{'s' if len(autos) != 1 else ''}" if autos else "None yet")
        self.k_runs.set(str(sum(a["runs"] for a in autos)), f"Last: {fmt_ts(last)}" if last else "Nothing has run yet")
        self.k_health.color = "bad" if failed else "good"
        self.k_health.icon_name = "close" if failed else "check"
        self.k_health.set(f"{len(failed)} failed" if failed else "All good",
                          ", ".join(a["name"] for a in failed) if failed else "No errors on the last runs",
                          value_color="bad" if failed else "")
        self.list_note.setText(f"{on} on · {len(autos) - on} off" if autos else "")
        ui.clear_layout(self.list)
        if not autos:
            self.list.addWidget(EmptyState(
                "bolt", "No automations yet",
                "Describe one above, pick a template below, or say “Delilah, create an automation”."))
        for i, a in enumerate(autos):
            if i:
                d = QFrame()
                d.setObjectName("divider")
                self.list.addWidget(d)
            self.list.addWidget(self._row(a))

        self.runs_box.setVisible(bool(runs))
        self.runs_note.setText(f"Last {len(runs)}" if runs else "")
        self.runs.set_rows([{
            "title": r["name"], "sub": r["detail"], "icon": "check" if r["ok"] else "close",
            "color": "good" if r["ok"] else "bad", "right": fmt_ts(r["ts"]),
            "pill": None if r["ok"] else ("Failed", "bad"),
            "tip": f"Started by: {r['event']}" if r.get("event") else "",
        } for r in runs])

    def _row(self, a: dict) -> QWidget:
        on = bool(a["enabled"])
        failed = (a.get("last_result") or "").startswith("error")
        w = QFrame()
        w.setObjectName("autorow")
        w.setStyleSheet(f"QFrame#autorow {{ background: transparent; border: none; border-radius: 14px; }}"
                        f"QFrame#autorow:hover {{ background: {C['hover']}; }}"
                        "QFrame#autorow QLabel { background: transparent; border: none; }")
        w.setCursor(Qt.CursorShape.PointingHandCursor)
        w.setToolTip("Click to edit")
        h = QHBoxLayout(w)
        h.setContentsMargins(8, 10, 8, 10)
        h.setSpacing(12)
        h.addWidget(self._icon_dot(a["trigger"].get("type"), ACCENT if on else C["mute"]), 0, Qt.AlignmentFlag.AlignTop)

        v = QVBoxLayout()
        v.setSpacing(5)
        top = QHBoxLayout()
        top.setSpacing(8)
        name = ui.Elided(a["name"], "heading")
        if not on:
            name.setStyleSheet(f"color: {C['mute']};")
        top.addWidget(name, 1)
        status = text("Last run failed" if failed else f"Ran {a['runs']}× · last {fmt_ts(a['last_run'])}" if a["runs"]
                      else "Hasn't run yet" if on else "Switched off", "faint")
        if failed:
            status.setStyleSheet(f"color: {C['bad']};")
            status.setToolTip(a["last_result"])
        top.addWidget(status)
        v.addLayout(top)
        for word, col, line in (("WHEN", ACCENT, _when(a)), ("THEN", C["good"], _then(a.get("actions")))):
            r = QHBoxLayout()
            r.setSpacing(8)
            r.addWidget(_tag(word, col if on else C["mute"]))
            lbl = ui.Elided(line, "small")
            lbl.setToolTip(line)
            r.addWidget(lbl, 1)
            v.addLayout(r)
        h.addLayout(v, 1)

        acts = [IconButton("play", "Run it now", lambda _=False, x=a: self._run(x), size=30),
                IconButton("edit", "Edit", lambda _=False, x=a: self._edit(x), size=30)]
        if a["trigger"].get("type") == "webhook":
            acts.append(IconButton("copy", "Copy webhook address", lambda _=False, x=a: self._copy_hook(x), size=30))
        acts.append(IconButton("trash", "Delete", lambda _=False, x=a: self._delete(x), size=30))
        for b in acts:
            h.addWidget(b)
        sw = ui.ToggleSwitch(on)
        sw.setToolTip("Switch this automation off" if on else "Switch this automation on")
        sw.toggled.connect(lambda state, x=a: self._toggle(x, state))
        h.addSpacing(4)
        h.addWidget(sw)
        w.mouseReleaseEvent = lambda e, x=a: self._edit(x) if e.button() == Qt.MouseButton.LeftButton else None
        return w
