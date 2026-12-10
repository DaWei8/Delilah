"""User-editable voice routines / macros stored in routines.json."""
import paths
import json
from rapidfuzz import fuzz, utils

import config

ROUTINES_PATH = paths.data("routines.json")

DEFAULT_ROUTINES = {
    "work mode": [
        {"action": "open", "target": "Visual Studio Code"},
        {"action": "open", "target": "Terminal"},
        {"action": "open", "target": "Firefox"},
    ],
    "coding mode": [
        {"action": "open", "target": "Visual Studio Code"},
        {"action": "open", "target": "Terminal"},
    ],
    "chill mode": [
        {"action": "open", "target": "Spotify"},
        {"action": "system", "target": "vol_down"},
    ],
    "focus mode": [
        {"action": "system", "target": "vol_mute"},
        {"action": "open", "target": "Visual Studio Code"},
    ],
}


def load_routines() -> dict:
    if ROUTINES_PATH.exists():
        try:
            d = json.loads(ROUTINES_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    ROUTINES_PATH.write_text(json.dumps(DEFAULT_ROUTINES, indent=2), encoding="utf-8")
    return dict(DEFAULT_ROUTINES)


def match_routine(text: str):
    """Return (name, steps) if text matches a routine, else (None, None)."""
    q = utils.default_process(text)
    for prefix in ("start ", "activate ", "enable ", "turn on ", "run ", "switch to "):
        if q.startswith(prefix):
            q = q[len(prefix):].strip()
    routines = load_routines()
    if q in routines:
        return q, routines[q]
    best_name, best_score = None, 0.0
    for name in routines:
        s = fuzz.ratio(q, name)
        if s > best_score:
            best_name, best_score = name, s
    if best_score >= 86 and best_name:
        return best_name, routines[best_name]
    return None, None
