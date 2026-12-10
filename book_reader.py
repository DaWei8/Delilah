"""Book & Full Document Reader backend for Delilah.

Supports .pdf (pdftotext), .epub (zip + OPF + BeautifulSoup), .docx (zip + XML),
.html, .md, .txt, and .rst. Paginates text cleanly on sentence/paragraph
boundaries, tracks exact character spans per sentence for real-time word-by-word
highlighting during TTS playback, and persists reading history in delilah.db.
"""
from __future__ import annotations

import os
import posixpath
import re
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path

import store

SUPPORTED_EXTS = {".pdf", ".epub", ".docx", ".txt", ".md", ".rst", ".html", ".htm"}


@dataclass
class SentenceSpan:
    start: int
    end: int
    text: str


@dataclass
class BookDoc:
    path: str
    title: str
    fmt: str
    pages: list[str]
    page_sentences: list[list[SentenceSpan]]


def _extract_pdf(path: Path) -> str:
    try:
        out = subprocess.check_output(
            ["pdftotext", "-enc", "UTF-8", str(path), "-"],
            stderr=subprocess.DEVNULL, timeout=25,
        ).decode("utf-8", errors="ignore")
        return out
    except Exception:
        return ""


def _extract_docx(path: Path) -> str:
    try:
        with zipfile.ZipFile(path, "r") as z:
            xml_bytes = z.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        paras: list[str] = []
        for p in root.iter():
            if p.tag.endswith("}p"):
                runs = [t.text for t in p.iter() if t.tag.endswith("}t") and t.text]
                line = "".join(runs).strip()
                if line:
                    paras.append(line)
        return "\n\n".join(paras)
    except Exception:
        return ""


def _extract_epub(path: Path) -> str:
    from bs4 import BeautifulSoup
    try:
        with zipfile.ZipFile(path, "r") as z:
            container = ET.fromstring(z.read("META-INF/container.xml"))
            rootfile = ""
            for el in container.iter():
                if el.tag.endswith("}rootfile"):
                    rootfile = el.attrib.get("full-path", "")
                    break
            if not rootfile:
                return ""
            opf_dir = posixpath.dirname(rootfile)
            opf = ET.fromstring(z.read(rootfile))
            manifest: dict[str, str] = {}
            spine_ids: list[str] = []
            for el in opf.iter():
                if el.tag.endswith("}item"):
                    iid = el.attrib.get("id", "")
                    href = el.attrib.get("href", "")
                    if iid and href:
                        manifest[iid] = href
                elif el.tag.endswith("}itemref"):
                    idref = el.attrib.get("idref", "")
                    if idref:
                        spine_ids.append(idref)

            chapters: list[str] = []
            for sid in spine_ids:
                href = manifest.get(sid)
                if not href:
                    continue
                full_href = posixpath.normpath(posixpath.join(opf_dir, href)) if opf_dir else href
                try:
                    raw = z.read(full_href).decode("utf-8", errors="ignore")
                except Exception:
                    continue
                soup = BeautifulSoup(raw, "html.parser")
                for bad in soup(["script", "style"]):
                    bad.decompose()
                txt = "\n".join(ln.strip() for ln in soup.get_text("\n").splitlines() if ln.strip())
                if txt:
                    chapters.append(txt)
            return "\n\n".join(chapters)
    except Exception:
        return ""


def _extract_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".pdf":
        return _extract_pdf(path)
    if ext == ".epub":
        return _extract_epub(path)
    if ext == ".docx":
        return _extract_docx(path)
    raw = path.read_text(encoding="utf-8", errors="ignore")
    if ext in (".html", ".htm"):
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(raw, "html.parser")
        for bad in soup(["script", "style"]):
            bad.decompose()
        return "\n".join(ln.strip() for ln in soup.get_text("\n").splitlines() if ln.strip())
    return raw


def _normalize_book_text(raw: str) -> str:
    s = (raw or "").replace("\r\n", "\n").replace("\r", "\n").replace("\x0c", "\n\n")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _paginate(text: str, target_chars: int = 1050) -> list[str]:
    if not text:
        return ["(Empty document)"]
    paras = [p.strip() for p in text.split("\n\n") if p.strip()]
    pages: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for p in paras:
        if len(p) > target_chars * 1.4:
            # Split oversized paragraph on sentences
            sents = re.split(r"(?<=[.!?])\s+", p)
            for s in sents:
                if cur_len + len(s) + 2 > target_chars and cur:
                    pages.append("\n\n".join(cur))
                    cur, cur_len = [s], len(s)
                else:
                    cur.append(s)
                    cur_len += len(s) + 1
            continue
        if cur_len + len(p) + 2 > target_chars and cur:
            pages.append("\n\n".join(cur))
            cur, cur_len = [p], len(p)
        else:
            cur.append(p)
            cur_len += len(p) + 2
    if cur:
        pages.append("\n\n".join(cur))
    return pages or ["(Empty document)"]


