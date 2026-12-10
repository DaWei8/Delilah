"""Sub-2ms local semantic intent router using all-MiniLM-L6-v2 ONNX with lazy session & disk-cached vectors."""
import hashlib
import json
import threading
from pathlib import Path
import numpy as np

import config
import paths

INTENT_EXAMPLES = {
    "open": [
        "open firefox", "launch chrome", "start visual studio code",
        "i want to write some code", "i need to edit a photo",
        "open my terminal", "fire up spotify", "open calculator",
    ],
    "find_file": [
        "find my resume pdf", "where is my invoice document",
        "search my computer for budget", "open my downloads folder",
        "locate project notes on my laptop", "what did my notes say about meeting",
    ],
    "search": [
        "who won the world cup", "what is the capital of france",
        "how tall is mount everest", "search online for python tutorials",
        "latest news about space", "tell me about quantum physics",
    ],
    "media": [
        "pause music", "play music", "resume playback",
        "next song", "skip this track", "previous song",
        "what song is playing right now",
    ],
    "timer": [
        "set a timer for 5 minutes", "timer 10 minutes",
        "remind me in 15 minutes to check email",
        "remind me at 5 pm to send invoice",
    ],
    "dictate": [
        "type hello world", "dictate this message",
        "write out I will be there in five minutes",
    ],
    "routine": [
        "work mode", "start work mode", "chill mode",
        "focus mode", "coding mode", "activate chill mode",
    ],
    "system": [
        "go to sleep", "put my laptop to sleep", "lock the screen",
        "turn up the volume", "volume down", "mute the audio",
    ],
}


_SHARED_LOCK = threading.Lock()
_SHARED_ROUTER = None


def get_shared_router() -> "SemanticRouter":
    global _SHARED_ROUTER
    if _SHARED_ROUTER is None:
        with _SHARED_LOCK:
            if _SHARED_ROUTER is None:
                _SHARED_ROUTER = SemanticRouter()
    return _SHARED_ROUTER


class SemanticRouter:
    """Lazy-loads ONNX only on first embed call (0.2 ms init); caches static intent vectors on disk."""

    def __init__(self, model_dir: Path | None = None):
        self.model_dir = model_dir or (config.MODELS / "minilm")
        self._onnx_path = self.model_dir / "model_quantized.onnx"
        self._tok_path = self.model_dir / "tokenizer.json"
        self._available = self._onnx_path.exists() and self._tok_path.exists()
        self.session = None
        self.tokenizer = None
        self._valid_inputs: set[str] = set()
        self._load_lock = threading.Lock()
        self.centroids: dict[str, np.ndarray] = {}
        self.examples: list[tuple[str, np.ndarray]] = []
        self._ex_intents: list[str] = []
        self._ex_mat: np.ndarray | None = None
        self._intents_ready = False

    def _ensure_session(self) -> bool:
        if not self._available:
            return False
        if self.session is not None:
            return True
        with self._load_lock:
            if self.session is not None:
                return True
            import onnxruntime as ort
            from tokenizers import Tokenizer

            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 2
            opts.inter_op_num_threads = 1
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            opts.log_severity_level = 3
            self.session = ort.InferenceSession(str(self._onnx_path), opts, providers=["CPUExecutionProvider"])
            self._valid_inputs = {i.name for i in self.session.get_inputs()}
            tok = Tokenizer.from_file(str(self._tok_path))
            tok.enable_truncation(max_length=64)
            tok.enable_padding(pad_id=0, pad_token="[PAD]")
            self.tokenizer = tok
        return True

    def _ensure_intents(self) -> bool:
        if self._intents_ready:
            return True
        if not self._available:
            return False
        sig = hashlib.sha256(
            (json.dumps(INTENT_EXAMPLES, sort_keys=True) + f"|{self._onnx_path.stat().st_mtime_ns}").encode("utf-8")
        ).hexdigest()[:20]
        cache_file = paths.cache(f"router_vecs_{sig}.npz")
        if cache_file.exists():
            try:
                dat = np.load(cache_file, allow_pickle=False)
                ex_mat = dat["ex_mat"].astype(np.float32)
                ex_intents = json.loads(str(dat["ex_intents_json"]))
                c_keys = json.loads(str(dat["c_keys_json"]))
                c_mat = dat["c_mat"].astype(np.float32)
                self._ex_mat = ex_mat
                self._ex_intents = ex_intents
                self.examples = list(zip(ex_intents, ex_mat))
                self.centroids = {k: c_mat[i] for i, k in enumerate(c_keys)}
                self._intents_ready = True
                return True
            except Exception:
                pass

        if not self._ensure_session():
            return False
        ex_intents: list[str] = []
        ex_vecs: list[np.ndarray] = []
        c_keys: list[str] = []
        c_vecs: list[np.ndarray] = []
        for intent, phrases in INTENT_EXAMPLES.items():
            vecs = self._embed_batch(phrases)
            for v in vecs:
                ex_intents.append(intent)
                ex_vecs.append(v)
            c = vecs.mean(axis=0)
            cn = (c / (np.linalg.norm(c) + 1e-9)).astype(np.float32)
            self.centroids[intent] = cn
            c_keys.append(intent)
            c_vecs.append(cn)
        self._ex_intents = ex_intents
        self._ex_mat = np.vstack(ex_vecs).astype(np.float32)
        self.examples = list(zip(ex_intents, self._ex_mat))
        self._intents_ready = True
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            np.savez(
                cache_file,
                ex_mat=self._ex_mat,
                ex_intents_json=np.array(json.dumps(ex_intents)),
                c_keys_json=np.array(json.dumps(c_keys)),
                c_mat=np.vstack(c_vecs).astype(np.float32),
            )
        except Exception:
            pass
        return True

    @property
    def ready(self) -> bool:
        return self._available

    def _embed_batch(self, texts: list[str]) -> np.ndarray:
        if not self._ensure_session():
            return np.zeros((len(texts), 384), dtype=np.float32)
        encs = self.tokenizer.encode_batch(texts)
        ids = np.array([e.ids for e in encs], dtype=np.int64)
        mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
        inputs = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in self._valid_inputs:
            inputs["token_type_ids"] = np.zeros_like(ids, dtype=np.int64)
        inputs = {k: v for k, v in inputs.items() if k in self._valid_inputs}
        out = self.session.run(None, inputs)[0]  # (B, T, D)
        m = mask[:, :, None].astype(np.float32)
        pooled = (out * m).sum(axis=1) / np.clip(m.sum(axis=1), 1e-9, None)
        norms = np.linalg.norm(pooled, axis=1, keepdims=True) + 1e-9
        return (pooled / norms).astype(np.float32)

    def route(self, text: str, threshold: float = 0.56):
        """Return (intent, score) or (None, best_score)."""
        s_clean = text.strip().lower()
        if not self._available or not s_clean or not self._ensure_intents():
            return None, 0.0
        v = self._embed_batch([s_clean])[0]
        sims = self._ex_mat @ v
        by_intent: dict[str, float] = {}
        for idx, intent in enumerate(self._ex_intents):
            sc = float(sims[idx])
            if sc > by_intent.get(intent, -1.0):
                by_intent[intent] = sc
        best_intent, best_score = None, 0.0
        for intent, ex_s in by_intent.items():
            c_s = float(np.dot(v, self.centroids[intent]))
            score = 0.7 * ex_s + 0.3 * c_s
            if score > best_score:
                best_intent, best_score = intent, score
        if best_score >= threshold:
            return best_intent, best_score
        return None, best_score
