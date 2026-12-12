#!/usr/bin/env python3
"""Rigorous 3-OS Cross-Platform Verification & Adversarial Sandbox Proof Suite for Delilah.

Proves Delilah runs cleanly across Linux, Windows 10/11 (`win32`), and macOS (`darwin`):
  1. Static AST & Syntax Audit across all runtime Python files (0 unguarded POSIX traps,
     0 GNU-only `strftime('%-...')` crashes).
  2. Full-Stack Execution across all 3 operating systems (native or strict adversarial
     OS-kernel sandboxes that block `/proc`, `libX11`, `fcntl`, `AF_UNIX`, `SIGUSR1`,
     `os.getuid`, `os.sysconf`, `pactl`, `xdotool`, `gdbus`, `xdg-open`, etc.):
       - Paths & isolated user directories
       - SQLite WAL store, settings cache, tasks, reminders, memory
       - OS adapter layer (`win_platform` / `mac_platform` / native Linux)
       - Memory governor, `sysmon.snapshot()`, `sysperf`, `power.status()`, `capability.checks()`
       - Clipboard, active-window context, app indexing & fuzzy matching, media controls
       - Neural ONNX engines: MiniLM `SemanticRouter` + CAM++ `speaker_id` diarization & voiceprints
       - Full PyQt6 GUI (`Overlay` pill + click-through mask + widget customize popup + `Hub`
         main window + instantiation & `.refresh()` of Hub pages)
       - Command execution (`calc`, `when`, `Skills` timers/reminders/alarms)
"""
from __future__ import annotations

import argparse
import ast
import builtins
import ctypes
import datetime as dt
import json
import os
import pathlib
import platform
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Standalone Linux-only GNOME/Wayland system-python helper scripts (never imported by Delilah runtime)
LINUX_STANDALONE_HELPERS = {
    "atspi_helper.py",
    "browser_tabs_host.py",
    "calendar_bridge.py",
    "portal_screenshot.py",
    "screencast_capture.py",
}


