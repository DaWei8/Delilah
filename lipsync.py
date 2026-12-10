"""Text + audio aligned lip-sync for Delilah's avatar.

WHAT shape: each spoken clause is converted to phonemes (CMU Pronouncing
Dictionary, offline) and mapped onto the 44 visemes of the reference sheet.

WHEN: voice.py pushes the exact PCM it writes to the speaker with its sample
offset. Every 10 ms hop is measured (loudness, frication). Syllable nuclei
(voiced loudness peaks) are matched one-to-one with the clause's vowels, and
the consonants are laid into the gaps between them (lip closures, f/v, s/sh
come from the audio itself). The renderer samples the timeline with the
playback clock, so the mouth stays locked to what you hear.
"""
from __future__ import annotations

import re
import threading
import time

import numpy as np

HOP_SEC = 0.010
REST = 22

# ARPAbet -> viseme ID on the reference sheet
ARPA_VISEME = {
    "AA": 8, "AE": 1, "AH": 5, "AO": 11, "AW": 16, "AY": 14, "EH": 2, "ER": 10,
    "EY": 13, "IH": 3, "IY": 9, "OW": 17, "OY": 15, "UH": 6, "UW": 12,
    "P": 21, "B": 22, "M": 36, "F": 27, "V": 28, "TH": 29, "DH": 30, "T": 23,
    "D": 24, "K": 25, "G": 26, "S": 31, "Z": 32, "SH": 33, "ZH": 34, "HH": 35,
    "N": 37, "NG": 38, "CH": 39, "JH": 40, "L": 41, "R": 42, "W": 43, "Y": 44,
}
VOWELS = {"AA", "AE", "AH", "AO", "AW", "AY", "EH", "ER", "EY", "IH", "IY", "OW", "OY", "UH", "UW"}
BILABIAL = {21, 22, 36}
FRICATIVE_V = {27, 28, 29, 30, 31, 32, 33, 34, 39, 40}
# how visible a consonant is on the lips (kept first when a gap is too short)
VIS_PRIORITY = {21: 10, 22: 10, 36: 10, 27: 9, 28: 9, 43: 8, 33: 7, 34: 7, 39: 7, 40: 7,
                29: 6, 30: 6, 41: 5, 42: 5, 31: 4, 32: 4, 23: 3, 24: 3, 37: 3, 25: 2,
                26: 2, 38: 2, 35: 1, 44: 1}
SCHWA = 7

# Continuous 2.5D articulation targets per viseme: (jaw_open 0..1, lip_wide -1..+1)
VISEME_PARAMS: dict[int, tuple[float, float]] = {
    1: (0.82, 0.25),   # æ "cat"
    2: (0.55, 0.35),   # e "bed"
    3: (0.35, 0.40),   # ɪ "sit"
    4: (0.68, -0.30),  # ɒ "hot"
    5: (0.58, 0.05),   # ʌ "cup"
    6: (0.42, -0.50),  # ʊ "foot"
    7: (0.38, 0.00),   # ə "sofa"
    8: (1.00, 0.00),   # ɑ: "father"
    9: (0.34, 0.85),   # i: "see"
    10: (0.48, -0.20), # ɜ: "bird"
    11: (0.85, -0.35), # ɔ: "saw"
    12: (0.30, -0.85), # u: "too"
    13: (0.52, 0.55),  # eɪ "day"
    14: (0.76, 0.25),  # aɪ "my"
    15: (0.60, -0.15), # ɔɪ "boy"
    16: (0.74, -0.35), # aʊ "now"
    17: (0.50, -0.55), # əʊ "go"
    18: (0.48, 0.35),  # ɪə "near"
    19: (0.62, 0.25),  # eə "hair"
    20: (0.42, -0.45), # ʊə "cure"
    21: (0.00, 0.00),  # p closed
    22: (0.00, 0.00),  # b closed/rest
    23: (0.24, 0.20),  # t
    24: (0.28, 0.20),  # d
    25: (0.36, 0.10),  # k
    26: (0.36, 0.10),  # g
    27: (0.15, 0.15),  # f
    28: (0.16, 0.15),  # v
    29: (0.24, 0.25),  # θ "think"
    30: (0.24, 0.25),  # ð "them"
    31: (0.20, 0.60),  # s
    32: (0.22, 0.58),  # z
    33: (0.25, -0.55), # ʃ "she"
    34: (0.25, -0.52), # ʒ
    35: (0.42, 0.05),  # h
    36: (0.00, 0.00),  # m closed
    37: (0.26, 0.20),  # n
    38: (0.34, 0.10),  # ŋ
    39: (0.28, -0.40), # tʃ "chin"
    40: (0.28, -0.38), # dʒ "jam"
    41: (0.34, 0.22),  # l
    42: (0.30, -0.35), # r
    43: (0.28, -0.90), # w
    44: (0.32, 0.65),  # j "yet"
}
WIDE_VOWELS = {1, 8, 11, 14, 16}

