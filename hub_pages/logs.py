"""Delilah Hub: LogsPage."""
import subprocess

from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QCheckBox, QHBoxLayout, QPlainTextEdit

import ui_kit as ui
from ui_kit import ACCENT, C, Segmented, esc

from hub_pages import kit
from hub_pages.common import LOG_PATH, MONO_FONT, Page, fmt_ts


# ---------------------------------------------------------------------- Logs
class LogsPage(Page):
    title = "Logs"
    subtitle = "The assistant's live log, for when something doesn't behave."

    def __init__(self):
        super().__init__()
        self.actions.addWidget(ui.button("Open log file", "", lambda: subprocess.Popen(
            ["xdg-open", str(LOG_PATH)], start_new_session=True), ico="open"))
        self.t_lines = kit.StatTile("Lines", "logs", "accent")
        self.t_bad = kit.StatTile("Problems", "bell", "bad")
        self.t_last = kit.StatTile("Last line", "clock", "info")
        self.body.addWidget(kit.tile_row(self.t_lines, self.t_bad, self.t_last))

        self.level = Segmented([("all", "Everything"), ("errors", "Problems only")])
        self.level.changed.connect(lambda _: self.refresh(True))
        self.filter = ui.SearchField("Filter lines")
        self.filter.setMinimumWidth(180)
        self.filter.setMaximumWidth(260)
        self.filter.textChanged.connect(lambda _: self.refresh(True))
        box, v, self.note = kit.panel("Live log", self.level, self.filter, grow=True)
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setFont(QFont(MONO_FONT, 10))
        self.view.setMaximumBlockCount(5000)
        self.view.setMinimumHeight(520)
        self.view.setFrameShape(QPlainTextEdit.Shape.NoFrame)
        v.addWidget(self.view, 1)
        foot = QHBoxLayout()
        self.follow = QCheckBox("Follow new lines")
        self.follow.setChecked(True)
        foot.addWidget(self.follow)
        foot.addStretch()
        foot.addWidget(ui.button("Copy what's shown", "ghost", self._copy, ico="copy"))
        v.addLayout(foot)
        self.body.addWidget(box, 1)
        self._sig = None
        self._style()

    def _style(self):
        self.view.setStyleSheet(f"QPlainTextEdit {{ background: {C['field']}; border: 1px solid {C['line']}; "
                                f"border-radius: 14px; padding: 12px; }}")

    def _copy(self):
        from PyQt6.QtWidgets import QApplication
        QApplication.clipboard().setText(self.view.toPlainText())
        self.toast("Copied.")

    @staticmethod
    def _is_problem(ln: str) -> bool:
        return "[error]" in ln or "Traceback" in ln or "Error" in ln or "[watchdog]" in ln

    def refresh(self, force=False):
        if not LOG_PATH.exists():
            self.view.setPlainText("No log yet. Start Delilah with run.sh.")
            return
        st = LOG_PATH.stat()
        sig = (st.st_size, st.st_mtime)
        if sig == self._sig and not force:
            return
        if self._sig is None:
            self._style()               # first draw, or the theme changed
        self._sig = sig
        with open(LOG_PATH, "rb") as f:
            f.seek(max(0, st.st_size - 400_000))
            lines = f.read().decode("utf-8", "replace").splitlines()[-3000:]
        flt = self.filter.text().lower().strip()
        out, problems = [], 0
        for ln in lines:
            is_err = self._is_problem(ln)
            problems += is_err
            if flt and flt not in ln.lower():
                continue
            if self.level.current == "errors" and not is_err:
                continue
            color = C["bad"] if is_err else C["good"] if "[done]" in ln else ACCENT if "[thinking]" in ln else \
                C["alarm"] if "[alarm]" in ln else C["info"] if "[listening]" in ln else C["dim"]
            out.append(f"<span style='color:{color}'>{esc(ln)}</span>")
        self.t_lines.set(f"{len(lines):,}", f"latest {st.st_size / 1024:.0f} KB of the log" if st.st_size < 400_000
                         else "the most recent part of the log")
        self.t_bad.set(str(problems), "errors and warnings" if problems else "nothing has gone wrong",
                       "bad" if problems else "good")
        self.t_last.set(fmt_ts(st.st_mtime), "when Delilah last wrote to it")
        self.note.setText(f"{len(out):,} shown" if flt or self.level.current == "errors" else "")
        bar = self.view.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - 4
        self.view.clear()
        self.view.appendHtml("<br>".join(out) if out else f"<span style='color:{C['mute']}'>No matching lines.</span>")
        if self.follow.isChecked() and at_end or force:
            bar.setValue(bar.maximum())
