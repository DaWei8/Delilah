"""Local Hybrid Knowledge Base (SQLite FTS5 + all-MiniLM-L6-v2 ONNX embeddings).

Supports:
  - Watching/indexing local folders (Obsidian vaults, ~/Documents, project docs)
  - Individual files (.md, .txt, .pdf via pdftotext, .html, .py, .json, .yaml, .csv)
  - Direct quick notes added via voice or Delilah Hub
  - Hybrid semantic + keyword (BM25) search in ~15-30 ms, 100% offline.
"""
from __future__ import annotations

import paths
import os
import re
import sqlite3
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np

import config

KB_PATH = paths.data("kb.db")
SCHEMA_STAMP = paths.data(".kb_schema_v2")
_lock = threading.Lock()
_tl = threading.local()
_init_done = False
_embedder = None
_emb_lock = threading.Lock()
_vec_cache_lock = threading.Lock()
_vec_cache = {"stamp": None, "ids": None, "mat": None}

SUPPORTED_EXTS = {
    ".md", ".txt", ".pdf", ".rst", ".org", ".csv", ".tsv",
    ".json", ".yaml", ".yml", ".toml", ".html", ".htm",
    ".py", ".js", ".ts", ".rs", ".go", ".sh", ".sql",
}

SKIP_DIRS = {
    ".git", ".obsidian", ".venv", "venv", "node_modules", "__pycache__",
    ".cache", "build", "dist", "target", ".next",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS kb_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,          -- folder | file | note
    path TEXT UNIQUE NOT NULL,
    label TEXT NOT NULL,
    added_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS kb_docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL,
    path TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL,
    mtime REAL DEFAULT 0,
    indexed_at REAL NOT NULL,
    FOREIGN KEY(source_id) REFERENCES kb_sources(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS kb_chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL,
    idx INTEGER NOT NULL,
    text TEXT NOT NULL,
    embedding BLOB,
    FOREIGN KEY(doc_id) REFERENCES kb_docs(id) ON DELETE CASCADE
);
CREATE VIRTUAL TABLE IF NOT EXISTS kb_fts USING fts5(
    text, title, tokenize='porter unicode61'
);
"""


@contextmanager
def db():
    con = getattr(_tl, "con", None)
    if con is None:
        con = sqlite3.connect(KB_PATH, timeout=10, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode = WAL")
        con.execute("PRAGMA synchronous = NORMAL")
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("PRAGMA temp_store = MEMORY")
        con.execute("PRAGMA cache_size = -4000")
        con.execute("PRAGMA mmap_size = 67108864")
        _tl.con = con
    try:
        yield con
        if con.in_transaction:
            con.commit()
    except Exception:
        if con.in_transaction:
            try:
                con.rollback()
            except Exception:
                pass
        raise


def init(force: bool = False):
    global _init_done
    if _init_done and not force:
        return
    if not force and SCHEMA_STAMP.exists() and KB_PATH.exists():
        _init_done = True
        return
    with _lock, db() as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)
    try:
        SCHEMA_STAMP.write_text("v2\n", encoding="utf-8")
    except OSError:
        pass
    _init_done = True


def _get_embedder():
    global _embedder
    if _embedder is None:
        with _emb_lock:
            if _embedder is None:
                from router import get_shared_router
                r = get_shared_router()
                if r.ready:
                    _embedder = r
    return _embedder


def _embed_texts(texts: list[str]) -> list[bytes | None]:
    emb = _get_embedder()
    if not emb or not texts:
        return [None] * len(texts)
    out: list[bytes | None] = []
    batch = 16
    for i in range(0, len(texts), batch):
        vecs = emb._embed_batch(texts[i:i + batch])
        for v in vecs:
            out.append(np.asarray(v, dtype=np.float32).tobytes())
    return out


def _extract_text(path: Path) -> str:
    ext = path.suffix.lower()
    try:
        if ext == ".pdf":
            r = subprocess.run(["pdftotext", "-q", str(path), "-"],
                               capture_output=True, text=True, timeout=15)
            return r.stdout if r.returncode == 0 else ""
        if ext in (".html", ".htm"):
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(path.read_text(encoding="utf-8", errors="ignore"), "html.parser")
            for tag in soup(["script", "style", "noscript"]):
                tag.decompose()
            return soup.get_text("\n", strip=True)
        if path.stat().st_size > 2_000_000:  # skip >2 MB raw text blobs
            return ""
        return path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return ""


def _chunk_text(text: str, size: int = 620, overlap: int = 100) -> list[str]:
    clean = re.sub(r"\r\n?", "\n", text).strip()
    if not clean:
        return []
    paras = [p.strip() for p in re.split(r"\n{2,}", clean) if p.strip()]
    chunks: list[str] = []
    buf = ""
    for p in paras:
        if len(buf) + len(p) + 2 <= size:
            buf = f"{buf}\n\n{p}".strip()
        else:
            if buf:
                chunks.append(buf)
            if len(p) <= size:
                buf = p
            else:
                step = max(200, size - overlap)
                for i in range(0, len(p), step):
                    part = p[i:i + size].strip()
                    if part:
                        chunks.append(part)
                buf = ""
    if buf:
        chunks.append(buf)
    return chunks[:80]  # cap huge docs cleanly


def _rebuild_fts(con: sqlite3.Connection):
    con.execute("DELETE FROM kb_fts")
    con.execute(
        "INSERT INTO kb_fts(rowid, text, title) "
        "SELECT c.id, c.text, d.title FROM kb_chunks c JOIN kb_docs d ON d.id = c.doc_id"
    )


def _index_doc(con: sqlite3.Connection, source_id: int, doc_path: str, title: str,
               text: str, mtime: float) -> int:
    existing = con.execute("SELECT id, mtime FROM kb_docs WHERE path = ?", (doc_path,)).fetchone()
    if existing and abs(existing["mtime"] - mtime) < 1e-3 and mtime > 0:
        return 0
    chunks = _chunk_text(text)
    if not chunks:
        return 0
    vecs = _embed_texts(chunks)
    if existing:
        doc_id = existing["id"]
        con.execute("DELETE FROM kb_chunks WHERE doc_id = ?", (doc_id,))
        con.execute("UPDATE kb_docs SET title=?, mtime=?, indexed_at=? WHERE id=?",
                    (title, mtime, time.time(), doc_id))
    else:
        cur = con.execute(
            "INSERT INTO kb_docs (source_id, path, title, mtime, indexed_at) VALUES (?,?,?,?,?)",
            (source_id, doc_path, title, mtime, time.time()),
        )
        doc_id = cur.lastrowid
    con.executemany(
        "INSERT INTO kb_chunks (doc_id, idx, text, embedding) VALUES (?,?,?,?)",
        [(doc_id, i, ch, vecs[i]) for i, ch in enumerate(chunks)],
    )
    return len(chunks)


def add_source(path_str: str) -> dict:
    """Register a folder or file and index its contents immediately."""
    p = Path(path_str).expanduser().resolve()
    if not p.exists():
        return {"ok": False, "error": f"Path not found: {p}"}
    kind = "folder" if p.is_dir() else "file"
    with _lock, db() as con:
        row = con.execute("SELECT id FROM kb_sources WHERE path = ?", (str(p),)).fetchone()
        if row:
            sid = row["id"]
        else:
            cur = con.execute(
                "INSERT INTO kb_sources (kind, path, label, added_at) VALUES (?,?,?,?)",
                (kind, str(p), p.name, time.time()),
            )
            sid = cur.lastrowid
    res = reindex_source(sid)
    return {"ok": True, "source_id": sid, **res}


def add_note(title: str, text: str) -> dict:
    """Store a direct text note in the knowledge base."""
    title = title.strip() or "Quick Note"
    text = text.strip()
    if not text:
        return {"ok": False, "error": "Note text is empty."}
    note_key = f"note://{re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')}-{int(time.time())}"
    with _lock, db() as con:
        cur = con.execute(
            "INSERT INTO kb_sources (kind, path, label, added_at) VALUES ('note', ?, ?, ?)",
            (note_key, title, time.time()),
        )
        sid = cur.lastrowid
        n = _index_doc(con, sid, note_key, title, text, 0.0)
        _rebuild_fts(con)
    return {"ok": True, "source_id": sid, "chunks": n}


def remove_source(source_id: int) -> bool:
    with _lock, db() as con:
        ok = con.execute("DELETE FROM kb_sources WHERE id = ?", (int(source_id),)).rowcount > 0
        if ok:
            _rebuild_fts(con)
        return ok


def reindex_source(source_id: int) -> dict:
    files_done, chunks_added = 0, 0
    with _lock, db() as con:
        src = con.execute("SELECT * FROM kb_sources WHERE id = ?", (int(source_id),)).fetchone()
        if not src or src["kind"] == "note":
            return {"files": 0, "chunks": 0}
        root = Path(src["path"])
        targets: list[Path] = []
        if root.is_file():
            targets = [root]
        elif root.is_dir():
            for cur, dirs, files in os.walk(root):
                dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]
                for fn in files:
                    fp = Path(cur) / fn
                    if not fn.startswith(".") and fp.suffix.lower() in SUPPORTED_EXTS:
                        targets.append(fp)
                        if len(targets) >= 400:
                            break
                if len(targets) >= 400:
                    break
        for fp in targets:
            txt = _extract_text(fp)
            if not txt.strip():
                continue
            added = _index_doc(con, src["id"], str(fp), fp.name, txt, fp.stat().st_mtime)
            if added:
                files_done += 1
                chunks_added += added
        _rebuild_fts(con)
    return {"files": files_done, "chunks": chunks_added}


def reindex_all() -> dict:
    with db() as con:
        sids = [r["id"] for r in con.execute("SELECT id FROM kb_sources WHERE kind != 'note'")]
    tot_f, tot_c = 0, 0
    for sid in sids:
        r = reindex_source(sid)
        tot_f += r["files"]
        tot_c += r["chunks"]
    return {"files": tot_f, "chunks": tot_c}


def watch_changes() -> dict:
    """Fast incremental scan of watched folders/files; only embeds new or modified files."""
    with db() as con:
        sources = [dict(r) for r in con.execute("SELECT id, kind, path FROM kb_sources WHERE kind != 'note'")]
        known = {r["path"]: r["mtime"] for r in con.execute("SELECT path, mtime FROM kb_docs")}
    dirty_sids = []
    for src in sources:
        root = Path(src["path"])
        if not root.exists():
            continue
        changed = False
        if root.is_file():
            mt = root.stat().st_mtime
            if str(root) not in known or abs(known[str(root)] - mt) >= 1e-3:
                changed = True
        elif root.is_dir():
            seen = 0
            for cur, dirs, files in os.walk(root):
                dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]
                for fn in files:
                    fp = Path(cur) / fn
                    if not fn.startswith(".") and fp.suffix.lower() in SUPPORTED_EXTS:
                        seen += 1
                        s = str(fp)
                        try:
                            mt = fp.stat().st_mtime
                        except OSError:
                            continue
                        if s not in known or abs(known[s] - mt) >= 1e-3:
                            changed = True
                            break
                        if seen >= 400:
                            break
                if changed or seen >= 400:
                    break
        if changed:
            dirty_sids.append(src["id"])
    tot_f, tot_c = 0, 0
    for sid in dirty_sids:
        r = reindex_source(sid)
        tot_f += r["files"]
        tot_c += r["chunks"]
    return {"files": tot_f, "chunks": tot_c}


_has_chunks_cache = {"t": 0.0, "val": False}


def has_chunks() -> bool:
    """Fast 0.01ms cached check whether any KB chunks exist (avoids MiniLM init on empty KB)."""
    now = time.time()
    if now - _has_chunks_cache["t"] < 15.0:
        return _has_chunks_cache["val"]
    if not KB_PATH.exists():
        _has_chunks_cache.update(t=now, val=False)
        return False
    try:
        with db() as con:
            row = con.execute("SELECT id FROM kb_chunks LIMIT 1").fetchone()
            val = row is not None
    except Exception:
        val = False
    _has_chunks_cache.update(t=now, val=val)
    return val


def stats() -> dict:
    with db() as con:
        sources = con.execute("SELECT COUNT(*) FROM kb_sources").fetchone()[0]
        docs = con.execute("SELECT COUNT(*) FROM kb_docs").fetchone()[0]
        chunks = con.execute("SELECT COUNT(*) FROM kb_chunks").fetchone()[0]
    return {"sources": sources, "docs": docs, "chunks": chunks}


def list_sources() -> list[dict]:
    with db() as con:
        rows = con.execute(
            "SELECT s.id, s.kind, s.path, s.label, s.added_at, "
            "COUNT(DISTINCT d.id) AS docs, COUNT(c.id) AS chunks "
            "FROM kb_sources s "
            "LEFT JOIN kb_docs d ON d.source_id = s.id "
            "LEFT JOIN kb_chunks c ON c.doc_id = d.id "
            "GROUP BY s.id ORDER BY s.id DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def _get_vec_matrix(con):
    """Return cached (ids_array, Nx384 float32 matrix), refreshed only when kb_chunks changes."""
    row = con.execute("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM kb_chunks").fetchone()
    cnt, max_id = int(row[0] or 0), int(row[1] or 0)
    if cnt == 0:
        return None, None
    dv = con.execute("PRAGMA data_version").fetchone()[0]
    stamp = (cnt, max_id, dv)
    with _vec_cache_lock:
        if _vec_cache["stamp"] == stamp and _vec_cache["ids"] is not None:
            return _vec_cache["ids"], _vec_cache["mat"]
        ids = []
        vecs = []
        for r in con.execute("SELECT id, embedding FROM kb_chunks WHERE embedding IS NOT NULL"):
            v = np.frombuffer(r["embedding"], dtype=np.float32)
            if v.size == 384:
                ids.append(int(r["id"]))
                vecs.append(v)
        if not ids:
            _vec_cache.update(stamp=stamp, ids=np.empty(0, dtype=np.int64), mat=None)
            return None, None
        id_arr = np.array(ids, dtype=np.int64)
        mat = np.vstack(vecs).astype(np.float32)
        _vec_cache.update(stamp=stamp, ids=id_arr, mat=mat)
        return id_arr, mat


def search(query: str, limit: int = 5) -> list[dict]:
    """Hybrid semantic (BLAS matrix MiniLM cosine) + FTS5 keyword search without scanning chunk text."""
    q = query.strip()
    if not q:
        return []
    with db() as con:
        cnt = con.execute("SELECT COUNT(*) FROM kb_chunks").fetchone()[0]
        if not cnt:
            return []

        # 1) FTS5 keyword candidates
        fts_scores: dict[int, float] = {}
        tokens = re.findall(r"[a-zA-Z0-9]+", q)
        if tokens:
            fts_q = " OR ".join(f'"{t}"' for t in tokens[:8])
            try:
                for r in con.execute(
                    "SELECT rowid, bm25(kb_fts) AS b FROM kb_fts WHERE kb_fts MATCH ? LIMIT 40",
                    (fts_q,),
                ):
                    b = float(r["b"])
                    fts_scores[int(r["rowid"])] = min(1.0, max(0.45, 0.45 + max(0.0, -b) / 10.0))
            except Exception:
                pass

        # 2) Vectorized cosine similarity across cached Nx384 matrix
        emb = _get_embedder()
        q_vec = emb._embed_batch([q.lower()])[0] if emb else None
        id_arr, mat = _get_vec_matrix(con) if q_vec is not None else (None, None)

        cand_scores: dict[int, float] = {}
        if q_vec is not None and mat is not None and id_arr is not None and id_arr.size:
            sims = np.maximum(0.0, mat @ q_vec)
            # Consider top 24 semantic hits + all FTS hits
            k_top = min(24, sims.size)
            top_idx = np.argpartition(sims, -k_top)[-k_top:] if sims.size > k_top else np.arange(sims.size)
            for idx in top_idx:
                cid = int(id_arr[idx])
                sem = float(sims[idx])
                kw = fts_scores.get(cid, 0.0)
                sc = max(sem, 0.72 * sem + 0.28 * kw)
                if sc >= 0.22:
                    cand_scores[cid] = sc
            for cid, kw in fts_scores.items():
                if cid not in cand_scores:
                    sc = 0.28 * kw
                    if sc >= 0.22:
                        cand_scores[cid] = sc
        else:
            for cid, kw in fts_scores.items():
                if kw >= 0.22:
                    cand_scores[cid] = kw

        if not cand_scores:
            return []

        top_ids = [cid for cid, _ in sorted(cand_scores.items(), key=lambda x: -x[1])[:limit]]
        ph = ",".join("?" * len(top_ids))
        by_id = {
            int(r["id"]): r
            for r in con.execute(
                f"SELECT c.id, c.text, d.title, d.path FROM kb_chunks c JOIN kb_docs d ON d.id = c.doc_id WHERE c.id IN ({ph})",
                top_ids,
            )
        }
        scored = []
        for cid in top_ids:
            r = by_id.get(cid)
            if not r:
                continue
            scored.append({
                "id": cid,
                "title": r["title"],
                "path": r["path"],
                "snippet": r["text"].replace("\n", " ").strip()[:320],
                "text": r["text"],
                "score": round(cand_scores[cid], 3),
            })
        return scored


def answer(query: str, summarize_fn=None) -> tuple[bool, str, list[dict]]:
    """Retrieve top KB chunks and synthesize a concise spoken answer citing source."""
    hits = search(query, limit=3)
    if not hits:
        return False, f"I didn't find anything about {query} in your knowledge base.", []
    top = hits[0]
    context_block = "\n\n".join(f"[{h['title']}]\n{h['text'][:500]}" for h in hits)
    if summarize_fn:
        try:
            ans = summarize_fn(
                f"Question: {query}\n\nNotes:\n{context_block}\n\n"
                f"Answer the question concisely in 1-2 spoken sentences using only the notes, mentioning {top['title']}.",
                "summarize",
            )
            if ans:
                return True, ans, hits
        except Exception:
            pass
    return True, f"From {top['title']}: {top['snippet'][:240]}", hits


init()
