"""The budget planner: pick a template, see it worked out on your own income and spending, change any limit,
and keep the result as a template of your own. Opened from the Budget card on the Finance page."""
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QScrollArea, QVBoxLayout,
                             QWidget)

import ui_kit as ui
from ui_kit import C, IconButton, text

from hub_pages.money import Sheet, _fmt


def _num(v: float) -> str:
    return f"{v:,.2f}".rstrip("0").rstrip(".") if v % 1 else f"{v:,.0f}"


class TemplateTile(QFrame):
    """One template: its name, what it is in a few words, and a small button to take it off the list."""
    picked = pyqtSignal(str)
    removed = pyqtSignal(str)

    def __init__(self, tpl: dict):
        super().__init__()
        self.tid = tpl["id"]
        self.setObjectName("optiontile")
        self.setProperty("surface", "raised")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setToolTip(tpl["note"])
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 7, 6, 7)
        h.setSpacing(6)
        col = QVBoxLayout()
        col.setSpacing(1)
        name = ui.Elided(tpl["name"], "optiontitle")
        col.addWidget(name)
        col.addWidget(ui.Elided(tpl["tag"], "faint"))
        h.addLayout(col, 1)
        x = IconButton("close", "Remove this template" + (" (you can bring it back)" if tpl["builtin"] else ""),
                       lambda: self.removed.emit(self.tid), size=26)
        x.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        h.addWidget(x, 0, Qt.AlignmentFlag.AlignTop)

    def set_active(self, on: bool):
        if bool(self.property("active")) != on:
            self.setProperty("active", on)
            ui.repolish(self)
            for w in self.findChildren(QLabel):
                ui.repolish(w)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.picked.emit(self.tid)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.picked.emit(self.tid)
        else:
            super().keyPressEvent(e)


