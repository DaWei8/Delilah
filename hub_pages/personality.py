"""Delilah Hub: PersonalityPage."""
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import QHBoxLayout, QPlainTextEdit

import ui_kit as ui
from ui_kit import C, Chip, text

from hub_pages import kit
from hub_pages.common import MONO_FONT, Page


class PersonalityPage(Page):
    title = "Personality"
    subtitle = "Who Delilah is: her backstory, her humour and how she talks to you."

    def __init__(self):
        super().__init__()
        import persona

        # presets: one click loads a ready-made character into the editor
        box, v, _n = kit.panel("Start from a preset")
        v.addWidget(text("Loads a ready-made character into the editor below. Nothing changes until you save.",
                         "small", wrap=True))
        row = QHBoxLayout()
        row.setSpacing(8)
        for pname in persona.PERSONALITY_PRESETS:
            b = ui.button(pname.replace("&", "&&"), "", lambda _=False, k=pname: self._apply_preset(k))
            row.addWidget(b)
        row.addStretch()
        v.addLayout(row)
        self.body.addWidget(box)

        self.state = Chip("Saved", C["good"])
        self.save_btn = ui.button("Save", "primary", self._save, ico="check")
        box, v, self.note = kit.panel("Who Delilah is", self.state,
                                      ui.button("Undo changes", "ghost", lambda: self.refresh(force=True)),
                                      self.save_btn, grow=True)
        self.editor = QPlainTextEdit()
        self.editor.setMinimumHeight(420)
        self.editor.setFrameShape(QPlainTextEdit.Shape.NoFrame)
        self._dirty = False
        self._last_mtime = 0.0
        self.editor.textChanged.connect(self._on_text_changed)
        v.addWidget(self.editor, 1)
        self.status_lbl = text("Her name, backstory, traits and how she speaks. Plain text; headings start with ##.",
                               "faint", wrap=True)
        v.addWidget(self.status_lbl)
        self.body.addWidget(box, 1)
        save = QShortcut(QKeySequence(QKeySequence.StandardKey.Save), self)
        save.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        save.activated.connect(self._save)
        self.save_btn.setToolTip("Ctrl+S")
        self._sig = None
        self._style()
        self._mark(False)

    def _style(self):
        self.editor.setStyleSheet(
            f"QPlainTextEdit {{ background: {C['field']}; color: {C['text']}; border: 1px solid {C['line']}; "
            f"border-radius: 14px; padding: 14px; font-family: '{MONO_FONT}', monospace; font-size: 13px; }}")

    def _mark(self, dirty: bool, msg: str = ""):
        """Saved (green) or unsaved changes (yellow), and the word count beside the heading."""
        self._dirty = dirty
        self.state.set("Unsaved changes" if dirty else "Saved", C["warn"] if dirty else C["good"])
        self.save_btn.setEnabled(dirty)
        self.note.setText(f"{len(self.editor.toPlainText().split()):,} words")
        if msg:
            self.status_lbl.setText(msg)

    def _on_text_changed(self):
        self._mark(True)

    def _apply_preset(self, name: str):
        import persona
        txt = persona.PERSONALITY_PRESETS.get(name, "")
        if txt:
            self.editor.setPlainText(txt)
            self._mark(True, f"Loaded the “{name}” preset. Save to make it Delilah's personality.")

    def _save(self):
        import persona
        p = persona.save_personality_text(self.editor.toPlainText())
        try:
            self._last_mtime = p.stat().st_mtime
        except Exception:
            pass
        self._mark(False, "Saved. Delilah uses it from her next reply.")
        self.toast("Delilah's personality updated.")

    def refresh(self, force=False):
        import persona
        p = persona.ensure_personality()
        try:
            mt = p.stat().st_mtime
        except Exception:
            mt = 0.0
        if self._sig is None:           # first draw, or the theme changed
            self._sig = True
            self._style()
        if not force and (self._dirty or mt == self._last_mtime):
            return
        self._last_mtime = mt
        self.editor.blockSignals(True)
        self.editor.setPlainText(p.read_text(encoding="utf-8", errors="replace"))
        self.editor.blockSignals(False)
        self._mark(False)