# letter fallback for words missing from the dictionary
_LETTER = [
    ("tion", ["SH", "AH", "N"]), ("sion", ["ZH", "AH", "N"]), ("ough", ["AO"]), ("igh", ["AY"]),
    ("tch", ["CH"]), ("dge", ["JH"]), ("ee", ["IY"]), ("ea", ["IY"]), ("oo", ["UW"]),
    ("ai", ["EY"]), ("ay", ["EY"]), ("oi", ["OY"]), ("oy", ["OY"]), ("ou", ["AW"]),
    ("ow", ["OW"]), ("oa", ["OW"]), ("au", ["AO"]), ("aw", ["AO"]), ("er", ["ER"]),
    ("ir", ["ER"]), ("ur", ["ER"]), ("ar", ["AA", "R"]), ("or", ["AO", "R"]), ("sh", ["SH"]),
    ("ch", ["CH"]), ("th", ["TH"]), ("ng", ["NG"]), ("ph", ["F"]), ("wh", ["W"]),
    ("ck", ["K"]), ("qu", ["K", "W"]),
    ("a", ["AE"]), ("e", ["EH"]), ("i", ["IH"]), ("o", ["AA"]), ("u", ["AH"]), ("y", ["IY"]),
    ("b", ["B"]), ("c", ["K"]), ("d", ["D"]), ("f", ["F"]), ("g", ["G"]), ("h", ["HH"]),
    ("j", ["JH"]), ("k", ["K"]), ("l", ["L"]), ("m", ["M"]), ("n", ["N"]), ("p", ["P"]),
    ("r", ["R"]), ("s", ["S"]), ("t", ["T"]), ("v", ["V"]), ("w", ["W"]), ("x", ["K", "S"]),
    ("z", ["Z"]),
]
_DIGITS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]

_CMU = None
_CMU_LOCK = threading.Lock()


def _cmu():
    global _CMU
    with _CMU_LOCK:
        if _CMU is None:
            try:
                import cmudict
                _CMU = cmudict.dict()
            except Exception:
                _CMU = {}
    return _CMU


def _letters_to_arpa(word: str) -> list[str]:
    out, i = [], 0
    while i < len(word):
        for pat, ph in _LETTER:
            if word.startswith(pat, i):
                if not (pat == "e" and i == len(word) - 1 and len(word) > 2):  # silent final e
                    out.extend(ph)
                i += len(pat)
                break
        else:
            i += 1
    return out


def text_to_phones(text: str) -> list[tuple[int, bool, bool]]:
    """Text -> [(viseme, is_vowel, stressed)]."""
    d = _cmu()
    words = re.findall(r"[a-z']+|\d", (text or "").lower())
    out: list[tuple[int, bool, bool]] = []
    for w in words:
        if w.isdigit():
            w = _DIGITS[int(w)]
        w = w.strip("'")
        if not w:
            continue
        prons = d.get(w)
        arpa = [p for p in prons[0]] if prons else _letters_to_arpa(w)
        for p in arpa:
            base = re.sub(r"\d", "", p)
            vid = ARPA_VISEME.get(base)
            if vid is None:
                continue
            vowel = base in VOWELS
            stressed = p.endswith("1") or p.endswith("2")
            if base == "AH" and p.endswith("0"):
                vid = SCHWA
            out.append((vid, vowel, stressed))
    return out


