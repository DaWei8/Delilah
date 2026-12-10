"""Local frequent-request index stored in cache.json for <1 ms repeat lookups."""
import paths
import json
from pathlib import Path

from rapidfuzz import fuzz, utils

import config

CACHE_PATH = paths.data("cache.json")

# Seed common natural-language requests so they work instantly out of the box
DEFAULT_SEEDS = {
    "i need to write some code": {"action": "open", "target": "Visual Studio Code", "hits": 1},
    "write some code": {"action": "open", "target": "Visual Studio Code", "hits": 1},
    "play some music": {"action": "open", "target": "VLC media player", "hits": 1},
    "open my browser": {"action": "open", "target": "Firefox", "hits": 1},
    "browse the internet": {"action": "open", "target": "Firefox", "hits": 1},
    "check my files": {"action": "open", "target": "Files", "hits": 1},
}


class RequestCache:
    def __init__(self, path: Path = CACHE_PATH):
        self.path = path
        self.entries = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        self._save_dict(DEFAULT_SEEDS)
        return dict(DEFAULT_SEEDS)

    def _save_dict(self, data: dict):
        try:
            self.path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception:
            pass

    def lookup(self, text: str, threshold: int = 90):
        """Return {"action","target"} on exact or near-exact hit, else None."""
        q = utils.default_process(text)
        if not q or not self.entries:
            return None
        if q in self.entries:
            self.entries[q]["hits"] = self.entries[q].get("hits", 0) + 1
            return self.entries[q]
        best_key, best_score = None, 0.0
        for k in self.entries:
            s = fuzz.ratio(q, k)
            if s > best_score:
                best_key, best_score = k, s
        if best_score >= threshold and best_key is not None:
            self.entries[best_key]["hits"] = self.entries[best_key].get("hits", 0) + 1
            return self.entries[best_key]
        return None

    def record(self, text: str, action: str, target: str):
        """Remember a single resolved request locally for instant future runs."""
        if action not in ("open", "find_file", "search") or not target:
            return
        q = utils.default_process(text)
        if len(q) < 3:
            return
        prev = self.entries.get(q, {})
        self.entries[q] = {
            "action": action,
            "target": target,
            "hits": prev.get("hits", 0) + 1,
        }
        self._save_dict(self.entries)

    def record_plan(self, text: str, steps: list):
        """Remember a multi-step plan locally for instant future runs."""
        valid = [s for s in steps if s.get("action") in ("open", "find_file", "search") and s.get("target")]
        if not valid:
            return
        q = utils.default_process(text)
        if len(q) < 3:
            return
        prev = self.entries.get(q, {})
        self.entries[q] = {
            "steps": valid,
            "hits": prev.get("hits", 0) + 1,
        }
        self._save_dict(self.entries)