def _split_page_sentences(page_text: str) -> list[SentenceSpan]:
    spans: list[SentenceSpan] = []
    # Split by sentence end or paragraph break while preserving exact character offsets
    for m in re.finditer(r"[^\n]+(?:\n|$)", page_text):
        line = m.group(0)
        line_start = m.start()
        if not line.strip():
            continue
        pos = 0
        for sm in re.finditer(r"(?<=[.!?])\s+", line):
            seg = line[pos:sm.start()].strip()
            if seg:
                s_idx = line_start + line.find(seg, pos)
                spans.append(SentenceSpan(s_idx, s_idx + len(seg), seg))
            pos = sm.end()
        tail = line[pos:].strip()
        if tail:
            s_idx = line_start + line.find(tail, pos)
            spans.append(SentenceSpan(s_idx, s_idx + len(tail), tail))
    return spans


def load_book(path_str: str) -> BookDoc:
    p = Path(path_str).expanduser().resolve()
    raw = _normalize_book_text(_extract_text(p))
    pages = _paginate(raw)
    page_sents = [_split_page_sentences(pg) for pg in pages]
    title = p.stem.replace("_", " ").replace("-", " ").strip() or p.name
    fmt = p.suffix.lstrip(".").upper() or "TXT"
    return BookDoc(path=str(p), title=title, fmt=fmt, pages=pages, page_sentences=page_sents)


class BookPlaybackController:
    """Streams a BookDoc sentence-by-sentence via voice.speak_sync with highlight & page-turn callbacks."""

    def __init__(self, on_sentence=None, on_page_turn=None, on_state=None):
        self.on_sentence = on_sentence
        self.on_page_turn = on_page_turn
        self.on_state = on_state
        self.book: BookDoc | None = None
        self.page_idx = 0
        self.sent_idx = 0
        self.playing = False
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def load(self, book: BookDoc, start_page: int = 0, start_sent: int = 0):
        self.stop()
        self.book = book
        self.page_idx = max(0, min(len(book.pages) - 1, int(start_page)))
        sents = book.page_sentences[self.page_idx]
        self.sent_idx = max(0, min(max(0, len(sents) - 1), int(start_sent)))
        store.save_reading_progress(book.path, book.title, book.fmt, self.page_idx, len(book.pages), self.sent_idx)

    def play(self, page_idx: int | None = None, sent_idx: int | None = None):
        if not self.book:
            return
        self.stop()
        if page_idx is not None:
            self.page_idx = max(0, min(len(self.book.pages) - 1, int(page_idx)))
        if sent_idx is not None:
            sents = self.book.page_sentences[self.page_idx]
            self.sent_idx = max(0, min(max(0, len(sents) - 1), int(sent_idx)))
        self._stop_ev.clear()
        self.playing = True
        if self.on_state:
            self.on_state("playing")
        t = threading.Thread(target=self._loop, daemon=True)
        self._thread = t
        t.start()

    def pause(self):
        self.playing = False
        self._stop_ev.set()
        try:
            import voice
            voice.stop_speaking(clear_queue=True)
        except Exception:
            pass
        if self.book:
            store.save_reading_progress(self.book.path, self.book.title, self.book.fmt,
                                        self.page_idx, len(self.book.pages), self.sent_idx)
        if self.on_state:
            self.on_state("paused")

    def stop(self):
        self.pause()
        if self._thread and self._thread.is_alive() and threading.current_thread() != self._thread:
            self._thread.join(timeout=1.5)
        self._thread = None

    def _loop(self):
        import voice
        book = self.book
        if not book:
            return
        while not self._stop_ev.is_set() and self.page_idx < len(book.pages):
            sents = book.page_sentences[self.page_idx]
            if self.sent_idx >= len(sents):
                if self.page_idx + 1 >= len(book.pages):
                    break
                self.page_idx += 1
                self.sent_idx = 0
                if self.on_page_turn:
                    self.on_page_turn(self.page_idx)
                store.save_reading_progress(book.path, book.title, book.fmt,
                                            self.page_idx, len(book.pages), 0)
                time.sleep(0.35)
                continue

            sp = sents[self.sent_idx]
            words = max(1, len(sp.text.split()))
            est_sec = max(0.8, words / 2.65)
            store.save_reading_progress(book.path, book.title, book.fmt,
                                        self.page_idx, len(book.pages), self.sent_idx)
            done_ev = threading.Event()

            def _on_start(p=self.page_idx, s=sp.start, e=sp.end, d=est_sec):
                if self.on_sentence and not self._stop_ev.is_set():
                    self.on_sentence(p, s, e, d)

            try:
                voice.queue_speak(sp.text, on_start=_on_start, on_done=done_ev.set, priority=4)
                while not done_ev.wait(timeout=0.1):
                    if self._stop_ev.is_set():
                        break
            except Exception:
                _on_start()
                time.sleep(min(2.0, est_sec))
            if self._stop_ev.is_set():
                break
            self.sent_idx += 1

        if not self._stop_ev.is_set():
            self.playing = False
            if self.on_state:
                self.on_state("stopped")
