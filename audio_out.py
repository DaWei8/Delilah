"""Cross-platform audio output commands for Delilah.

Every sound is played by a child process, so callers keep one simple interface everywhere
(Popen, write to stdin, poll, terminate, wait):

    play_file_cmd(path, volume)   a whole .wav file (voice clips, UI chimes, alarms)
    raw_pcm_cmd(rate, channels)   a pipe that plays raw signed 16-bit PCM written to its stdin

Linux keeps using PipeWire / PulseAudio (`pw-play`, `paplay`, `pw-cat`, `aplay`), exactly as before.
macOS plays files with the built-in `afplay`. Raw PCM streaming on macOS and Windows (and file playback
on Windows) runs this module as a small helper: `python audio_out.py --raw|--file ...`, which plays
through PortAudio via `sounddevice`.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

_HERE = Path(__file__).resolve()
IS_LINUX = sys.platform.startswith("linux")
IS_MAC = sys.platform == "darwin"


def _helper_python() -> str:
    """The interpreter for the helper. On Windows prefer pythonw.exe so no console window flashes up."""
    exe = sys.executable or "python3"
    if os.name == "nt":
        pyw = Path(exe).with_name("pythonw.exe")
        if pyw.exists():
            return str(pyw)
    return exe


def play_file_cmd(path, volume: float | None = None) -> list[str]:
    """Command that plays one audio file and exits when it has finished."""
    p = str(path)
    if IS_LINUX:
        if volume is not None and shutil.which("paplay"):
            return ["paplay", f"--volume={int(65536 * max(0.0, min(1.0, volume)))}", p]
        if shutil.which("pw-play"):
            return ["pw-play", p] if volume is None else ["pw-play", f"--volume={max(0.0, min(1.0, volume)):.3f}", p]
        if shutil.which("paplay"):
            return ["paplay", p]
        return ["aplay", "-q", p]
    if IS_MAC and shutil.which("afplay"):
        return ["afplay", p] if volume is None else ["afplay", "-v", f"{max(0.0, min(1.0, volume)):.3f}", p]
    cmd = [_helper_python(), str(_HERE), "--file", p]
    if volume is not None:
        cmd += ["--volume", f"{max(0.0, min(1.0, volume)):.3f}"]
    return cmd


def raw_pcm_cmd(rate: int, channels: int = 1) -> list[str]:
    """Command whose stdin plays raw s16le PCM at `rate` Hz; it drains and exits when stdin closes."""
    if IS_LINUX:
        if shutil.which("paplay"):
            # 120 ms at the sound server: enough to ride out a busy moment without running dry (which crackles)
            return ["paplay", "--raw", "--format=s16le", f"--rate={rate}", f"--channels={channels}",
                    "--latency-msec=120"]
        if shutil.which("pw-cat"):
            return ["pw-cat", "-p", "--format", "s16", "--rate", str(rate), "--channels", str(channels), "-"]
        return ["aplay", "-q", "-t", "raw", "-f", "S16_LE", "-c", str(channels), "-r", str(rate)]
    return [_helper_python(), "-u", str(_HERE), "--raw", "--rate", str(rate), "--channels", str(channels)]


# ------------------------------------------------------------------------------------------- helper
def _serve_raw(rate: int, channels: int) -> int:
    import sounddevice as sd
    frame = 2 * channels
    with sd.RawOutputStream(samplerate=rate, channels=channels, dtype="int16", latency=0.12) as stream:
        carry = b""
        fd = sys.stdin.fileno()
        while True:
            chunk = os.read(fd, 8192)
            if not chunk:
                break
            data = carry + chunk
            usable = len(data) - (len(data) % frame)
            carry = data[usable:]
            if usable:
                stream.write(data[:usable])
        stream.stop()                     # stop() lets the queued audio finish; abort() would cut it off
    return 0


def _serve_file(path: str, volume: float) -> int:
    import numpy as np
    import sounddevice as sd
    try:
        import soundfile as sf
        data, sr = sf.read(path, dtype="float32", always_2d=False)
    except Exception:
        import wave
        with wave.open(path, "rb") as wf:
            sr = wf.getframerate()
            ch = wf.getnchannels()
            raw = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
            data = raw.reshape(-1, ch) if ch > 1 else raw
    sd.play(np.asarray(data, dtype=np.float32) * float(volume), sr)
    sd.wait()
    return 0


def main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Delilah audio output helper")
    ap.add_argument("--raw", action="store_true", help="play raw s16le PCM from stdin")
    ap.add_argument("--rate", type=int, default=24000)
    ap.add_argument("--channels", type=int, default=1)
    ap.add_argument("--file", default="", help="play this audio file")
    ap.add_argument("--volume", type=float, default=1.0)
    a = ap.parse_args(argv)
    try:
        if a.raw:
            return _serve_raw(a.rate, a.channels)
        if a.file:
            return _serve_file(a.file, a.volume)
    except (KeyboardInterrupt, BrokenPipeError):
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