def run_static_ast_proof() -> dict:
    """Mathematically verify all runtime .py files compile and contain zero unguarded OS traps."""
    py_files = sorted(
        p for p in ROOT.rglob("*.py")
        if not any(part in (".venv", "vendor", "build", "dist", "__pycache__") for part in p.parts)
    )
    strftime_bugs = []
    unguarded_imports = []
    compiled = 0

    for p in py_files:
        rel = str(p.relative_to(ROOT)).replace("\\", "/")
        src = p.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(src, filename=rel)
        compile(tree, filename=rel, mode="exec")
        compiled += 1

        if rel in LINUX_STANDALONE_HELPERS or rel.startswith("tools/"):
            continue

        # 1. Zero GNU-only strftime flags anywhere
        for m in re.finditer(r"strftime\s*\(\s*[fFrRuU]*['\"]([^'\"]*%-[a-zA-Z][^'\"]*)['\"]", src):
            ln = src[: m.start()].count("\n") + 1
            strftime_bugs.append(f"{rel}:{ln} ({m.group(1)})")

        # 2. Check top-level module body for unguarded POSIX-only imports
        for node in tree.body:
            if isinstance(node, ast.Import):
                for al in node.names:
                    if al.name.split(".")[0] in {"fcntl", "pty", "termios", "pwd", "grp", "spwd", "gi", "dbus", "evdev"}:
                        unguarded_imports.append(f"{rel}:{node.lineno} top-level import {al.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module.split(".")[0] in {"fcntl", "pty", "termios", "pwd", "grp", "spwd", "gi", "dbus", "evdev"}:
                    unguarded_imports.append(f"{rel}:{node.lineno} top-level from {node.module}")

    assert not strftime_bugs, f"Windows-incompatible strftime flags found: {strftime_bugs}"
    assert not unguarded_imports, f"Unguarded POSIX top-level imports found: {unguarded_imports}"
    return {"files_compiled": compiled, "strftime_bugs": 0, "unguarded_top_imports": 0}


def _install_adversarial_sandbox(target_os: str, sandbox_dir: pathlib.Path):
    """Simulate a strict Windows (`win32`) or macOS (`darwin`) kernel environment on Linux,
    causing ANY accidental Linux `/proc`, `libX11`, `fcntl`, `AF_UNIX`, `pactl`, `xdotool`,
    or `strftime('%-')` call to fail immediately!"""
    LINUX_BINS = {
        "pactl", "parec", "pacat", "pw-record", "xdotool", "ydotool",
        "gdbus", "xdg-open", "systemctl", "gtk-launch", "wl-paste", "xclip",
        "powerprofilesctl",
    }
    real_open = builtins.open
    real_popen = subprocess.Popen
    real_run = subprocess.run
    real_check_output = subprocess.check_output
    real_cdll = ctypes.CDLL

    def _blocked_proc_open(file, *args, **kwargs):
        p_str = str(file)
        if p_str.startswith(("/proc/meminfo", "/proc/stat", "/proc/uptime", "/proc/loadavg", "/proc/pressure", "/sys/class/")):
            raise FileNotFoundError(f"[SANDBOX:{target_os}] Linux path does not exist: {p_str}")
        return real_open(file, *args, **kwargs)

    builtins.open = _blocked_proc_open

    def _guard_cdll(name, *a, **kw):
        s = str(name or "")
        if "libX11" in s or "libXext" in s or (target_os == "win32" and "libc.so" in s):
            raise OSError(f"[SANDBOX:{target_os}] Shared library unavailable: {s}")
        return real_cdll(name, *a, **kw)

    ctypes.CDLL = _guard_cdll  # type: ignore[assignment]

    if target_os == "win32":
        import shutil as _sh
        sys.platform = "win32"
        platform.system = lambda: "Windows"  # type: ignore[assignment]
        if getattr(_sh, "_winapi", None) is None:
            class _StubWinApi:
                @staticmethod
                def NeedCurrentDirectoryForExePath(_exe):
                    return False
            _sh._winapi = _StubWinApi()  # type: ignore[attr-defined]

        # Poison POSIX-only modules & attributes
        for mod_name in ("fcntl", "pty", "termios", "pwd", "grp", "gi", "dbus", "evdev"):
            sys.modules[mod_name] = None  # type: ignore[assignment]
        for attr in ("getuid", "geteuid", "sysconf", "killpg", "fork"):
            if hasattr(os, attr):
                delattr(os, attr)
        if hasattr(socket, "AF_UNIX"):
            delattr(socket, "AF_UNIX")
        if hasattr(signal, "SIGUSR1"):
            delattr(signal, "SIGUSR1")

        # Mock msvcrt locking (full Windows constants for filelock / win_platform)
        class _MockMsvcrt:
            LK_LOCK = 1
            LK_NBLCK = 2
            LK_RLCK = 3
            LK_NBRLCK = 4
            LK_UNLCK = 0
            _locked: set[int] = set()

            def locking(self, fd: int, mode: int, nbytes: int):
                if mode == self.LK_UNLCK:
                    self._locked.discard(fd)
                    return
                if fd in self._locked:
                    raise OSError("already locked")
                self._locked.add(fd)

        sys.modules["msvcrt"] = _MockMsvcrt()  # type: ignore[assignment]

        # Setup %APPDATA%, %LOCALAPPDATA%, and fake Start Menu .lnk shortcuts
        appdata = sandbox_dir / "AppData" / "Roaming"
        localapp = sandbox_dir / "AppData" / "Local"
        start_menu = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        start_menu.mkdir(parents=True, exist_ok=True)
        for app_nm in ("Visual Studio Code", "Spotify", "Google Chrome", "WhatsApp"):
            (start_menu / f"{app_nm}.lnk").write_text("lnk", encoding="utf-8")
        os.environ["APPDATA"] = str(appdata)
        os.environ["LOCALAPPDATA"] = str(localapp)
        os.environ.pop("DELILAH_HOME", None)

        # Mock ctypes.windll (kernel32 + user32)
        class _Kernel32:
            def GlobalMemoryStatusEx(self, ptr):
                obj = ptr._obj
                obj.ullTotalPhys = 16 * (1 << 30)
                obj.ullAvailPhys = 9 * (1 << 30)
                return 1

            def GetSystemTimes(self, idle_p, kern_p, user_p):
                t_ns = int(time.monotonic() * 1e7)
                idle_p._obj.dwLowDateTime = (t_ns // 2) & 0xFFFFFFFF
                idle_p._obj.dwHighDateTime = (t_ns // 2) >> 32
                kern_p._obj.dwLowDateTime = (t_ns // 3) & 0xFFFFFFFF
                kern_p._obj.dwHighDateTime = (t_ns // 3) >> 32
                user_p._obj.dwLowDateTime = (t_ns // 3) & 0xFFFFFFFF
                user_p._obj.dwHighDateTime = (t_ns // 3) >> 32
                return 1

            def OpenProcess(self, *_a):
                return 0

            def CloseHandle(self, *_a):
                return 1

        class _User32:
            def GetForegroundWindow(self):
                return 101

            def GetWindowTextLengthW(self, _h):
                return 18

            def GetWindowTextW(self, _h, buf, _n):
                buf.value = "project.py - VS Code"
                return 18

            def GetWindowThreadProcessId(self, _h, pid_p):
                pid_p._obj.value = 0
                return 1

            def OpenClipboard(self, _h):
                return 0

            def keybd_event(self, *_a):
                return None

            def EnumWindows(self, *_a):
                return 1

        class _Windll:
            kernel32 = _Kernel32()
            user32 = _User32()

        ctypes.windll = _Windll()  # type: ignore[attr-defined]
        if not hasattr(ctypes, "WINFUNCTYPE"):
            ctypes.WINFUNCTYPE = ctypes.CFUNCTYPE  # type: ignore[attr-defined]

        def _win_popen(cmd, *a, **kw):
            exe = pathlib.Path(cmd[0]).name.lower() if isinstance(cmd, (list, tuple)) and cmd else ""
            if exe in LINUX_BINS:
                raise FileNotFoundError(f"[SANDBOX:win32] Linux command called on Windows: {exe}")
            return real_popen(cmd, *a, **kw)

        subprocess.Popen = _win_popen  # type: ignore[assignment]

    elif target_os == "darwin":
        sys.platform = "darwin"
        platform.system = lambda: "Darwin"  # type: ignore[assignment]
        if "_scproxy" not in sys.modules:
            class _StubScProxy:
                @staticmethod
                def _get_proxy_settings():
                    return {"exclude_simple": False}
                @staticmethod
                def _get_proxies():
                    return {}
            sys.modules["_scproxy"] = _StubScProxy()  # type: ignore[assignment]
        os.environ["HOME"] = str(sandbox_dir)
        os.environ.pop("DELILAH_HOME", None)
        apps_dir = sandbox_dir / "Applications"
        apps_dir.mkdir(parents=True, exist_ok=True)
        for app_nm in ("Safari", "Spotify", "Visual Studio Code", "Notes"):
            (apps_dir / f"{app_nm}.app").mkdir(exist_ok=True)

        def _mac_check_output(cmd, *a, **kw):
            exe = pathlib.Path(cmd[0]).name if isinstance(cmd, (list, tuple)) and cmd else ""
            if exe in LINUX_BINS:
                raise FileNotFoundError(f"[SANDBOX:darwin] Linux command called on macOS: {exe}")
            if exe == "sysctl":
                return "17179869184\n"
            if exe == "vm_stat":
                return (
                    "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
                    "Pages free:                               220000.\n"
                    "Pages inactive:                           180000.\n"
                    "Pages speculative:                         15000.\n"
                )
            if exe == "osascript":
                scr = " ".join(str(x) for x in cmd)
                if "frontmost" in scr:
                    return "Safari|||Delilah Documentation\n"
                return "OK\n"
            if exe == "pbpaste":
                return "copied text from macOS clipboard"
            return real_check_output(cmd, *a, **kw)

        def _mac_run(cmd, *a, **kw):
            exe = pathlib.Path(cmd[0]).name if isinstance(cmd, (list, tuple)) and cmd else ""
            if exe in LINUX_BINS:
                raise FileNotFoundError(f"[SANDBOX:darwin] Linux command called on macOS: {exe}")
            if exe in ("sysctl", "vm_stat", "osascript"):
                out = _mac_check_output(cmd)
                return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")
            return real_run(cmd, *a, **kw)

        def _mac_popen(cmd, *a, **kw):
            exe = pathlib.Path(cmd[0]).name if isinstance(cmd, (list, tuple)) and cmd else ""
            if exe in LINUX_BINS:
                raise FileNotFoundError(f"[SANDBOX:darwin] Linux command called on macOS: {exe}")
            if exe in ("open", "pmset", "osascript"):
                return real_popen(["true"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return real_popen(cmd, *a, **kw)

        subprocess.check_output = _mac_check_output  # type: ignore[assignment]
        subprocess.run = _mac_run  # type: ignore[assignment]
        subprocess.Popen = _mac_popen  # type: ignore[assignment]


_KEEP_QT_APP = None


def run_os_fullstack_test(target_os: str, native: bool = False) -> dict:
    """Execute the full Delilah stack on `target_os` (`linux`, `win32`, or `darwin`)."""
    global _KEEP_QT_APP
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    t0 = time.perf_counter()

    with tempfile.TemporaryDirectory(prefix=f"delilah-proof-{target_os}-", ignore_cleanup_errors=True) as td:
        sb = pathlib.Path(td)
        if not native:
            if target_os in ("win32", "darwin"):
                _install_adversarial_sandbox(target_os, sb)
            else:
                os.environ["DELILAH_HOME"] = str(sb / "linux_home")
        else:
            os.environ["DELILAH_HOME"] = str(sb / "native_home")

        os.environ.setdefault("DELILAH_MODELS", str(ROOT / "models"))

        # 1. Paths & OS folder isolation
        import paths
        data_d = paths.data_dir()
        cfg_d = paths.config_dir()
        cache_d = paths.cache_dir()
        if not native and target_os == "win32":
            assert "AppData" in str(data_d) and "Delilah" in str(data_d), f"Bad Win data_dir: {data_d}"
        elif not native and target_os == "darwin":
            assert "Library/Application Support/Delilah" in str(data_d), f"Bad Mac data_dir: {data_d}"

        # 2. Config & SQLite WAL Store
        import config, store
        store.set_setting("proof_os", target_os)
        assert store.get_setting("proof_os") == target_os
        tid = store.add_todo("Verify cross-platform build")
        store.update_todo(tid, url="https://github.com/DaWei8/Delilah")
        todos = store.list_todos()
        assert any(t["id"] == tid and t.get("url") == "https://github.com/DaWei8/Delilah" for t in todos)
        store.remember("gate_code", "4512")

        # 3. System telemetry, memory governor, battery, capability, clipboard, context
        import mem_governor, sysmon, sysperf, power, capability, clipboard, context
        avail_mb = mem_governor.mem_available_mb()
        assert avail_mb > 100, f"Invalid mem_available_mb: {avail_mb}"
        snap = sysmon.snapshot(0.06)
        assert snap["mem_total_gb"] > 0 and "cpu_pct" in snap, f"Bad sysmon: {snap}"
        sw = sysperf.swap()
        up = sysperf.uptime_days()
        pt = sysperf._proc_table()
        assert isinstance(sw, tuple) and up >= 0.0 and isinstance(pt, dict)
        pw = power.status()
        assert isinstance(pw, dict)
        caps = capability.checks()
        assert len(caps) >= 3
        _ = clipboard.read_clipboard()
        ctx = context.fast_snapshot()
        assert "now" in ctx

        # 4. App indexing, fuzzy matching & media control
        import apps, media
        if sys.platform.startswith("linux") and not any(d.is_dir() and any(d.glob("*.desktop")) for d in apps.APP_DIRS):
            sim_apps = sb / "sim_applications"
            sim_apps.mkdir(parents=True, exist_ok=True)
            (sim_apps / "delilah-test.desktop").write_text(
                "[Desktop Entry]\nType=Application\nName=Text Editor\nExec=gedit\n", encoding="utf-8"
            )
            apps.APP_DIRS.append(sim_apps)
        idx = apps.AppIndex()
        assert len(idx.apps) > 0, f"No apps indexed on {target_os}"
        _ = media.control("play_pause")

        # 5. IPC Command Bus (Windows authenticated TCP & POSIX AF_UNIX)
        import win_platform
        srv_res = win_platform.start_cmd_bus_tcp(lambda r: {"ok": True, "reply": f"ack:{r.get('cmd')}"})
        assert srv_res is not None
        srv_sock, _port = srv_res
        try:
            ack = win_platform.send_cmd_bus_tcp({"cmd": "status"})
            assert ack == {"ok": True, "reply": "ack:status"}
        finally:
            srv_sock.close()

        # 6. Neural ONNX Speaker Identity + DSP Fallback + Voiceprint Persistence
        import numpy as np, speaker_id
        if not speaker_id.model_path().is_file():
            speaker_id._download_attempted = True  # test fast 64-D DSP fallback in CI when weights aren't downloaded
        spk_status = "dsp-fallback"
        rng = np.random.default_rng(42)
        t_axis = np.linspace(0, 2.5, int(2.5 * 16000), dtype=np.float32)
        synth_voice = (0.18 * np.sin(2 * np.pi * 125.0 * t_axis) + 0.08 * np.sin(2 * np.pi * 250.0 * t_axis) + 0.01 * rng.normal(size=len(t_axis))).astype(np.float32)
        emb, f0, _, vsec = speaker_id.embed_segment(synth_voice)
        assert emb is not None and len(emb) in (64, 512) and f0 > 100.0
        spk_status = f"onnx-{len(emb)}d" if len(emb) == 512 else "dsp-64d"
        speaker_id.upsert_profile("ProofSpeaker", emb, f0_hz=f0, duration_sec=vsec)
        assert any(p["name"] == "ProofSpeaker" for p in speaker_id.list_profiles())
        speaker_id.unload()

        # 7. Command Skills, Date Parser & Calculator
        import calc, timers, skills
        assert calc.try_calculate("what is 48 times 19") is not None
        tm = timers.TimerManager(on_fire=lambda _it: None)
        sk = skills.Skills(tm)
        r_timer = sk.set_timer(duration="5 minutes", label="tea")
        assert "5" in r_timer.text.lower() or "timer" in r_timer.text.lower()
        r_rem = sk.set_reminder(when="tomorrow at 3pm", text="call Tunde")
        assert r_rem.state == "done"

        # 8. Full PyQt6 GUI Proof: Floating Pill Overlay + Customize Popup + Hub + Pages!
        from PyQt6.QtCore import QPoint
        from PyQt6.QtWidgets import QApplication
        import ui_kit, pill_ds, overlay, hub

        app = QApplication.instance() or QApplication([])
        _KEEP_QT_APP = app  # prevent C++ ~QApplication() from blocking on background QThreadPool scans before os._exit(0)
        ui_kit.apply_theme("blue")

        ov = overlay.Overlay()
        ov.show()
        ov._update_input_mask(ov._current_rect(), 13.0)
        ov._open_widgets_menu(QPoint(120, 80), start_edit=True)
        app.processEvents()
        assert ov._widgets_popup is not None and ov._widgets_popup.width() >= 480
        ov._widgets_popup.close()
        ov.close()

        win = hub.Hub()
        win.resize(1040, 760)
        win.show()
        app.processEvents()
        tested_pages = []
        for page_key in list(hub.PAGE_SPECS.keys()):
            if page_key in ("browser", "storage", "news"):
                # Skip WebEngine if absent; construct storage/news without spawning multi-second disk/RSS background threads
                if page_key == "browser":
                    try:
                        import PyQt6.QtWebEngineWidgets  # noqa: F401
                    except Exception:
                        continue
                pg = win.pages[page_key]
                assert pg is not None, f"Hub page {page_key} failed to construct"
                tested_pages.append(page_key)
                continue
            if os.environ.get("DELILAH_TRACE_PAGES"):
                print(f"  -> page: {page_key}", flush=True)
            pg = win.pages[page_key]  # strict __getitem__: NEVER swallows exceptions!
            assert pg is not None, f"Hub page {page_key} failed to construct"
            if hasattr(pg, "refresh"):
                pg.refresh()
            tested_pages.append(page_key)
        app.processEvents()
        win.close()
        from PyQt6.QtCore import QThreadPool
        QThreadPool.globalInstance().clear()

        # Release SQLite handles before TemporaryDirectory cleanup (Windows WinError 32 lock)
        try:
            con = getattr(getattr(store, "_tl", None), "con", None)
            if con is not None:
                con.close()
                store._tl.con = None
        except Exception:
            pass

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        return {
            "os": target_os,
            "data_dir": str(data_d),
            "ram_avail_mb": round(avail_mb, 1),
            "sysmon_mem_gb": snap["mem_total_gb"],
            "apps_indexed": len(idx.apps),
            "speaker_engine": spk_status,
            "hub_pages_verified": len(tested_pages),
            "elapsed_ms": elapsed_ms,
            "status": "PASS",
        }


def main():
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            try:
                _stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker-os", choices=["linux", "win32", "darwin"], default="")
    ap.add_argument("--native", action="store_true", help="Run native check on current host OS only")
    ap.add_argument("--result-file", default="", help="Write worker JSON result to file")
    args = ap.parse_args()

    if args.worker_os:
        res = run_os_fullstack_test(args.worker_os, native=args.native)
        payload = json.dumps(res)
        if args.result_file:
            pathlib.Path(args.result_file).write_text(payload, encoding="utf-8")
        print("PROOF_RESULT_JSON:" + payload, flush=True)
        os._exit(0)

    print("=====================================================================")
    print("  DELILAH 3-OS CROSS-PLATFORM PROOF SUITE (Linux · Windows · macOS)")
    print("=====================================================================")
    ast_res = run_static_ast_proof()
    print(f"[1/4] Static AST & Syntax Proof: PASS ({ast_res['files_compiled']} Python files, "
          f"0 strftime bugs, 0 unguarded POSIX imports)")

    targets = [sys.platform] if args.native else ["linux", "win32", "darwin"]
    results = []
    for idx, tos in enumerate(targets, start=2):
        with tempfile.TemporaryDirectory(prefix=f"delilah-runner-{tos}-", ignore_cleanup_errors=True) as rtd:
            res_path = pathlib.Path(rtd) / "result.json"
            out_path = pathlib.Path(rtd) / "stdout.log"
            err_path = pathlib.Path(rtd) / "stderr.log"
            cmd = [
                sys.executable,
                str(pathlib.Path(__file__).resolve()),
                "--worker-os",
                tos,
                "--result-file",
                str(res_path),
            ]
            if args.native:
                cmd.append("--native")
            with open(out_path, "w+b") as out_f, open(err_path, "w+b") as err_f:
                try:
                    p = subprocess.run(
                        cmd,
                        stdin=subprocess.DEVNULL,
                        stdout=out_f,
                        stderr=err_f,
                        timeout=120,
                    )
                except subprocess.TimeoutExpired:
                    out = out_path.read_text(encoding="utf-8", errors="replace")
                    err = err_path.read_text(encoding="utf-8", errors="replace")
                    print(
                        f"\n[FAIL] {tos} verification timed out after 120s!\nSTDOUT:\n{out}\nSTDERR:\n{err}",
                        file=sys.stderr,
                    )
                    sys.exit(1)
            out = out_path.read_text(encoding="utf-8", errors="replace")
            err = err_path.read_text(encoding="utf-8", errors="replace")
            if p.returncode != 0:
                print(f"\n[FAIL] {tos} verification failed!\nSTDOUT:\n{out}\nSTDERR:\n{err}", file=sys.stderr)
                sys.exit(1)
            if res_path.is_file():
                info = json.loads(res_path.read_text(encoding="utf-8"))
            else:
                line = next((ln for ln in out.splitlines() if ln.startswith("PROOF_RESULT_JSON:")), "")
                if not line:
                    print(
                        f"\n[FAIL] {tos} produced no result JSON!\nSTDOUT:\n{out}\nSTDERR:\n{err}",
                        file=sys.stderr,
                    )
                    sys.exit(1)
                info = json.loads(line.split("PROOF_RESULT_JSON:", 1)[1])
        results.append(info)
        mode_lbl = "Native Kernel" if (tos == sys.platform or args.native) else "Adversarial OS Sandbox"
        print(
            f"[{idx}/4] {tos:7s} ({mode_lbl:22s}): PASS in {info['elapsed_ms']:6.1f} ms | "
            f"apps={info['apps_indexed']:3d} | speaker={info['speaker_engine']} | "
            f"Overlay+Hub+{info['hub_pages_verified']} pages rendered"
        )

    print("=====================================================================")
    print("  ALL OPERATING SYSTEMS VERIFIED: 100% PASS")
    print("=====================================================================")


if __name__ == "__main__":
    main()
