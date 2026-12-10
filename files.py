"""Fast local file/folder + inside-file text search (Rust PyO3 backed, <1 ms)."""
import os
import subprocess
import threading
import time
from pathlib import Path

from rapidfuzz import fuzz, utils

HOME = Path.home()

NAMED_FOLDERS = {
    "home": HOME,
    "desktop": HOME / "Desktop",
    "documents": HOME / "Documents",
    "docs": HOME / "Documents",
    "downloads": HOME / "Downloads",
    "pictures": HOME / "Pictures",
    "photos": HOME / "Pictures",
    "images": HOME / "Pictures",
    "videos": HOME / "Videos",
    "music": HOME / "Music",
}

SEARCH_ROOTS = [
    HOME / "Desktop",
    HOME / "Documents",
    HOME / "Downloads",
    HOME / "Pictures",
    HOME / "Videos",
    HOME / "Music",
    HOME,
]

SKIP_DIRS = {
    ".git", ".cache", ".local", ".config", ".venv", "venv",
    "node_modules", "__pycache__", "snap", ".mozilla", ".npm",
    ".cargo", ".rustup", "build", "dist", "target", "locales",
}

try:
    import delilah_fast as _rust
except Exception:
    _rust = None

_rust_lock = threading.Lock()
_last_indexed = 0.0
_INDEX_TTL_SEC = 120.0


def _ensure_rust_index():
    global _last_indexed
    if _rust is None:
        return False
    now = time.time()
    if now - _last_indexed < _INDEX_TTL_SEC:
        return True
    with _rust_lock:
        if time.time() - _last_indexed >= _INDEX_TTL_SEC:
            _rust.build_index([str(p) for p in SEARCH_ROOTS], 4)
            _last_indexed = time.time()
    return True


def warmup_index():
    """Pre-build Rust index in background at startup."""
    if _rust is not None:
        threading.Thread(target=_ensure_rust_index, daemon=True).start()


def find_local(query: str, max_depth: int = 4):
    """Return (Path, score) for best local file/folder match, or (None, 0)."""
    q = utils.default_process(query)
    if len(q) < 3:
        return None, 0.0

    clean = q.replace(" folder", "").replace(" directory", "").strip()
    if clean in NAMED_FOLDERS and NAMED_FOLDERS[clean].exists():
        return NAMED_FOLDERS[clean], 100.0

    # Fast compiled Rust path (<1 ms)
    if _ensure_rust_index():
        hits = _rust.search_files(q, 1)
        if hits:
            path_str, score = hits[0]
            return Path(path_str), float(score)
        return None, 0.0

    # Pure-Python fallback
    best_path, best_score = None, 0.0
    seen = set()
    for root in SEARCH_ROOTS:
        if not root.is_dir():
            continue
        root_depth = len(root.parts)
        for cur, dirs, files in os.walk(root):
            cur_p = Path(cur)
            depth = len(cur_p.parts) - root_depth
            limit = 1 if root == HOME else max_depth
            dirs[:] = [
                d for d in dirs
                if not d.startswith(".") and d not in SKIP_DIRS and depth < limit
            ]
            for name in files + dirs:
                if name.startswith("."):
                    continue
                p = cur_p / name
                if p in seen:
                    continue
                seen.add(p)
                stem = p.stem if p.is_file() else p.name
                s = max(
                    fuzz.WRatio(q, p.name, processor=utils.default_process),
                    fuzz.WRatio(q, stem, processor=utils.default_process),
                ) - depth * 1.5
                if s > best_score:
                    best_path, best_score = p, s
    if best_score >= 78:
        return best_path, best_score
    return None, best_score


def search_in_files(query: str, limit: int = 2):
    """Search inside local text/markdown/code files via Rust (<10 ms)."""
    if _ensure_rust_index():
        return _rust.search_content(query.strip(), limit)
    return []


def open_path(path: Path):
    subprocess.Popen(["xdg-open", str(path)], start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def find_latest_file(query: str = "", folder: str = "") -> Path | None:
    """Find the most recent matching file (optionally scoped to a named folder like 'downloads')."""
    import re
    q = (query or "").strip()
    fl = (folder or "").strip().lower()
    want_latest = bool(re.search(r"\b(?:latest|newest|most recent|last|recent)\b", q, re.I))
    ext_m = re.search(r"\b(pdf|txt|md|docx|csv|json|py|png|jpg)\b", q, re.I)
    want_ext = ("." + ext_m.group(1).lower()) if ext_m else ""
    tokens = [
        w for w in re.findall(r"[a-z0-9]+", q.lower())
        if w not in {"latest", "newest", "most", "recent", "last", "file", "the", "my", "in", "from", "on", "a", "an"}
        and (not ext_m or w != ext_m.group(1).lower())
        and (not fl or w != fl)
    ]

    roots = [NAMED_FOLDERS[fl]] if fl in NAMED_FOLDERS and NAMED_FOLDERS[fl].is_dir() else [
        r for r in SEARCH_ROOTS if r != HOME and r.is_dir()
    ]
    candidates: list[tuple[float, float, Path]] = []
    for root in roots:
        for cur, dirs, files in os.walk(root):
            cur_p = Path(cur)
            depth = len(cur_p.parts) - len(root.parts)
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS and depth < 3]
            for name in files:
                if name.startswith("."):
                    continue
                p = cur_p / name
                if want_ext and p.suffix.lower() != want_ext:
                    continue
                nl = name.lower()
                if tokens:
                    hits = sum(1 for tok in tokens if tok in nl)
                    score = (hits / len(tokens)) * 100.0
                    if score < 50.0:
                        score = float(fuzz.partial_ratio(" ".join(tokens), nl))
                        if score < 72.0:
                            continue
                else:
                    score = 100.0
                try:
                    mt = p.stat().st_mtime
                except OSError:
                    mt = 0.0
                candidates.append((mt if want_latest else score, mt, p))

    if candidates:
        candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return candidates[0][2]
    p, _ = find_local(q)
    return p if (p and p.is_file()) else None


def read_local_file(query: str, folder: str = "", max_chars: int = 2400) -> tuple[bool, str, str]:
    """Locate and extract text from a local PDF/MD/TXT/DOCX/code file. Returns (ok, path_str, text)."""
    p = find_latest_file(query, folder=folder)
    if not p or not p.is_file():
        where = f" in {folder}" if folder else ""
        return False, "", f"error: no file matching '{query}' found{where}"
    try:
        import kb
        text = kb._extract_text(p)
    except Exception:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            return False, str(p), f"error: could not read {p.name} ({e})"
    clean = " ".join((text or "").split())
    if not clean:
        return False, str(p), f"error: {p.name} has no extractable text"
    return True, str(p), f"[{p.name}] {clean[:max_chars]}"
