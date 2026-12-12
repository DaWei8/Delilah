"""Out-of-process Pocket-TTS streaming worker & auto-reaping proxy.

Keeps PyTorch (~650 MB RSS + libtorch thread pools) completely out of assistant.py!
- Spawns lazily only when uncached speech needs synthesis.
- Streams float32 PCM chunks in real time over a dedicated binary pipe (--out-fd) so TTFA stays ~250-400 ms.
- Auto-terminates after idle_ttl() (8s-75s based on Linux PSI / MemAvailable), returning 100% of RAM to the OS.
"""
from __future__ import annotations

import argparse
import ctypes
import gc
import json
import os
import signal
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np


class _ArrayTensor:
    """Lightweight tensor-compatible wrapper so voice.py's `.detach().cpu().numpy()` works unchanged."""
    __slots__ = ("_arr",)

    def __init__(self, arr: np.ndarray):
        self._arr = arr

    def detach(self):
        return self

    def cpu(self):
        return self

    def numpy(self) -> np.ndarray:
        return self._arr


def _read_exact(f, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = f.read(n - len(buf))
        if not chunk:
            raise EOFError("tts worker pipe closed")
        buf.extend(chunk)
    return bytes(buf)


class PocketTTSProxy:
    """Drop-in replacement for pocket_tts.TTSModel running in an auto-reaping child process."""

    def __init__(self):
        self.sample_rate = 24000
        self._proc: subprocess.Popen | None = None
        self._r_file = None
        self._io_lock = threading.Lock()
        self._last_used = 0.0
        self._reaper_started = False

    def _start_reaper_once(self):
        if self._reaper_started:
            return
        self._reaper_started = True
        threading.Thread(target=self._reaper_loop, daemon=True, name="tts-worker-reaper").start()

    def _reaper_loop(self):
        import mem_governor
        while True:
            time.sleep(15.0)
            if self._proc is None:
                continue
            ttl = mem_governor.idle_ttl(600.0)
            if (time.time() - self._last_used) > ttl and self._io_lock.acquire(blocking=False):
                try:
                    if self._proc is not None and (time.time() - self._last_used) > ttl:
                        self._kill_locked()
                finally:
                    self._io_lock.release()

    def _kill_locked(self):
        proc, rf = self._proc, self._r_file
        self._proc, self._r_file = None, None
        if rf is not None:
            try:
                rf.close()
            except Exception:
                pass
        if proc is not None:
            try:
                proc.kill()
                proc.wait(timeout=1.5)
            except Exception:
                pass

    def warm_async(self):
        """Pre-spawn TTS worker in background on wake so synthesis starts in ~150 ms."""
        if self._proc is not None and self._proc.poll() is None:
            self._last_used = time.time()
            return

        def _bg():
            if not self._io_lock.acquire(timeout=0.05):
                return
            try:
                self._ensure_locked()
            except Exception:
                pass
            finally:
                self._io_lock.release()

        threading.Thread(target=_bg, daemon=True, name="tts-prewarm").start()

    def _ensure_locked(self):
        if self._proc is not None and self._proc.poll() is None and self._r_file is not None:
            self._last_used = time.time()
            return
        self._kill_locked()
        r_fd, w_fd = os.pipe()
        try:
            import config
            env = dict(os.environ)
            env["OMP_NUM_THREADS"] = "1"
            env["MKL_NUM_THREADS"] = "1"
            env["OPENBLAS_NUM_THREADS"] = "1"
            env["OMP_WAIT_POLICY"] = "PASSIVE"
            env["GOMP_SPINCOUNT"] = "0"
            env["DELILAH_POCKET_VOICE"] = config.pocket_voice()
            proc = subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), "--serve", "--out-fd", str(w_fd)],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                pass_fds=(w_fd,),
                env=env,
            )
        except Exception:
            os.close(r_fd)
            os.close(w_fd)
            raise
        os.close(w_fd)
        rf = os.fdopen(r_fd, "rb", buffering=0)
        hdr = _read_exact(rf, 4)
        (sr,) = struct.unpack("<i", hdr)
        if sr <= 0:
            rf.close()
            proc.kill()
            raise RuntimeError("tts_worker failed to load model")
        self.sample_rate = int(sr)
        self._proc = proc
        self._r_file = rf
        self._last_used = time.time()
        self._start_reaper_once()

    def get_state_for_audio_prompt(self, voice_spec: str, truncate: bool = True) -> str:
        """Voice state is cached inside the worker subprocess keyed by voice_spec string."""
        return str(voice_spec)

    def generate_audio(self, state_or_voice: str, text: str) -> _ArrayTensor:
        chunks = [c.numpy() for c in self.generate_audio_stream(state_or_voice, text, max_tokens=220)]
        arr = np.concatenate(chunks) if chunks else np.zeros(1, dtype=np.float32)
        return _ArrayTensor(arr)

    def generate_audio_stream(self, state_or_voice: str, clause: str, max_tokens: int = 180,
                              copy_state: bool = True, stop: threading.Event | None = None):
        req = json.dumps({
            "voice": str(state_or_voice),
            "text": str(clause),
            "max_tokens": int(max_tokens),
        }).encode("utf-8")
        with self._io_lock:
            self._ensure_locked()
            proc, rf = self._proc, self._r_file
            assert proc is not None and proc.stdin is not None and rf is not None
            try:
                proc.stdin.write(struct.pack("<I", len(req)) + req)
                proc.stdin.flush()
                sent_abort = False
                while True:
                    if stop is not None and stop.is_set() and not sent_abort:
                        # Non-destructive barge-in: abort active stream via SIGUSR1 on POSIX, terminate on Windows
                        sent_abort = True
                        sig_abort = getattr(signal, "SIGUSR1", None)
                        if sig_abort is not None:
                            try:
                                os.kill(proc.pid, sig_abort)
                            except OSError:
                                self._kill_locked()
                                return
                        else:
                            self._kill_locked()
                            return
                    hdr = _read_exact(rf, 4)
                    (nbytes,) = struct.unpack("<i", hdr)
                    if nbytes == 0:
                        self._last_used = time.time()
                        return
                    if nbytes < 0:
                        raise RuntimeError("tts_worker generation error")
                    raw = _read_exact(rf, nbytes)
                    self._last_used = time.time()
                    if sent_abort:
                        continue
                    arr = np.frombuffer(raw, dtype=np.float32).copy()
                    yield _ArrayTensor(arr)
            except Exception:
                self._kill_locked()
                raise