def phones_to_syllables(phones):
    """Group into [{'onset': [vid..], 'vowel': vid, 'coda': [vid..]}]; coda only on the last syllable."""
    syls, pending = [], []
    for vid, vowel, _st in phones:
        if vowel:
            syls.append({"onset": pending, "vowel": vid, "coda": []})
            pending = []
        else:
            pending.append(vid)
    if syls:
        syls[-1]["coda"] = pending
    elif pending:
        syls.append({"onset": pending, "vowel": SCHWA, "coda": []})
    return syls


def frame_features(x: np.ndarray, sr: int):
    """(rms, zcr, frication_ratio, hi_centroid, voicing) per 10 ms hop, 20 ms windows."""
    hop = int(round(sr * HOP_SEC))
    win = hop * 2
    n = 1 + (x.size - win) // hop
    if n <= 0:
        z = np.zeros(0, np.float32)
        return z, z, z, z, z
    idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
    fr = x[idx].astype(np.float32)
    rms = np.sqrt(np.mean(fr * fr, axis=1) + 1e-12)
    zcr = np.mean(np.abs(np.diff(np.signbit(fr).astype(np.int8), axis=1)), axis=1)
    pe = np.concatenate([fr[:, :1], fr[:, 1:] - 0.97 * fr[:, :-1]], axis=1)
    n_fft = 1 << int(np.ceil(np.log2(win)))
    spec = np.abs(np.fft.rfft(pe * np.hanning(win)[None, :], n_fft)) ** 2
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)
    tot = spec[:, freqs >= 70].sum(axis=1) + 1e-12
    m_hi = freqs >= 3800
    hi = spec[:, m_hi].sum(axis=1)
    hi_c = (spec[:, m_hi] * freqs[m_hi][None, :]).sum(axis=1) / (hi + 1e-12)
    # fast single-spectrum voicing proxy: low-band dominance * low-ZCR smoothness (zero 2nd FFT)
    low_e = spec[:, (freqs >= 80) & (freqs <= 900)].sum(axis=1)
    voicing = np.clip((low_e / tot) * 1.35 * (1.0 - np.clip(zcr * 2.2, 0.0, 0.85)), 0.0, 1.2)
    return rms, zcr, np.clip(hi / tot, 0, 1), hi_c, voicing


