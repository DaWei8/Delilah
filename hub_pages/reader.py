"""Delilah Hub: ReaderPage."""
import datetime as dt
from pathlib import Path

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import QFileDialog

import store
import ui_kit as ui
from ui_kit import C, IconButton

from hub_pages import kit
from hub_pages.common import Page, day_name, run_bg


class ReaderPage(Page):
    title = "Books & Reader"
    subtitle = "Delilah reads PDFs, EPUBs, Word files and other documents aloud, and remembers where you stopped."

    _sig_sent = pyqtSignal(int, int, int, float)
    _sig_turn = pyqtSignal(int)
    _sig_state = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        import book_reader

        self.actions.addWidget(ui.button("Open a book", "ghost", self._open_file, ico="folder"))
        self.play_btn = ui.button("Play", "primary", self._toggle_play, ico="play")
        self.actions.addWidget(self.play_btn)
        self.actions.addWidget(IconButton("back", "Previous page", self._prev_page, size=32))
        self.actions.addWidget(IconButton("forward", "Next page", self._next_page, size=32))

        self.k_books = kit.StatTile("In your history", "kb", "accent")
        self.k_prog = kit.StatTile("Progress", "spark", "info")
        self.k_page = kit.StatTile("Current page", "note", "good")
        self.body.addWidget(kit.tile_row(self.k_books, self.k_prog, self.k_page))

        self.book_view = ui.FlipBookWidget()
        self.body.addWidget(self.book_view)

        self.hist_panel, hv, self.hist_note = kit.panel("Reading history")
        self.hist = kit.ItemList(col_w=96)
        self.hist.clicked.connect(self._resume)
        self.hist.action.connect(lambda _key, r: self._resume(r))
        hv.addWidget(self.hist)
        self.body.addWidget(self.hist_panel)
        self.body.addStretch()

        self._book = None
        self._ctrl = book_reader.BookPlaybackController(
            on_sentence=lambda p, s, e, d: self._sig_sent.emit(p, s, e, d),
            on_page_turn=lambda p: self._sig_turn.emit(p),
            on_state=lambda st: self._sig_state.emit(st),
        )
        self._sig_sent.connect(self._on_sentence)
        self._sig_turn.connect(self._on_page_turn)
        self._sig_state.connect(self._on_state)

    def _open_file(self):
        fp, _ = QFileDialog.getOpenFileName(
            self,
            "Open Book or Document",
            str(Path.home()),
            "Books & Docs (*.pdf *.epub *.docx *.txt *.md *.rst *.html *.htm);;All files (*)",
        )
        if fp:
            self.load_path(fp)

    def load_path(self, path_str: str, page_idx: int | None = None, sent_idx: int | None = None, autoplay: bool = False):
        import book_reader
        self.toast("Loading book…")

        def _load():
            bk = book_reader.load_book(path_str)
            prev = store.get_reading_progress(bk.path)
            p_i = page_idx if page_idx is not None else (prev["page_idx"] if prev else 0)
            s_i = sent_idx if sent_idx is not None else (prev["sent_idx"] if prev else 0)
            return bk, p_i, s_i

        def _done(res):
            if isinstance(res, Exception):
                self.toast(f"Couldn't load book: {res}")
                return
            bk, p_i, s_i = res
            self._book = bk
            self.book_view.set_book(bk.title, bk.pages)
            self._ctrl.load(bk, p_i, s_i)
            self._show_page_idx(self._ctrl.page_idx, flip_dir=0)
            self.refresh()
            if autoplay:
                self._ctrl.play(self._ctrl.page_idx, self._ctrl.sent_idx)

        run_bg(_load, _done)

    def _show_page_idx(self, idx: int, flip_dir: int = 0):
        if not self._book:
            return
        n = len(self._book.pages)
        idx = max(0, min(n - 1, idx))
        self.book_view.show_index(idx, flip_dir=flip_dir)
        vis = self.book_view.visible_pages() or [idx]
        last = vis[-1] + 1
        pct = int(round(100.0 * last / max(1, n)))
        self.k_prog.set(f"{pct}%", self._book.title, tip=self._book.title)
        shown = f"{vis[0] + 1}–{last}" if len(vis) > 1 else f"{idx + 1}"
        self.k_page.set(f"{shown} of {n}", self._book.fmt)

    def _toggle_play(self):
        if not self._book:
            hist = store.list_reading_history(1)
            if hist and Path(hist[0]["path"]).exists():
                self.load_path(hist[0]["path"], hist[0]["page_idx"], hist[0]["sent_idx"], autoplay=True)
            else:
                self._open_file()
            return
        if self._ctrl.playing:
            self._ctrl.pause()
        else:
            self._ctrl.play(self._ctrl.page_idx, self._ctrl.sent_idx)

    def _prev_page(self):
        # step a whole spread (two pages when the book is open wide)
        start = self.book_view.spread_start(self._ctrl.page_idx) if self._book else 0
        if not self._book or start <= 0:
            return
        was_playing = self._ctrl.playing
        new_idx = max(0, start - self.book_view.pages_per_view())
        self._ctrl.load(self._book, new_idx, 0)
        self._show_page_idx(new_idx, flip_dir=-1)
        self.refresh()
        if was_playing:
            self._ctrl.play(new_idx, 0)

    def _next_page(self):
        start = self.book_view.spread_start(self._ctrl.page_idx) if self._book else 0
        new_idx = start + self.book_view.pages_per_view()
        if not self._book or new_idx >= len(self._book.pages):
            return
        was_playing = self._ctrl.playing
        self._ctrl.load(self._book, new_idx, 0)
        self._show_page_idx(new_idx, flip_dir=1)
        self.refresh()
        if was_playing:
            self._ctrl.play(new_idx, 0)

    def _on_sentence(self, page_idx: int, start: int, end: int, est_sec: float):
        if self._book and page_idx != self.book_view.current_index():
            self._show_page_idx(page_idx, flip_dir=1)
        self.book_view.highlight_sentence(start, end, est_sec)

    def _on_page_turn(self, new_page: int):
        self._show_page_idx(new_page, flip_dir=1)
        self.refresh()

    def _on_state(self, st: str):
        if st == "playing":
            self.play_btn.setText("Pause")
            self.play_btn.setIcon(ui.icon("pause", C["accent_ink"], 15))
        else:
            self.play_btn.setText("Play")
            self.play_btn.setIcon(ui.icon("play", C["accent_ink"], 15))
            if st == "stopped":
                self.book_view.clear_highlight()

    def _resume(self, r: dict):
        if not Path(r["path"]).exists():
            self.toast("That file has moved or been deleted.")
            return
        self.load_path(r["path"], r["page_idx"], r["sent_idx"], autoplay=True)

    def refresh(self, force=False):
        hist = store.list_reading_history(20)
        done = sum(1 for r in hist if int(r.get("page_idx") or 0) + 1 >= int(r.get("total_pages") or 1))
        self.k_books.set(f"{len(hist)} book{'s' if len(hist) != 1 else ''}",
                         f"{done} finished" if done else "Open one to start" if not hist else "None finished yet")
        if not self._book:
            if hist and Path(hist[0]["path"]).exists():   # before anything is open: where you left the last one
                top = hist[0]
                tot = max(1, int(top["total_pages"] or 1))
                self.k_prog.set(f"{int(round(100.0 * (top['page_idx'] + 1) / tot))}%", top["title"], tip=top["title"])
                self.k_page.set(f"{top['page_idx'] + 1} of {tot}", "Press Play to carry on")
            else:
                self.k_prog.set("—", "No book open")
                self.k_page.set("—", "Open a book to start")
        self.hist_panel.setVisible(bool(hist))
        self.hist_note.setText("Click one to carry on reading")
        rows = []
        for r in hist:
            tot = max(1, int(r.get("total_pages") or 1))
            pg = int(r.get("page_idx") or 0) + 1
            pct = int(round(100.0 * pg / tot))
            rows.append({
                "title": r["title"], "icon": "note", "color": "good" if pct >= 100 else "accent", "data": r,
                "sub": f"{r.get('fmt') or 'DOC'} · Page {pg} of {tot}",
                "pill": ("Finished", "good") if pct >= 100 else (f"{pct}%", "accent"),
                "right": day_name(dt.datetime.fromtimestamp(r["last_read_at"]).date()),
                "actions": [("play", "Carry on reading aloud", "resume")], "tip": r["path"]})
        self.hist.set_rows(rows)
