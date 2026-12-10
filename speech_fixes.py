"""Learn from your corrections: when Delilah mishears you and you say "no, I said ...", she compares
what she heard with what you meant, remembers the misheard words, and fixes them next time.

Safety, so a real word isn't changed everywhere after one slip:
- every fix is also learned with the word before it ("call Sunday" -> "call Tunde"), and those
  context fixes apply straight away;
- a single word that is a real English word ("Sunday") is only replaced on its own once you've
  corrected it twice; a non-word ("Shoma") is replaced after the first correction;
- the names and unusual words you correct are added to her listening word list.
Everything is stored locally (speech_fixes table) and can be removed in Settings > Hearing your voice."""
import difflib
import re
import time

import store

_DICT = None
_cache = None          # (loaded_at, rows)
_TTL = 30


def _ensure():
    with store.db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS speech_fixes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            heard TEXT NOT NULL, fixed TEXT NOT NULL,
            count INTEGER NOT NULL DEFAULT 1, context INTEGER NOT NULL DEFAULT 0,
            created REAL, last_seen REAL, used INTEGER NOT NULL DEFAULT 0,
            UNIQUE(heard, fixed))""")


def _words_dict() -> set[str]:
    global _DICT
    if _DICT is None:
        _DICT = set()
        for p in ("/usr/share/dict/words", "/usr/share/dict/british-english", "/usr/share/dict/american-english"):
            try:
                with open(p, encoding="utf-8", errors="ignore") as f:
                    _DICT.update(w.strip().lower() for w in f if w.strip() and "'" not in w)
            except OSError:
                pass
    return _DICT


def is_word(w: str) -> bool:
    d = _words_dict()
    return not d or w.lower() in d


def _toks(text: str) -> list[str]:
    """Words with their original spelling, minus punctuation at the edges (keeps 3,500 and Mrs.)."""
    return [t for t in (re.sub(r"^[^\w₦$]+|[^\w%]+$", "", w) for w in text.split()) if t]


def _key(w: str) -> str:
    return re.sub(r"[^\w]", "", w.lower())


def learn(heard: str, meant: str) -> list[tuple[str, str]]:
    """Compare what was heard with what was meant; store the differing word groups. Returns the
    pairs learned ([] when the sentences are the same, or too different to be a correction)."""
    h, m = _toks(heard), _toks(meant)
    hk, mk = [_key(w) for w in h], [_key(w) for w in m]
    if not h or not m or hk == mk:
        return []
    sm = difflib.SequenceMatcher(a=hk, b=mk, autojunk=False)
    if sm.ratio() < 0.15 and len(h) > 2:          # a different command, not a fix of the last one
        return []
    pairs = []
    for op, a0, a1, b0, b1 in sm.get_opcodes():
        if op != "replace" or (a1 - a0) > 6 or (b1 - b0) > 6:
            continue
        wrong, right = " ".join(hk[a0:a1]), " ".join(m[b0:b1])
        if not wrong or wrong == _key(right).replace(" ", ""):
            continue
        pairs.append((wrong, right, 0))
        if 1 < (a1 - a0) == (b1 - b0):               # same length: learn the words one by one too
            for x, y in zip(range(a0, a1), range(b0, b1)):
                if hk[x] != mk[y] and len(hk[x]) >= 3:
                    pairs.append((hk[x], m[y], 0))
        if a0 > 0:                                  # the same fix with the word before it
            pairs.append((hk[a0 - 1] + " " + wrong, m[b0 - 1] + " " + right if b0 > 0 else right, 1))
    if not pairs:
        return []
    _ensure()
    now = time.time()
    with store.db() as con:
        for wrong, right, ctx in pairs:
            con.execute("""INSERT INTO speech_fixes (heard, fixed, count, context, created, last_seen)
                           VALUES (?, ?, 1, ?, ?, ?)
                           ON CONFLICT(heard, fixed) DO UPDATE SET count = count + 1, last_seen = excluded.last_seen""",
                        (wrong, right, ctx, now, now))
    global _cache
    _cache = None
    return [(w, r) for w, r, _ in pairs]


def _rows() -> list[dict]:
    global _cache
    if _cache and time.time() - _cache[0] < _TTL:
        return _cache[1]
    try:
        _ensure()
        with store.db() as con:
            rows = [dict(r) for r in con.execute("SELECT * FROM speech_fixes ORDER BY last_seen DESC")]
    except Exception:
        rows = []
    _cache = (time.time(), rows)
    return rows


def _active(r: dict, rows: list[dict] | None = None) -> bool:
    """Apply a fix only when it's safe. A phrase or a word-in-context fix applies at once when it
    involves a word that isn't ordinary English (a name like Tunde, a mishearing like Shoma);
    with ordinary words ("turn all" -> "turn off") it waits for a second correction. A single
    ordinary word on its own ("Sunday") needs three corrections, and tiny words never apply alone."""
    hw, fw = r["heard"].split(), r["fixed"].split()
    if len(hw) == 1 and not r["context"]:          # one word, anywhere in a sentence: be strict
        if not is_word(hw[0]):
            return True
        if r["count"] < 3 or len(hw[0]) < 4:        # "all", "the", "at" are only fixed in context
            return False
        # and only once it was corrected after at least two different words ("call Sunday", "text Sunday")
        ctx = {c["heard"].split()[0] for c in (rows if rows is not None else _rows())
               if c["context"] and c["heard"].endswith(" " + r["heard"]) and c["fixed"].endswith(" " + r["fixed"])}
        return len(ctx) >= 2
    if r["count"] >= 2:
        return True
    if r["context"]:
        hw, fw = hw[1:], fw[1:]
    return any(not is_word(w) for w in hw) or any(not is_word(_key(w)) for w in fw)


def apply(text: str) -> tuple[str, list[str]]:
    """Fix the words Delilah has learned she mishears. Returns (text, [(heard, fixed) applied])."""
    every = _rows()
    rows = [r for r in every if _active(r, every)]
    if not rows or not text:
        return text, []
    rows.sort(key=lambda r: (-len(r["heard"].split()), -r["count"]))   # most specific first
    out, done, used = text, [], []
    for r in rows:
        words = r["heard"].split()
        # match the words in order, ignoring case and punctuation between them
        pat = (r"(?<![\w])" + r"[^\w]{0,3}".join("'?".join(re.escape(ch) for ch in w) for w in words)
               + r"(?![\w])")
        new, n = re.subn(pat, r["fixed"], out, flags=re.I)
        if n:
            out = new
            done.append((r["heard"], r["fixed"]))
            used.append(r["id"])
    if used:
        try:
            with store.db() as con:
                con.executemany("UPDATE speech_fixes SET used = used + 1 WHERE id = ?", [(i,) for i in used])
        except Exception:
            pass
    return out, done


def vocab(limit: int = 20) -> list[str]:
    """Names and unusual words you've corrected, for Delilah's listening word list."""
    seen, out = set(), []
    for r in sorted(_rows(), key=lambda r: (-r["count"], -(r["last_seen"] or 0))):
        for w in r["fixed"].split():
            k = w.lower().strip(".,")
            if k in seen or len(k) < 3 or any(ch.isdigit() for ch in k):
                continue
            if not is_word(k):
                seen.add(k)
                out.append(w.strip(".,"))
    return out[:limit]


def all_fixes() -> list[dict]:
    """What the Hub shows: one row per fix (context versions folded into their word fix)."""
    rows = _rows()
    plain = [r for r in rows if not r["context"]]
    for r in plain:
        r["active"] = _active(r, rows) or any(
            _active(c, rows) for c in rows
            if c["context"] and c["heard"].endswith(" " + r["heard"]) and c["fixed"].endswith(" " + r["fixed"]))
        r["needs_more"] = not _active(r, rows)
    return plain


def delete(fix_id: int):
    """Forget a fix, and the context versions of it."""
    global _cache
    with store.db() as con:
        r = con.execute("SELECT heard, fixed FROM speech_fixes WHERE id = ?", (fix_id,)).fetchone()
        if r:
            con.execute("DELETE FROM speech_fixes WHERE id = ? OR (context = 1 AND heard LIKE ? AND fixed LIKE ?)",
                        (fix_id, "% " + r["heard"], "% " + r["fixed"]))
    _cache = None


# "no, I said X" / "I meant X" / "no, it's X" ...
_CORRECTION = re.compile(
    r"^\s*(?:(?:no|nope|sorry|nah)[\s,.!]+(?:delilah[\s,.!]+)?(?:i\s+said|i\s+meant|i\s+mean|it'?s|it\s+is|i\s+was\s+saying)"
    r"|i\s+said|i\s+meant|that'?s\s+not\s+what\s+i\s+said[\s,.!]+i\s+said)[\s,:]+(.+?)\s*$", re.I)


def parse_correction(text: str) -> str | None:
    m = _CORRECTION.match(text or "")
    if not m:
        return None
    meant = m.group(1).strip().strip("\"“”'")
    return meant if len(meant) >= 2 else None


def forget(heard: str, fixed: str):
    """Remove a fix (and its context versions) that turned out to be wrong."""
    _ensure()
    with store.db() as con:
        r = con.execute("SELECT id FROM speech_fixes WHERE heard = ? AND fixed = ?", (heard, fixed)).fetchone()
    if r:
        delete(r["id"])
