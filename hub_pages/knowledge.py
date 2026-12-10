"""Delilah Hub: KnowledgePage."""
import subprocess
from pathlib import Path

from PyQt6.QtWidgets import QFileDialog, QMenu

import store
import ui_kit as ui
from ui_kit import C, EmptyState, text

from hub_pages import kit
from hub_pages.common import Page, run_bg


# ---------------------------------------------------------------------- Knowledge Base
class KnowledgePage(Page):
    title = "Knowledge Base"
    subtitle = "Folders, documents and notes Delilah can search and answer from. Indexed on this computer."

    def __init__(self):
        super().__init__()
        add = ui.button("Add source", "primary", ico="plus")
        m = QMenu(add)
        m.addAction(ui.icon("folder", C["text"], 16), "Folder…", self._add_folder)
        m.addAction(ui.icon("file", C["text"], 16), "File…", self._add_file)
        m.addAction(ui.icon("note", C["text"], 16), "Note…", self._add_note)
        m.addAction(ui.icon("copy", C["text"], 16), "From clipboard", self._add_clipboard)
        add.setMenu(m)
        self.actions.addWidget(add)
        self.actions.addWidget(ui.overflow_menu(self, [("Re-index everything", self._reindex)]))
        self.t_src = kit.StatTile("Sources", "folder", "accent")
        self.t_docs = kit.StatTile("Documents", "file", "info")
        self.t_chunks = kit.StatTile("Passages", "kb", "good")
        self.body.addWidget(kit.tile_row(self.t_src, self.t_docs, self.t_chunks))

        box, v, self.ask_note = kit.panel("Ask your documents")
        self.q_in = ui.SearchField("e.g. “notice period” or “how do I deploy”, then press Enter")
        self.q_in.setMinimumHeight(44)
        self.q_in.returnPressed.connect(self._search)
        self.q_in.textChanged.connect(lambda t: None if t.strip() else self._clear_hits())
        v.addWidget(self.q_in)
        self.hits = kit.ItemList(col_w=60)
        self.hits.clicked.connect(self._open_hit)
        v.addWidget(self.hits)
        self.hits.set_rows([])
        self.hit_msg = text("", "small", wrap=True)
        self.hit_msg.hide()
        v.addWidget(self.hit_msg)
        self.body.addWidget(box)

        box, v, self.src_note = kit.panel("Sources")
        self.src = kit.ItemList(col_w=120)
        self.src.clicked.connect(self._open_source)
        self.src.action.connect(lambda _k, r: self._remove(r))
        v.addWidget(self.src)
        self.no_src = EmptyState("kb", "No sources yet",
                                 "Add a folder of documents or a note. Delilah can then answer questions from them.",
                                 ui.button("Add folder", "primary", self._add_folder, ico="folder"))
        v.addWidget(self.no_src)
        self.body.addWidget(box)
        self.body.addStretch()
        self._sig = None

    def _clear_hits(self):
        self.hits.set_rows([])
        self.hit_msg.hide()
        self.ask_note.setText("")

    def _open_hit(self, h):
        if not str(h["path"]).startswith("note://"):
            subprocess.Popen(["xdg-open", h["path"]], start_new_session=True)

    def _open_source(self, r):
        if r["kind"] != "note":
            subprocess.Popen(["xdg-open", str(r["path"])], start_new_session=True)

    def _search(self):
        q = self.q_in.text().strip()
        self._clear_hits()
        if not q:
            return
        self.ask_note.setText("searching…")
        import kb
        run_bg(lambda: kb.search(q, limit=6), self._show_hits)

    def _show_hits(self, hits):
        self.ask_note.setText("")
        if isinstance(hits, Exception) or not hits:
            self.hit_msg.setText(f"The search failed: {hits}" if isinstance(hits, Exception) else
                                 "Nothing matched. Try different words, or add the folder that has the answer.")
            self.hit_msg.show()
            return
        self.ask_note.setText(f"{len(hits)} best match{'' if len(hits) == 1 else 'es'}")
        self.hits.set_rows([{
            "title": h["title"], "sub": h["snippet"].replace("\n", " "),
            "icon": "note" if str(h["path"]).startswith("note://") else "file", "color": "accent",
            "right": f"{int(h['score'] * 100)}%",
            "tip": h["snippet"] + ("" if str(h["path"]).startswith("note://") else "\nClick to open the document."),
            "data": h} for h in hits])

    def _add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder to index", str(Path.home()))
        if folder:
            self.toast(f"Indexing {Path(folder).name}…")
            import kb
            run_bg(lambda: kb.add_source(folder), self._indexed)

    def _add_file(self):
        fp, _ = QFileDialog.getOpenFileName(self, "Choose a file to index", str(Path.home()),
                                            "Documents (*.md *.txt *.pdf *.html *.py *.json *.yaml *.yml *.csv);;All files (*)")
        if fp:
            self.toast(f"Indexing {Path(fp).name}…")
            import kb
            run_bg(lambda: kb.add_source(fp), self._indexed)

    def _add_note(self):
        vals = ui.FormDialog.ask(self, "New note", [
            ("title", "Title", "e.g. Server SSH cheatsheet", False, ""),
            ("body", "Note", "What should Delilah know?", True, "")], "Save note")
        if vals and vals["body"].strip():
            import kb
            kb.add_note(vals["title"].strip() or "Note", vals["body"])
            self.toast("Note saved.")
            self.refresh(True)

    def _add_clipboard(self):
        import clipboard
        import kb
        clip = clipboard.read_clipboard(max_chars=6000)
        if not clip:
            self.toast("Clipboard is empty.")
            return
        first = next((ln.strip() for ln in clip.splitlines() if ln.strip()), "")
        title = (first[:48] or "Clipboard Note").rstrip(".,?!")
        kb.add_note(title, clip)
        store.log_event("kb_note_added", f"clipboard: {title}")
        self.toast(f"Saved clipboard note “{title}”.")
        self.refresh(True)

    def _reindex(self):
        self.toast("Re-indexing all sources…")
        import kb
        run_bg(kb.reindex_all, self._indexed)

    def _indexed(self, res):
        if isinstance(res, Exception):
            self.toast(f"Indexing failed: {res}")
            return
        self.toast(f"Indexed {res.get('files', 0)} changed file(s).")
        self.refresh(True)

    def _remove(self, r):
        name = r["label"] if r["kind"] == "note" else Path(str(r["path"])).name
        if ui.Confirm.ask(self, "Remove source?", f"“{name}” will be removed from Delilah's index. "
                                                  "Your files are not touched.", "Remove"):
            import kb
            kb.remove_source(r["id"])
            self.toast(f"Removed “{name}”.")
            self.refresh(True)

    def refresh(self, force=False):
        import kb
        st = kb.stats()
        rows = kb.list_sources()
        sig = (st["sources"], st["docs"], st["chunks"], len(rows))
        if sig == self._sig and not force:
            return
        self._sig = sig
        self.t_src.set(str(st["sources"]), "folders, files and notes")
        self.t_docs.set(f"{st['docs']:,}", "indexed on this computer")
        self.t_chunks.set(f"{st['chunks']:,}", "pieces Delilah can quote")
        self.src_note.setText(str(len(rows)) if rows else "")
        self.no_src.setVisible(not rows)
        self.src.set_rows([{
            "title": r["label"] if r["kind"] == "note" else Path(str(r["path"])).name,
            "sub": "Note" if r["kind"] == "note" else str(r["path"]).replace(str(Path.home()), "~"),
            "icon": {"folder": "folder", "file": "file", "note": "note"}.get(r["kind"], "file"),
            "color": {"folder": "accent", "note": "warn"}.get(r["kind"], "info"),
            "right": [f"{r['docs']} doc{'s' if r['docs'] != 1 else ''}",
                      f"{r['chunks']} passage{'s' if r['chunks'] != 1 else ''}"],
            "tip": "" if r["kind"] == "note" else f"{r['path']}\nClick to open it.",
            "actions": [("trash", "Remove from the index (your files aren't touched)", "remove")], "data": r}
            for r in rows])