def _trim_worker_heap():
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass


def _serve_main(out_fd: int):
    out = os.fdopen(out_fd, "wb", buffering=0)
    abort_flag = {"set": False}

    def _on_sigusr1(_signum, _frame):
        abort_flag["set"] = True

    if hasattr(signal, "SIGUSR1"):
        signal.signal(signal.SIGUSR1, _on_sigusr1)
    states: dict[str, object] = {}
    try:
        import cpu_governor
        cpu_governor.configure_env(threads=2)
        cpu_governor.lower_priority(3)
        import torch
        torch.set_num_threads(2)
        try:
            torch.set_flush_denormal(True)
        except Exception:
            pass
        try:
            torch.set_num_interop_threads(1)
        except RuntimeError:
            pass
        from pocket_tts import TTSModel
        model = TTSModel.load_model()
        model._TOKENS_PER_SECOND_ESTIMATE = 2.0
        model._GEN_SECONDS_PADDING = 3.0
        def_voice = os.environ.get("DELILAH_POCKET_VOICE", "").strip()
        if def_voice:
            try:
                states[def_voice] = model.get_state_for_audio_prompt(def_voice, truncate=True)
            except Exception:
                pass
        try:
            import emotion_voice
            vname = os.environ.get("DELILAH_VOICE_NAME", "delilah").strip()
            for _emo, clip_path in emotion_voice.list_installed_emotion_clips(vname).items():
                if clip_path not in states:
                    try:
                        states[clip_path] = model.get_state_for_audio_prompt(clip_path, truncate=True)
                    except Exception:
                        pass
        except Exception:
            pass
        _trim_worker_heap()
        sr = int(model.sample_rate)
        out.write(struct.pack("<i", sr))
    except Exception:
        try:
            out.write(struct.pack("<i", -1))
        except Exception:
            pass
        os._exit(1)

    stdin = sys.stdin.buffer
    while True:
        try:
            hdr = stdin.read(4)
            if not hdr or len(hdr) < 4:
                break
            (rlen,) = struct.unpack("<I", hdr)
            payload = stdin.read(rlen)
            if len(payload) < rlen:
                break
            abort_flag["set"] = False
            req = json.loads(payload.decode("utf-8"))
            vspec = str(req.get("voice") or "alba")
            txt = str(req.get("text") or "")
            max_toks = int(req.get("max_tokens") or 180)
            if vspec not in states:
                states[vspec] = model.get_state_for_audio_prompt(vspec, truncate=True)
            st = states[vspec]
            cpu_governor.reset_throttle_window()
            with torch.no_grad():
                for chunk_tensor in model.generate_audio_stream(st, txt, max_tokens=max_toks, copy_state=True):
                    if abort_flag["set"]:
                        break
                    arr = chunk_tensor.detach().cpu().numpy().reshape(-1).astype(np.float32, copy=False)
                    if arr.size == 0:
                        continue
                    raw = arr.tobytes()
                    out.write(struct.pack("<i", len(raw)) + raw)
                    cpu_governor.throttle()
            out.write(struct.pack("<i", 0))
        except Exception:
            try:
                out.write(struct.pack("<i", -1))
            except Exception:
                break


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--out-fd", type=int, default=-1)
    args = ap.parse_args()
    if args.serve and args.out_fd >= 0:
        _serve_main(args.out_fd)