class BudgetPlanner(Sheet):
    """ask() returns True when a budget was put in place."""

    def __init__(self, parent, fin):
        screen = QGuiApplication.primaryScreen()
        room = (screen.availableGeometry().height() if screen else 900) - 330
        self.f = fin
        self.prof = fin.spending_profile()
        self.current = {b["category"]: b["amount"] for b in fin.budgets()}
        plan = fin.budget_plan()
        super().__init__(parent, "Plan your budget",
                         "Start from a template, then change any limit until it fits. Limits are for a month.",
                         icon="wallet", kind="in", confirm="Use this budget", width=920)
        tall = max(250, min(430, room - 130))
        # two columns: what you start from on the left, the limits it gives you on the right
        outer, cols = self.form, QHBoxLayout()
        cols.setSpacing(24)
        left, right = QVBoxLayout(), QVBoxLayout()
        for c in (left, right):
            c.setSpacing(12)
        lw = QWidget()
        lw.setFixedWidth(300)
        lw.setLayout(left)
        left.setContentsMargins(0, 0, 0, 0)
        cols.addWidget(lw)
        cols.addLayout(right, 1)
        outer.addLayout(cols)
        self.form = left
        self.tid = ""                # the template the limits came from ("" = your own numbers)
        self.touched = False         # a limit was changed by hand since the template was applied
        self.base = 0.0              # the income the limits are measured against
        self.rows: dict[str, QLineEdit] = {}
        self.done = False

        # ---- income
        p = self.prof
        start = plan.get("income") or p["income_avg"]
        self.income = self._edit("e.g. 400,000 or 400k", _num(round(start, -3) or round(start)) if start else "")
        if p["months"]:
            spent = sum(p["usual"].values())
            hint = (f"Over your last {p['months']} month{'s' if p['months'] != 1 else ''} Delilah saw about "
                    f"{_fmt(p['income_avg'], short=True)} a month come in and {_fmt(spent, short=True)} go out. "
                    "Change this to what you really expect.")
        else:
            hint = "What you expect to earn in a normal month."
        self.income_hint = self._field("Monthly income", self.income, hint)
        self.income.textChanged.connect(self._income_changed)
        self.income.editingFinished.connect(lambda: self._tidy(self.income))

        # ---- templates
        self.restore = ui.button("", "link", self._restore)
        self.restore.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.add_group("Templates", self.restore)
        self.tiles_box = QVBoxLayout()
        self.tiles_box.setSpacing(6)
        left.addWidget(self._scroller(self.tiles_box, tall - 96), 1)

        self.form = right
        self.why = text("", "sheetquote", wrap=True)
        self.why.setTextFormat(Qt.TextFormat.RichText)
        self.why.setMinimumHeight(78)
        right.addWidget(self.why)

        # ---- limits
        self.add_btn = ui.button("Add a category", "ghost", self._add_menu, ico="plus")
        self.add_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.add_group("Your limits", self.add_btn)
        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(6)
        self.empty = text("No limits yet. Pick a template on the left, or add a category.", "faint", wrap=True)
        holder = QVBoxLayout()
        holder.setSpacing(6)
        holder.addLayout(self.rows_box)
        holder.addWidget(self.empty)
        right.addWidget(self._scroller(holder, tall - 80), 1)
        self.form = outer

        # ---- the running total sits above the buttons, outside the scrolling part
        self.total = text("", "small", wrap=True)
        self.total.setTextFormat(Qt.TextFormat.RichText)
        v = self._card.layout()
        v.insertWidget(v.count() - 4, self.total)        # above the divider
        v.insertSpacing(v.count() - 5, 14)
        self.keep = ui.button("Save as a template", "ghost", self._save_template, ico="star")
        self.keep.setAutoDefault(False)
        self.keep.setToolTip("Keep these limits as a template of your own. It is stored as shares of your income, "
                             "so it still fits when your income changes.")
        self.foot.insertWidget(0, self.keep)

        self._draw_tiles()
        if self.current:
            self.base = self._income()
            self._fill(self.current)
            self.why.setText("These are the limits you have now. Pick a template to start again, or adjust them here.")
        else:
            ts = fin.budget_templates()
            if ts:
                self._pick(ts[0]["id"])
            else:
                self._fill({})

    @staticmethod
    def _scroller(layout, height: int) -> QScrollArea:
        sc = QScrollArea()
        sc.setObjectName("sheetscroll")
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sc.setFixedHeight(height)
        inner = QWidget()
        layout.setContentsMargins(0, 0, 10, 0)
        box = QVBoxLayout(inner)
        box.setContentsMargins(0, 0, 0, 0)
        box.addLayout(layout)
        box.addStretch()
        sc.setWidget(inner)
        return sc

    # ---- income
    def _income(self) -> float:
        return self.f.parse_amount(self.income.text()) or 0.0

    def _tidy(self, e: QLineEdit):
        v = self.f.parse_amount(e.text())
        if v is not None and e.text() != _num(v):
            e.setText(_num(v))

    def _income_changed(self, *_):
        if self.tid and not self.touched:
            self._pick(self.tid)          # the plan follows the income until you change a limit yourself
        else:
            self.base = self._income()
            self._totals()

    # ---- templates
    def _draw_tiles(self):
        ui.clear_layout(self.tiles_box)
        self.tiles = {}
        ts = self.f.budget_templates()
        for i, t in enumerate(ts):
            tile = TemplateTile(t)
            tile.picked.connect(self._pick)
            tile.removed.connect(self._remove)
            tile.set_active(t["id"] == self.tid)
            self.tiles[t["id"]] = tile
            self.tiles_box.addWidget(tile)
        if not ts:
            self.tiles_box.addWidget(text("No templates left. Bring the originals back, or build your own limits "
                                          "and save them as a template.", "faint", wrap=True))
        n = self.f.hidden_templates()
        self.restore.setText(f"Bring back {n} removed" if n else "")
        self.restore.setVisible(bool(n))

    def _pick(self, tid: str):
        tpl = next((t for t in self.f.budget_templates() if t["id"] == tid), None)
        if not tpl:
            return
        plan = self.f.plan_from_template(tpl, self._income(), self.prof)
        self.tid, self.touched, self.base = tid, False, plan["income"]
        for k, tile in self.tiles.items():
            tile.set_active(k == tid)
        needs_income = tpl.get("mode") != "history" and plan["income"] <= 0
        self.why.setText("Type your monthly income above to see this plan worked out." if needs_income
                         else f"<b>{tpl['name']}.</b> {tpl['note']}<br>{plan['why']}")
        self._fill({} if needs_income else plan["limits"])

    def _remove(self, tid: str):
        tpl = next((t for t in self.f.budget_templates() if t["id"] == tid), None)
        if not tpl:
            return
        if not tpl["builtin"] and not ui.Sheet.confirm(
                self, f"Remove “{tpl['name']}”?", "This is a template you made. Your current limits stay as they are.",
                confirm="Remove"):
            return
        self.f.remove_template(tid)
        if self.tid == tid:
            self.tid = ""
        self._draw_tiles()

    def _restore(self):
        self.f.restore_templates()
        self._draw_tiles()

    def _save_template(self):
        limits, bad = self._limits()
        if bad or not limits:
            return ui.toast(self, "Fix the highlighted amount first" if bad else "Add at least one limit first")
        if self.base <= 0:
            self.income.setFocus()
            return ui.toast(self, "Type your monthly income first, so the template can scale with it")
        d = ui.Sheet(self, "Save as a template", "It joins the list, ready to use on any income.", ico="star")
        d.add_text("name", "Name", "e.g. School-fees term", required="Give it a name")
        while True:
            v = d.ask()
            if v is None:
                return
            err = self.f.save_template(v["name"], limits, self.base, max(0.0, self.base - sum(limits.values())))
            if not err:
                break
            ui.toast(self, err)
        self.tid = self.f.budget_templates()[-1]["id"]
        self.touched = True               # keep the numbers on screen exactly as saved
        self._draw_tiles()
        self.why.setText(f"<b>{v['name']}.</b> Your own template, saved from these limits.")
        ui.toast(self, f"“{v['name']}” saved as a template")

    # ---- limits
    def _fill(self, limits: dict):
        ui.clear_layout(self.rows_box)
        self.rows = {}
        for cat in sorted(limits, key=lambda c: -limits[c]):
            self._add_row(cat, limits[cat])
        self._totals()

    def _add_row(self, cat: str, amount: float | None):
        row = QFrame()
        row.setObjectName("budrow")
        row.setStyleSheet(f"QFrame#budrow {{ background: {C['field']}; border-radius: 12px; }}"
                          "QFrame#budrow QLabel { background: transparent; }")
        h = QHBoxLayout(row)
        h.setContentsMargins(12, 6, 6, 6)
        h.setSpacing(10)
        dot = QLabel()
        dot.setFixedSize(10, 10)
        dot.setStyleSheet(f"background: {self.f.CAT_COLORS.get(cat, '#9ca3af')}; border-radius: 5px;")
        h.addWidget(dot, 0, Qt.AlignmentFlag.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addWidget(ui.Elided(cat, "body"))
        usual = self.prof["usual"].get(cat, 0)
        kind = "A need" if cat in self.f.NEEDS else "A want" if cat in self.f.WANTS else "Saving"
        col.addWidget(ui.Elided(f"{kind}  ·  you usually spend {_fmt(round(usual), short=True)}" if usual >= 1
                                else f"{kind}  ·  nothing spent here lately", "faint"))
        h.addLayout(col, 1)
        e = QLineEdit(_num(amount) if amount else "")
        e.setPlaceholderText("Limit")
        e.setFixedWidth(132)
        e.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        e.setToolTip(f"Monthly limit for {cat}. You can type 25,000 or 25k.")
        e.textEdited.connect(self._edited)
        e.editingFinished.connect(lambda: self._tidy(e))
        h.addWidget(e)
        x = IconButton("close", f"Take {cat} out of the budget", lambda: self._drop(cat), size=28)
        x.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        h.addWidget(x)
        self.rows_box.addWidget(row)
        self.rows[cat] = e
        return e

    def _edited(self, *_):
        self.touched = True
        self._totals()

    def _drop(self, cat: str):
        e = self.rows.pop(cat, None)
        if e is not None:
            row = e.parentWidget()
            self.rows_box.removeWidget(row)
            row.hide()
            row.deleteLater()
        self.touched = True
        self._totals()

    def _add_menu(self):
        free = [c for c in self.f.BUDGET_CATEGORIES if c not in self.rows]
        if not free:
            return ui.toast(self, "Every category is already in the budget")
        m = QMenu(self)
        usual = self.prof["usual"]
        for c in sorted(free, key=lambda c: -usual.get(c, 0)):
            label = f"{c}   ·   usually {_fmt(round(usual[c]), short=True)}" if usual.get(c, 0) >= 1 else c
            m.addAction(label.replace("&", "&&"), lambda c=c: self._add(c))
        m.exec(self.add_btn.mapToGlobal(self.add_btn.rect().bottomLeft()))

    def _add(self, cat: str):
        usual = self.prof["usual"].get(cat, 0)
        e = self._add_row(cat, self.f._round_limit(usual) if usual >= 500 else None)
        self.touched = True
        self._totals()
        e.setFocus()
        e.selectAll()

    def _limits(self) -> tuple[dict, bool]:
        """(category -> amount for the rows that have one, whether any row can't be read)."""
        out, bad = {}, False
        for cat, e in self.rows.items():
            t = e.text().strip()
            v = self.f.parse_amount(t) if t else None
            wrong = bool(t) and (v is None or v < 0)
            bad = bad or wrong
            if bool(e.property("error")) != wrong:
                e.setProperty("error", wrong)
                ui.repolish(e)
            if v and not wrong:
                out[cat] = v
        return out, bad

    def _totals(self):
        f = self.f
        limits, bad = self._limits()
        self.empty.setVisible(not self.rows)
        total = sum(limits.values())
        self.ok.setEnabled(bool(limits) and not bad)
        self.keep.setEnabled(bool(limits) and not bad)
        if bad:
            return self.total.setText(f"<span style='color:{C['bad']}'>One of the limits isn't a number. "
                                      "Type it like 25,000 or 25k.</span>")
        if not limits:
            return self.total.setText("")
        n = len(limits)
        head = f"<b>{_fmt(total)}</b> across {n} limit{'s' if n != 1 else ''}"
        if self.base <= 0:
            return self.total.setText(head + ". Add your income to see what's left to put aside.")
        needs = sum(v for c, v in limits.items() if c in f.NEEDS)
        wants = sum(v for c, v in limits.items() if c in f.WANTS)
        left = self.base - total
        built = "" if abs(self.base - self._income()) < 1 else " this plan is built on"
        if left >= 0:
            aside = left + (total - needs - wants)
            line = (f"{head}, leaving <b>{_fmt(left)}</b> to put aside from {_fmt(self.base)}{built}."
                    f"<br><span style='color:{C['mute']}'>Needs {needs / self.base * 100:.0f}%  ·  "
                    f"Wants {wants / self.base * 100:.0f}%  ·  Put aside {aside / self.base * 100:.0f}%</span>")
        else:
            line = (f"{head}. That is <b style='color:{C['bad']}'>{_fmt(-left)} more</b> than the "
                    f"{_fmt(self.base)}{built}. Lower a limit or two, or use it knowing it spends more than comes in.")
        self.total.setText(line)

    # ---- finish
    def _submit(self):
        limits, bad = self._limits()
        if bad or not limits:
            return
        gone = [c for c in self.current if c not in limits]
        if gone and not ui.Sheet.confirm(
                self, "Replace your current budget?",
                f"{len(gone)} limit{'s' if len(gone) != 1 else ''} you have now will be removed: {', '.join(gone)}.",
                confirm="Replace", danger=False):
            return
        tpl = next((t for t in self.f.budget_templates() if t["id"] == self.tid), None)
        name = tpl["name"] if tpl and not (self.touched and tpl["builtin"]) else \
            (tpl["name"] + ", adjusted" if tpl else "")
        self.f.apply_plan(limits, name, self.base, max(0.0, self.base - sum(limits.values())))
        self.done = True
        self.accept()

    def ask(self) -> bool:
        self.exec()
        return self.done
