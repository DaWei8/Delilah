"""WebRTC AEC3 echo cancelling for Delilah's mic (the canceller Chrome / Google Meet use).

Reads the raw microphone and what the speakers are playing (the sink's monitor), removes the
speaker sound from the mic with AEC3 + noise suppression, and delivers clean 16 kHz mono int16
blocks through the same callback signature as a sounddevice RawInputStream, so the Listener
can use it as a drop-in stream.

Cost: two `parec` readers and ~1.5% of one CPU core. Measured on this laptop with a YouTube
video playing: ~25 dB of the video removed (PipeWire's older built-in canceller: ~4-12 dB),
while the user's voice is kept within ~2 dB.
"""
from __future__ import annotations

import collections
import subprocess
import threading
import time

SR = 16000
FRAME = SR // 100          # AEC3 works on 10 ms frames
FRAME_BYTES = FRAME * 2


def available() -> bool:
    try:
        from livekit import rtc  # noqa: F401
        return True
    except Exception:
        return False


def _short(kind: str) -> list[str]:
    try:
        out = subprocess.check_output(["pactl", "list", "short", kind], text=True, timeout=3,
                                      stderr=subprocess.DEVNULL)
        return [ln.split("\t")[1] for ln in out.splitlines() if "\t" in ln]
    except Exception:
        return []


def _default(kind: str) -> str:
    try:
        return subprocess.check_output(["pactl", f"get-default-{kind}"], text=True, timeout=3,
                                       stderr=subprocess.DEVNULL).strip()
    except Exception:
        return ""


def pick_devices() -> tuple[str, str]:
    """(raw mic source, speaker monitor). Skips virtual/processed devices: the canceller needs
    the mic exactly as the hardware hears it and the sound exactly as the speakers play it."""
    virtual = ("easyeffects", "delilah", "echo", "noise", "rnnoise", "filter")
    src = _default("source")
    sources = [s for s in _short("sources") if not s.endswith(".monitor")]
    if not src or any(v in src.lower() for v in virtual) or src.endswith(".monitor"):
        src = next((s for s in sources if s.startswith("alsa_input") or s.startswith("bluez_input")),
                   sources[0] if sources else "")
    sink = _default("sink")
    sinks = _short("sinks")
    if not sink or any(v in sink.lower() for v in virtual):
        sink = next((s for s in sinks if s.startswith(("alsa_output", "bluez_output"))),
                    sinks[0] if sinks else "")
    return src, (sink + ".monitor") if sink else ""


def _parec(dev: str, name: str) -> subprocess.Popen:
    return subprocess.Popen(
        ["parec", "-d", dev, "--rate", str(SR), "--channels", "1", "--format", "s16le",
         "--raw", "--latency-msec", "40", "--client-name", name, "--stream-name", name],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)


