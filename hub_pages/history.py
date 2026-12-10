"""Delilah Hub: HistoryPage."""
import datetime as dt
import json
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QFileDialog, QFrame, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

import store
import ui_kit as ui
from ui_kit import ACCENT, C, Chip, EmptyState, Row, Section, Segmented, esc, text

from hub_pages.common import ROUTE_COL, day_name, fmt_time, fmt_ts, mono_lead


# ---------------------------------------------------------------------- History (list + inspector)
class HistoryPage(QWidget):
    """Master-detail: requests on the left grouped by day, the selected one explained on the right."""
    title = "History"
    scrolls = False

    def __init__(self):
        super().__init__()
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(40, 30, 28, 0)
        lv.setSpacing(18)
        top = QHBoxLayout()
        head = QVBoxLayout()
        head.setSpacing(4)
        head.addWidget(text("History", "display"))
        self.sub = text("Everything you've asked, what Delilah did, and what she saw.", "desc", wrap=True)
        head.addWidget(self.sub)
        top.addLayout(head, 1)
        top.addWidget(ui.overflow_menu(self, [("Export as JSON…", self._export), None,
                                              ("Clear all history…", self._clear_all, True)]), 0, Qt.AlignmentFlag.AlignTop)
        lv.addLayout(top)
        kpi_g = ui.FlowGrid(min_col=150, spacing=12)
        self.k_reqs = ui.GradientHeroCard("Requests", "0", "Matching filter", 0.0, "violet", "history", compact=True)
        self.k_ok = ui.GradientHeroCard("Success Rate", "100%", "Completed cleanly", 1.0, "emerald", "check", compact=True)
        self.k_lat = ui.GradientHeroCard("Median Speed", "—", "Response latency", 0.0, "sky", "timer", compact=True)
        for c in (self.k_reqs, self.k_ok, self.k_lat):
            kpi_g.add(c)
        lv.addWidget(kpi_g)
        bar_w = ui.AdaptiveBox(breakpoint=600, spacing=10)
        bar = bar_w.box
        self.filter = Segmented([("all", "All"), ("agent", "Agent"), ("skill", "Skills"), ("rule", "Commands"),
                                 ("failed", "Failed")])
        self.filter.changed.connect(lambda _: (setattr(self, "_limit", self.PAGE), self.refresh(True)))
        bar.addWidget(self.filter)
        bar.addStretch()
        self.search = ui.SearchField("Search")
        self.search.setMinimumWidth(150)
        self.search.setMaximumWidth(240)
        self.search.textChanged.connect(lambda _: (setattr(self, "_limit", self.PAGE), self.refresh(True)))
        bar.addWidget(self.search)
        lv.addWidget(bar_w)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        inner.setObjectName("listcanvas")
        inner.setStyleSheet("QWidget#listcanvas { background: transparent; }")
        sc.setStyleSheet("QScrollArea { background: transparent; }")
        self.list = QVBoxLayout(inner)
        self.list.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)
        self.list.setContentsMargins(0, 0, 8, 24)
        self.list.setSpacing(18)
        self.list.addStretch()
        sc.setWidget(inner)
        lv.addWidget(sc, 1)
        outer.addWidget(left, 1)
        self.inspector = ui.Inspector(400)
        outer.addWidget(self.inspector)
        self._rows_by_id, self._sel, self._sig = {}, None, None
        self._limit = self.PAGE
        self._show_placeholder()

    PAGE = 60      # rows built at once: hundreds of rows at a time can overload the Wayland connection

    def _more(self):
        self._limit += self.PAGE
        self.refresh(True)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        # detail panel takes a third of the page, 340-420 px; hidden on narrow windows until a row is picked
        w = self.width()
        self.inspector.setFixedWidth(max(340, min(420, w // 3)))
        self.inspector.setVisible(w >= 760 or self._sel is not None)

    def toast(self, msg, action="", cb=None):
        ui.toast(self, msg, action, cb)

    def _show_placeholder(self):
        self.inspector.clear()
        self.inspector.add(EmptyState("history", "Select a request",
                                      "See what Delilah replied, which tools she used, any questions she asked, "
                                      "and the context she had.", width=300))
        self.inspector.v.addStretch()

    def refresh(self, force=False):
        q = f"%{self.search.text().strip()}%"
        f = self.filter.current
        sql = "SELECT * FROM history WHERE (command LIKE ? OR response LIKE ?)"
        args = [q, q]
        if f == "failed":
            sql += " AND ok = 0"
        elif f == "rule":
            sql += " AND route IN ('rule','calc','cache','router','routine','')"
        elif f != "all":
            sql += " AND route = ?"
            args.append(f)
        with store.db() as con:
            rows = [dict(r) for r in con.execute(sql + " ORDER BY id DESC LIMIT 400", args)]
        sig = (f, q, len(rows), rows[0]["id"] if rows else 0, self._limit)
        if sig == self._sig and not force:
            return
        self._sig = sig
        n_ok = sum(1 for r in rows if r.get("ok"))
        ok_pct = int(round(100 * n_ok / len(rows))) if rows else 100
        ms = sorted(int(r.get("duration_ms") or 0) for r in rows if r.get("duration_ms"))
        med_txt = f"{ms[len(ms) // 2] / 1000:.1f}s" if ms else "—"
        self.k_reqs.set_data(str(len(rows)), "Logged commands", min(1.0, len(rows) / 100.0))
        self.k_ok.set_data(f"{ok_pct}%", f"{n_ok} succeeded", ok_pct / 100.0)
        self.k_lat.set_data(med_txt, "Median response", min(1.0, 1.0 - (ms[len(ms) // 2] / 6000.0)) if ms else 0.0)
        ui.clear_layout(self.list)
        self._rows_by_id = {}
        if not rows:
            self.list.addWidget(EmptyState("history", "No requests" if q == "%%" else "No matches",
                                           "Requests you make by voice or in the bar above appear here."))
            self.list.addStretch()
            return
        days: dict = {}
        shown = rows[:self._limit]
        for r in shown:
            days.setdefault(dt.datetime.fromtimestamp(r["ts"]).date(), []).append(r)
        for d in sorted(days, reverse=True):
            sec = Section(day_name(d), len(days[d]))
            for r in days[d]:
                trailing = [Chip(r["route"] or "rule", ROUTE_COL.get(r["route"], C["dim"]), 52)]
                if not r["ok"]:
                    trailing.insert(0, ui.icon_label("close", C["bad"], 14))
                row = Row(r["command"], (r["response"] or "—").replace("\n", " "), leading=mono_lead(fmt_time(r["ts"])),
                          trailing=trailing, data=r["id"])
                row.clicked.connect(self._select)
                self._rows_by_id[r["id"]] = (row, r)
                if r["id"] == self._sel:
                    row.set_selected(True)
                sec.add(row)
            self.list.addWidget(sec)
        if len(rows) > len(shown):
            more = ui.button(f"Show {min(self.PAGE, len(rows) - len(shown))} more  ·  {len(rows) - len(shown)} older",
                             "ghost", self._more)
            self.list.addWidget(more, 0, Qt.AlignmentFlag.AlignHCenter)
        self.list.addStretch()

    def _select(self, rid):
        for k, (row, _) in self._rows_by_id.items():
            row.set_selected(k == rid)
        self._sel = rid
        self.inspector.setVisible(True)
        self._inspect(self._rows_by_id[rid][1])

    def _inspect(self, r):
        ins = self.inspector
        ins.clear()
        t = text(r["command"], "title", wrap=True)
        t.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        ins.add(t)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        chips.addWidget(Chip(r["route"] or "rule", ROUTE_COL.get(r["route"], C["dim"])))
        chips.addWidget(Chip("handled" if r["ok"] else "failed", C["good"] if r["ok"] else C["bad"]))
        chips.addWidget(Chip(f"{r['duration_ms'] / 1000:.1f} s", C["dim"], mono=True))
        chips.addStretch()
        w = QWidget()
        w.setLayout(chips)
        ins.add(w)
        ins.add(text(fmt_ts(r["ts"]), "faint"))
        ins.section("Delilah replied", r["response"] or "—")

        try:
            actions = json.loads(r["actions"] or "[]")
        except Exception:
            actions = []
        steps = QWidget()
        sl = QVBoxLayout(steps)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(8)
        for a in actions if isinstance(actions, list) else []:
            if not isinstance(a, dict):
                continue
            if "kev" in a:
                k = a["kev"]
                sl.addWidget(self._step("spark", f"Decided: {k.get('route', '?').replace('_', ' ')}",
                                        f"confidence {k.get('confidence', 0):.2f} · {k.get('ms', 0)} ms"))
            elif "clarifications" in a:
                for c in a["clarifications"]:
                    sl.addWidget(self._step("speak", f"Asked: {c.get('q', '')}", f"You said: {c.get('a') or '(no answer)'}"))
            elif "tool" in a:
                args = ", ".join(f"{k}={v}" for k, v in (a.get("args") or {}).items())
                sl.addWidget(self._step("chevron", a["tool"].replace("_", " ").capitalize() + (f" ({args})" if args else ""),
                                        str(a.get("result", ""))[:160]))
            elif "action" in a:
                sl.addWidget(self._step("chevron", f"{a['action'].replace('_', ' ').capitalize()} {a.get('target', '')}", ""))
        if sl.count():
            ins.section("What she did", steps)

        try:
            ctx = json.loads(r["context"] or "{}")
        except Exception:
            ctx = {}
        pairs = []
        if ctx.get("window"):
            pairs.append(("Window", f"{ctx['window'].get('app', '')} — {ctx['window'].get('title', '')}"))
        for k, lbl in (("selection", "Selected text"), ("clipboard", "Clipboard"), ("playing", "Playing"),
                       ("battery", "Battery"), ("weather", "Weather"), ("now", "Time")):
            if ctx.get(k):
                pairs.append((lbl, str(ctx[k])[:220]))
        if pairs:
            ins.section("What she saw", ins.kv(pairs))
        ins.v.addStretch()
        h = QHBoxLayout()
        h.addWidget(ui.button("Copy request", "", lambda: (QApplication.clipboard().setText(r["command"]), self.toast("Copied."))))
        h.addStretch()
        h.addWidget(ui.button("Delete", "ghost", lambda: self._delete(r), ico="trash"))
        foot = QWidget()
        foot.setLayout(h)
        ins.add(foot)

    @staticmethod
    def _step(ico, title, detail):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)
        h.addWidget(ui.icon_label(ico, ACCENT, 14), 0, Qt.AlignmentFlag.AlignTop)
        v = QVBoxLayout()
        v.setSpacing(1)
        v.addWidget(text(esc(title), "body", wrap=True))
        if detail:
            v.addWidget(text(esc(detail), "faint", wrap=True))
        h.addLayout(v, 1)
        return w

    def _delete(self, r):
        with store.db() as con:
            con.execute("DELETE FROM history WHERE id=?", (r["id"],))
        self._sel = None
        self.inspector.setVisible(self.width() >= 760)
        self._show_placeholder()
        self.toast("Request deleted.")
        self.refresh(True)

    def _clear_all(self):
        if ui.Confirm.ask(self, "Clear all history?", "Every request, reply and the context Delilah saw will be deleted. "
                                                      "Alarms, reminders and memory are kept.", "Clear history"):
            with store.db() as con:
                con.execute("DELETE FROM history")
            self._show_placeholder()
            self.toast("History cleared.")
            self.refresh(True)

    def _export(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export history", str(Path.home() / "delilah-history.json"), "JSON (*.json)")
        if path:
            with store.db() as con:
                rows = [dict(r) for r in con.execute("SELECT * FROM history ORDER BY id")]
            Path(path).write_text(json.dumps(rows, indent=2, ensure_ascii=False))
            self.toast(f"Exported {len(rows)} requests.")