class _ClauseAligner:
    """Online nucleus <-> vowel matching for one clause."""

    CONFIRM = 3        # voiced hops needed to confirm a syllable nucleus
    MIN_CONS = 4       # hops per consonant (40 ms)
    MIN_SPLIT = 7      # min nucleus length before a dip can split it (70 ms)

    def __init__(self, tl: "LipSyncTimeline", text: str, start_idx: int):
        self.tl = tl
        self.syls = phones_to_syllables(text_to_phones(text))
        self.si = 0                    # index of the next syllable to place
        self.in_nuc = False
        self.run = 0
        self.nuc_start = 0
        self.nmax = 0.0
        self.nmin = 1.0
        self.nmin_idx = 0
        self.gap_start = start_idx
        self.prev_coda: list[int] = []

    def _cur_vowel(self, level: float) -> int:
        if self.si < len(self.syls):
            return self.syls[self.si]["vowel"]
        return 1 if level > 0.6 else SCHWA

    def _place_consonants(self, g0: int, g1: int, coda: list[int], onset: list[int]):
        """Lay consonants into frames [g0, g1): coda first, onset last (next to the vowel)."""
        length = g1 - g0
        cons = coda + onset
        if length <= 0 or not cons:
            return
        slots = max(1, length // self.MIN_CONS)
        if len(cons) > slots:
            keep = sorted(range(len(cons)), key=lambda i: -VIS_PRIORITY.get(cons[i], 0))[:slots]
            cons = [cons[i] for i in sorted(keep)]
        n_coda = len([c for c in cons[:len(coda)]]) if coda else 0
        per = min(7, max(self.MIN_CONS, length // max(1, len(cons))))
        vis = self.tl._vis
        # coda right after the previous vowel
        k = g0
        for c in cons[:n_coda]:
            for j in range(k, min(g1, k + per)):
                vis[j] = c
            k += per
        # onset right before the next vowel
        k = g1
        for c in reversed(cons[n_coda:]):
            for j in range(max(g0, k - per), k):
                vis[j] = c
            k -= per

    def _start_nucleus(self, k0: int, level: float):
        syl = self.syls[self.si] if self.si < len(self.syls) else {"onset": [], "coda": []}
        onset = list(syl.get("onset", []))
        gap = k0 - self.gap_start
        self._place_consonants(self.gap_start, k0, self.prev_coda, onset)
        vowel = self._cur_vowel(level)
        vis = self.tl._vis
        for j in range(k0, len(vis)):
            vis[j] = vowel
        # voiced onsets (m, b, w, l...) have no silent gap: show them at the start of the nucleus
        if onset and gap < self.MIN_CONS:
            lead = onset[-1]
            if lead in BILABIAL or lead in (27, 28, 43, 41, 42):
                for j in range(k0, min(len(vis), k0 + 5)):
                    vis[j] = lead
        self.prev_coda = []
        self.in_nuc = True
        self.nuc_start = k0
        self.nmax = level
        self.nmin = level
        self.nmin_idx = k0

    def _end_nucleus(self, k_end: int):
        self.in_nuc = False
        self.gap_start = k_end
        if self.si < len(self.syls):
            self.prev_coda = list(self.syls[self.si].get("coda", []))
        self.si += 1

    def feed(self, k: int, kind: int, level: float, fric_vis: int):
        vis = self.tl._vis
        if kind == 1:  # voiced
            if not self.in_nuc:
                self.run += 1
                vis[k] = REST
                if self.run >= self.CONFIRM:
                    self._start_nucleus(k - self.CONFIRM + 1, level)
                return
            vis[k] = self._cur_vowel(level)
            if level > self.nmax:
                self.nmax, self.nmin, self.nmin_idx = level, level, k
            elif level < self.nmin:
                self.nmin, self.nmin_idx = level, k
            # a gentler dip followed by a rise = next syllable inside fluent speech
            if (k - self.nuc_start >= self.MIN_SPLIT and self.nmin < 0.72 * self.nmax
                    and level - self.nmin > 0.18 * self.nmax and self.si + 1 < len(self.syls)):
                split = self.nmin_idx + 1
                self._end_nucleus(split)
                self._start_nucleus(split, level)
            return
        # unvoiced / silent
        self.run = 0
        if self.in_nuc:
            self._end_nucleus(k)
        vis[k] = fric_vis if kind == 2 else REST

    def finish(self, k_end: int):
        if self.in_nuc:
            self._end_nucleus(k_end)
        if self.prev_coda:
            self._place_consonants(self.gap_start, min(k_end, self.gap_start + self.MIN_CONS * len(self.prev_coda)),
                                   self.prev_coda, [])
            self.prev_coda = []


class LipSyncTimeline:
    """Per-stream viseme track indexed in 10 ms hops from playback start."""

    def __init__(self, av_offset_sec: float = 0.08):
        self._lock = threading.Lock()
        self.av_offset = av_offset_sec
        self._reset_locked()

    def _reset_locked(self):
        self._t0 = 0.0
        self._sr = 24000
        self._vis: list[int] = []
        self._lvl: list[float] = []
        self._peak = 0.0
        self._carry = np.zeros(0, np.float32)
        self._next_sample = 0       # sample offset of the next un-analyzed hop
        self._clause: _ClauseAligner | None = None
        self._pending_text: str | None = None
        self._active = False

    # ---- producer side ---------------------------------------------------------
    def begin(self, sr: int, t0: float | None = None) -> int:
        with self._lock:
            sid = getattr(self, "_stream_id", 0) + 1
            self._reset_locked()
            self._stream_id = sid
            self._sr = int(sr)
            self._t0 = time.monotonic() if t0 is None else t0
            self._active = True
            return sid

    def set_t0(self, t0: float):
        with self._lock:
            self._t0 = t0

    def begin_clause(self, text: str):
        """Next pushed audio belongs to this clause."""
        _cmu()  # warm dictionary
        with self._lock:
            if self._clause is not None:
                self._clause.finish(len(self._vis))
            self._clause = _ClauseAligner(self, text, len(self._vis))

    def push(self, samples: np.ndarray, sample_offset: int):
        if samples is None or samples.size == 0:
            return
        x = samples.astype(np.float32).ravel()
        with self._lock:
            if not self._active:
                return
            sr = self._sr
            hop = int(round(sr * HOP_SEC))
            expected = self._next_sample + self._carry.size
            if sample_offset > expected:  # unpushed silence (breaths)
                x = np.concatenate([np.zeros(sample_offset - expected, np.float32), x])
            elif sample_offset < expected:
                x = x[expected - sample_offset:]
            buf = np.concatenate([self._carry, x]) if self._carry.size else x
            if buf.size < hop * 2:
                self._carry = buf
                return
            rms, zcr, fric, hi_c, voc = frame_features(buf, sr)
            n = rms.size
            used = n * hop
            if self._peak <= 0:
                self._peak = max(0.02, float(np.percentile(rms, 95)))
            levels = np.clip(rms / max(self._peak, 1e-4), 0.0, 1.0)
            if n >= 3:
                levels_sm = np.convolve(np.pad(levels, (1, 1), mode="edge"), np.array([0.25, 0.5, 0.25]), mode="valid")
            else:
                levels_sm = levels
            seg_start = len(self._vis)
            for i in range(n):
                self._peak = max(self._peak * 0.9995, float(rms[i]))
                level = float(levels_sm[i])
                if rms[i] < 0.004 or level < 0.10:
                    kind = 0
                elif fric[i] > 0.45 and zcr[i] > 0.15:
                    kind = 2
                elif level >= 0.16 and voc[i] > 0.35:
                    kind = 1
                else:
                    kind = 0
                fric_vis = 31 if hi_c[i] > 6000 else 33
                k = len(self._vis)
                self._vis.append(REST)
                self._lvl.append(level)
                if self._clause is None:
                    self._clause = _ClauseAligner(self, "", k)
                self._clause.feed(k, kind, level, fric_vis)
            # Co-articulation smoothing: soften abrupt closed <-> wide-open mouth jumps
            for j in range(max(1, seg_start), len(self._vis) - 1):
                prev_v, cur_v, next_v = self._vis[j - 1], self._vis[j], self._vis[j + 1]
                if prev_v in BILABIAL and cur_v in WIDE_VOWELS and next_v == cur_v:
                    self._vis[j] = SCHWA
                elif prev_v in WIDE_VOWELS and cur_v in BILABIAL and next_v == cur_v:
                    self._vis[j] = SCHWA
            self._carry = buf[used:]
            self._next_sample += used

    def end(self):
        with self._lock:
            if self._clause is not None:
                self._clause.finish(len(self._vis))
                self._clause = None

    def play_buffer(self, data: np.ndarray, sr: int, t0: float | None = None, text: str = "") -> int:
        """Whole clip (pre-rendered WAV) in one go."""
        sid = self.begin(sr, t0)
        if text:
            self.begin_clause(text)
        self.push(data, 0)
        self.end()
        return sid

    def clear(self, stream_id: int | None = None):
        with self._lock:
            if stream_id is not None and stream_id != getattr(self, "_stream_id", 0):
                return
            sid = getattr(self, "_stream_id", 0)
            self._reset_locked()
            self._stream_id = sid

    # ---- consumer side ---------------------------------------------------------
    def sample(self, now: float | None = None):
        """(viseme, loudness) at the playback position, or None when not speaking."""
        now = time.monotonic() if now is None else now
        with self._lock:
            n = len(self._vis)
            if n == 0:
                return None
            k = int((now - self._t0 - self.av_offset) / HOP_SEC)
            if k < -5 or k >= n + 12:
                return None
            if k < 0:
                return REST, 0.0
            if k >= n:
                return REST, 0.0
            return self._vis[k], self._lvl[k]

    def sample_rich(self, now: float | None = None) -> tuple[int, float, float, float] | None:
        """(viseme_id, jaw_open 0..1, lip_wide -1..+1, loudness 0..1) at current playback time."""
        smp = self.sample(now)
        if smp is None:
            return None
        vis, lvl = smp
        base_open, wide = VISEME_PARAMS.get(vis, (0.35, 0.0))
        if vis in BILABIAL:
            jaw = 0.0
        else:
            jaw = max(0.0, min(1.0, base_open * (0.45 + 0.75 * min(1.0, lvl * 1.25))))
        return vis, jaw, wide, lvl

    def debug_track(self) -> tuple[list[int], list[float]]:
        with self._lock:
            return list(self._vis), list(self._lvl)


TIMELINE = LipSyncTimeline()