class Aec3Stream:
    """Drop-in for sounddevice.RawInputStream(callback=cb, blocksize=block, dtype=int16, mono).
    On Linux uses PipeWire + LiveKit WebRTC AEC3; on Windows uses sounddevice WASAPI mic + optional
    pyaudiowpatch WASAPI speaker loopback for remote call audio."""

    def __init__(self, callback, blocksize: int = 512, noise_suppression: bool = True, ref_callback=None):
        import sys as _sys
        self._cb = callback
        self._ref_cb = ref_callback
        self._blocksize = blocksize
        self._block_bytes = blocksize * 2
        self._win_stream = None
        self._procs: list[subprocess.Popen] = []
        self._stop = threading.Event()
        self.active = False
        self.cpu = 0.0          # share of one core spent in AEC3, smoothed
        if _sys.platform in ("win32", "darwin"):
            self.mic_dev, self.ref_dev = "default", ("wasapi-loopback" if _sys.platform == "win32" else "coreaudio-loopback")
            self._rtc = None
            self._apm = None
            self._ref = collections.deque(maxlen=50)
            self._lock = threading.Lock()
            return
        from livekit import rtc
        self._rtc = rtc
        self._apm = rtc.AudioProcessingModule(echo_cancellation=True, noise_suppression=noise_suppression,
                                              high_pass_filter=True, auto_gain_control=False)
        self.mic_dev, self.ref_dev = pick_devices()
        if not self.mic_dev or not self.ref_dev:
            raise RuntimeError("no microphone or speaker found")
        self._ref = collections.deque(maxlen=50)   # up to 500 ms of speaker frames
        self._lock = threading.Lock()

    def _win_loopback_loop(self):
        """Capture Windows system speaker output via WASAPI loopback (pyaudiowpatch) -> 16 kHz mono int16."""
        if self._ref_cb is None:
            return
        try:
            import numpy as np
            import pyaudiowpatch as pyaudio
        except Exception:
            return
        pa = None
        stream = None
        try:
            pa = pyaudio.PyAudio()
            wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
            default_spk = pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
            loopback = default_spk
            if not loopback.get("isLoopbackDevice"):
                for dev in pa.get_loopback_device_info_generator():
                    if default_spk["name"] in dev["name"]:
                        loopback = dev
                        break
            sr_in = int(loopback["defaultSampleRate"])
            ch_in = max(1, int(loopback["maxInputChannels"]))
            chunk_in = max(320, int(sr_in * 0.02))
            stream = pa.open(
                format=pyaudio.paInt16, channels=ch_in, rate=sr_in,
                input=True, frames_per_buffer=chunk_in, input_device_index=loopback["index"],
            )
            while not self._stop.is_set():
                raw = stream.read(chunk_in, exception_on_overflow=False)
                arr = np.frombuffer(raw, dtype=np.int16)
                if ch_in > 1:
                    arr = arr.reshape(-1, ch_in).mean(axis=1).astype(np.int16)
                if sr_in != SR and arr.size > 0:
                    n_out = max(1, int(round(arr.size * SR / sr_in)))
                    idx = np.linspace(0, arr.size - 1, n_out)
                    arr = np.interp(idx, np.arange(arr.size), arr.astype(np.float32)).astype(np.int16)
                self._ref_cb(arr.tobytes())
        except Exception as e:
            print(f"[aec3] Windows WASAPI loopback skipped: {e}", flush=True)
        finally:
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
            if pa is not None:
                try:
                    pa.terminate()
                except Exception:
                    pass

    def _mac_loopback_loop(self):
        """Optional macOS speaker loopback capture via BlackHole virtual audio device (if installed)."""
        if self._ref_cb is None:
            return
        try:
            import sounddevice as sd
            devs = sd.query_devices()
            bh_idx = next(
                (i for i, d in enumerate(devs) if "blackhole" in str(d.get("name", "")).lower() and d.get("max_input_channels", 0) > 0),
                None,
            )
            if bh_idx is None:
                return
            def _ref_cb_sd(indata, _frames, _time_info, _status):
                if not self._stop.is_set():
                    self._ref_cb(bytes(indata))
            with sd.RawInputStream(samplerate=SR, channels=1, dtype="int16",
                                   blocksize=self._blocksize, device=bh_idx, callback=_ref_cb_sd):
                while not self._stop.is_set():
                    self._stop.wait(0.2)
        except Exception as e:
            print(f"[aec3] macOS BlackHole loopback skipped: {e}", flush=True)

    # -- sounddevice-like API
    def start(self):
        import sys as _sys
        if _sys.platform in ("win32", "darwin"):
            import sounddevice as sd
            def _sd_cb(indata, frames, time_info, status):
                if not self._stop.is_set():
                    self._cb(bytes(indata), frames, time_info, status)
            self._win_stream = sd.RawInputStream(
                samplerate=SR, channels=1, dtype="int16",
                blocksize=self._blocksize, callback=_sd_cb,
            )
            self._win_stream.start()
            self.active = True
            if self._ref_cb is not None:
                fn = self._win_loopback_loop if _sys.platform == "win32" else self._mac_loopback_loop
                threading.Thread(target=fn, daemon=True, name="os-loopback-ref").start()
            return
        self._procs = [_parec(self.mic_dev, "Delilah mic (AEC3)"), _parec(self.ref_dev, "Delilah speaker ref")]
        self.active = True
        threading.Thread(target=self._ref_loop, daemon=True, name="aec3-ref").start()
        threading.Thread(target=self._mic_loop, daemon=True, name="aec3-mic").start()

    def stop(self):
        self._stop.set()
        self.active = False
        if self._win_stream is not None:
            try:
                self._win_stream.stop()
            except Exception:
                pass
        for p in self._procs:
            try:
                p.terminate()
            except Exception:
                pass

    def close(self):
        if self._win_stream is not None:
            try:
                self._win_stream.close()
            except Exception:
                pass
            self._win_stream = None
        for p in self._procs:
            try:
                p.wait(timeout=1)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        self._procs = []

    # -- workers
    @staticmethod
    def _read_exact(f, n: int) -> bytes | None:
        buf = b""
        while len(buf) < n:
            chunk = f.read(n - len(buf))
            if not chunk:
                return None
            buf += chunk
        return buf

    def _ref_loop(self):
        import array
        f = self._procs[1].stdout
        chunk_bytes = FRAME_BYTES * 4  # 40 ms batched read (cuts Python wakeups 4x)
        while not self._stop.is_set():
            raw = self._read_exact(f, chunk_bytes)
            if raw is None:
                break
            samples = array.array("h")
            samples.frombytes(raw)
            loud = any(s > 16 or s < -16 for s in samples)
            if loud:
                self._ref_hot_until = time.monotonic() + 1.5
            for off in range(0, chunk_bytes, FRAME_BYTES):
                self._ref.append(raw[off:off + FRAME_BYTES])
        self.active = False

    def _mic_loop(self):
        rtc, f = self._rtc, self._procs[0].stdout
        self._ref_hot_until = 0.0
        out = bytearray()
        t_win, cpu_win = time.time(), 0.0
        chunk_bytes = FRAME_BYTES * 4  # 40 ms batched read
        while not self._stop.is_set():
            raw = self._read_exact(f, chunk_bytes)
            if raw is None:
                break
            if time.monotonic() > self._ref_hot_until:
                # Speakers are completely silent: zero echo exists -> bypass WebRTC AEC3 DSP (0% DSP CPU)
                self._ref.clear()
                out += raw
            else:
                t0 = time.process_time()
                for off in range(0, chunk_bytes, FRAME_BYTES):
                    fr = raw[off:off + FRAME_BYTES]
                    if self._ref:
                        self._apm.process_reverse_stream(rtc.AudioFrame(self._ref.popleft(), SR, 1, FRAME))
                    mf = rtc.AudioFrame(fr, SR, 1, FRAME)
                    self._apm.process_stream(mf)
                    out += bytes(mf.data)
                while self._ref:
                    self._apm.process_reverse_stream(rtc.AudioFrame(self._ref.popleft(), SR, 1, FRAME))
                cpu_win += time.process_time() - t0
            while len(out) >= self._block_bytes:
                blk = bytes(out[:self._block_bytes])
                del out[:self._block_bytes]
                try:
                    self._cb(blk, self._block_bytes // 2, None, None)
                except Exception:
                    pass
            if time.time() - t_win >= 10:
                self.cpu = cpu_win / (time.time() - t_win)
                t_win, cpu_win = time.time(), 0.0
        self.active = False
