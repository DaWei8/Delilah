#!/usr/bin/env python3
"""Delilah: local always-listening voice assistant with Rust indexer,
15 ms MiniLM semantic router, Siri frosted-glass pill, and background tasks.

Usage:
  python assistant.py                          # normal mode
  python assistant.py --text "open firefox"    # test command handling, no mic
"""
import os
import shutil
import sys
if sys.platform.startswith("linux"):
    os.environ.setdefault("QT_QPA_PLATFORM", "xcb")  # XWayland: needed for keep-above on GNOME
import cpu_governor
cpu_governor.configure_env(threads=2)
# NOTE: Keep the main Qt6 UI process at normal desktop priority (nice 0) so Pill & Hub
# animations run at full 60 FPS; only isolated background workers drop priority.

# Ultra-fast (~20 ms) zero-import IPC dispatch for `--text` when delilah.service is live
if __name__ == "__main__" and "--text" in sys.argv and "--standalone" not in sys.argv:
    try:
        _ti = sys.argv.index("--text")
        if _ti + 1 < len(sys.argv):
            import json as _j, socket as _sock
            _res = None
            if sys.platform == "win32":
                import win_platform as _wp
                _res = _wp.send_cmd_bus_tcp({"cmd": sys.argv[_ti + 1], "speak": False}, timeout=55.0)
            else:
                _sp = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "delilah-cmd.sock")
                if os.path.exists(_sp):
                    with _sock.socket(_sock.AF_UNIX, _sock.SOCK_STREAM) as _s:
                        _s.settimeout(55.0)
                        _s.connect(_sp)
                        _s.sendall((_j.dumps({"cmd": sys.argv[_ti + 1], "speak": False}) + "\n").encode("utf-8"))
                        _buf = b""
                        while True:
                            _ch = _s.recv(4096)
                            if not _ch:
                                break
                            _buf += _ch
                    _res = _j.loads(_buf.decode("utf-8", errors="ignore").strip() or "{}")
            if isinstance(_res, dict) and _res.get("ok"):
                for _st, _tx in (_res.get("events") or [("done", _res.get("reply", ""))]):
                    print(f"[{_st}] {_tx}", flush=True)
                sys.exit(0)
    except SystemExit:
        raise
    except Exception:
        pass

import paths

import argparse
from collections import deque
import json
import queue
import re
import signal
import subprocess
import sys
import threading
import time

import numpy as np
from rapidfuzz import fuzz

import config
from apps import AppIndex, launch, web_search
from brain import (
    Brain, is_cancel_phrase, rule_parse_plan, VERBS_OPEN, VERBS_SEARCH,
    VERBS_FILE, VERBS_STOP, VERBS_PAUSE, VERBS_SYSTEM,
)
from cache import RequestCache
from calc import try_calculate
from clipboard import dictation_key_action, read_clipboard, send_backspaces, type_text
from files import find_local, open_path, read_local_file, search_in_files, warmup_index
from media import control as media_control
from router import SemanticRouter, get_shared_router
from routines import match_routine
from tasks import (
    PRIORITY_GENERATIVE, PRIORITY_LISTEN, PRIORITY_READONLY,
    TaskCancelled, TaskManager, classify_command_priority,
)
from timers import TimerManager
from voice import (
    RECENT_SPOKEN, ensure_wake_clips, is_speaking, play_cancel_reply, playback_active_for, set_voice,
    play_dictate_start_reply, play_local_search_reply, play_refuse_reply,
    play_unsure_reply, play_wake_reply, play_working_reply, prewarm_tts_async,
    queue_speak, set_speech_hold, speak_async, speak_stream, stop_speaking, update_levels_from_pcm, wait_until_silent,
)
from web_summary import fetch_summary, search_in_browser
import context
import decisions
import store
import vad
from agent import Agent
from skills import Result, Skills, upcoming_summary
from voice import play_ui

IDLE_TEXT = "Hey Delilah or Hey Sam"

# Strict allowlist of safe, reversible system commands (cannot modify/damage core data)
SAFE_SYSTEM_CMDS = {
    "sleep":    (["systemctl", "suspend"], "Putting laptop to sleep…"),
    "lock":     (["loginctl", "lock-session"], "Locking screen…"),
    "vol_up":   (["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "10%+"], "Volume up"),
    "vol_down": (["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "10%-"], "Volume down"),
    "vol_mute": (["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"], "Toggled mute"),
}

DEICTIC_RE = re.compile(r"\b(?:this|these|that error|that code|here|selected|highlighted|copied|"
                        r"clipboard|on (?:my|the) screen|this page|this file)\b", re.I)
PRONOUN_RE = re.compile(r"\b(?:he|him|his|she|her|it|its|they|them|their|that|more)\b", re.I)
FOLLOWUP_CONV_RE = re.compile(
    r"^(?:and |also |then |what about |how about )|"
    r"\b(?:the (?:first|second|third|last|next|other) one|move (?:it|that)|reschedule|"
    r"minutes? before|hours? before|instead)\b",
    re.I,
)


# --------------------------------------------------------------------------
# Command handling (no audio / GUI dependencies -> easy to test)
# --------------------------------------------------------------------------
_FM_ON = re.compile(r"^(?:please\s+)?(?:turn on|switch on|start|enable|activate|switch to|go into|enter|put me in)?\s*"
                    r"(?:focus mode|do not disturb|don't disturb me|dnd)(?:\s+on)?(?:\s+please)?[.!]?$", re.I)
_FM_OFF = re.compile(r"^(?:please\s+)?(?:(?:turn off|switch off|stop|end|exit|disable|cancel|leave|get out of)\s+"
                     r"(?:focus mode|do not disturb|dnd)|(?:focus mode|do not disturb|dnd)\s+off)(?:\s+please)?[.!]?$", re.I)


def _focus_mode_cmd(cmd: str):
    """True for "focus mode" / "do not disturb", False for "turn off focus mode", None for anything else."""
    t = (cmd or "").strip()
    if _FM_OFF.match(t):
        return False
    if _FM_ON.match(t):
        return True
    return None


class Commander:
    def __init__(self, status, on_quit=None, on_pause=None, confirm_search=None,
                 task_mgr=None, on_followup=None, clear_followup=None, on_dictate_mode=None,
                 headless: bool = False):
        self.status = status
        self.headless = headless
        self.on_quit = on_quit
        self.on_pause = on_pause
        self.confirm_search = confirm_search
        self.tasks = task_mgr
        self.on_followup = on_followup
        self._phone_lock = threading.Lock()
        self.clear_followup = clear_followup
        self.on_dictate_mode = on_dictate_mode
        self.apps = AppIndex()
        self.cache = RequestCache()
        self.router = get_shared_router()
        self.ask_cb = None       # set by Listener: ask(question) -> spoken answer text
        self.draft_offer_cb = None  # set by GUI: offer_draft(info_dict) on pill
        self.notif_offer_cb = None  # set by GUI: offer_notification(info_dict) on pill
        self.identify_contact_cb = None  # set by GUI: open IdentifyContactDialog
        self.avatar_vis_cb = None        # set by GUI: show/hide floating 2.5D avatar
        self.is_user_busy_cb = None      # set by GUI: True while user is speaking/dictating
        self._pending_draft = None
        self._prompted_senders: set[str] = set()
        self.last_reply = ""
        self.last_copied_text = ""
        self._active_user_cmds = 0
        self._user_cmd_lock = threading.Lock()
        self._tl = threading.local()  # per-command state (commands can run concurrently)
        self.timers = TimerManager(on_fire=self._on_timer_fire, on_alarm=self._on_alarm,
                                   on_alarm_end=self._on_alarm_end)
        self.brain = Brain(self._brain_status) if config.USE_LLM and config.LLM_MODEL.exists() else None
        self.skills = Skills(
            self.timers,
            ask=self._ask,
            open_hub=self._open_hub,
            summarize=(self.brain.summarize if self.brain else None),
            draft=((lambda p, cancel_ev=None: self.brain.summarize(p, mode="draft", cancel_ev=cancel_ev)) if self.brain else None),
            emit=lambda s, t: self._emit(s, t),
            cancel_ev=lambda: getattr(self._tl, "cancel_ev", None),
            stream_speak=(self._stream_and_speak if self.brain else None),
        )
        self.skills.clipboard_fallback_cb = lambda: self.last_copied_text
        self.agent = (Agent(self.brain, self._agent_executors(), ask=self._ask,
                            status=lambda s, t: self._emit(s, t)) if self.brain else None)
        self.history = deque(maxlen=3)  # last 3 (query, answer) turns for follow-ups
        import conversation
        self.chat = conversation.ChatSession()
        self.sysmon = None
        self.powermon = None
        self.notif_watcher = None
        self.notif_coord = None
        if self.headless:
            return
        warmup_index()

        if getattr(config, "MONITOR_SYSTEM", True):
            from sysmon import SystemMonitor
            self.sysmon = SystemMonitor(
                on_alert=self._on_system_alert,
                cpu_threshold=float(getattr(config, "SYSTEM_ALERT_CPU_PCT", 60.0)),
                mem_pct_threshold=float(getattr(config, "SYSTEM_ALERT_MEM_PCT", 28.0)),
            )
            self.sysmon.start()

        if getattr(config, "MONITOR_POWER", True):
            import power
            self.powermon = power.PowerMonitor(on_event=self._on_power_event)
            self.powermon.start()

        from notifications import NotificationCoordinator, NotificationWatcher, extract_sender_name

        def _notif_speak(spoken: str, label: str, urgent: bool = False):
            done_ev = threading.Event()
            queue_speak(
                spoken,
                priority=4 if urgent else 5,
                on_start=lambda: (
                    self.status("done", label),
                    store.log_event("notification_read", label[:120]),
                ),
                on_done=done_ev.set,
            )
            done_ev.wait(timeout=18.0)

        def _notif_draft(cand: dict, cancel_ev=None) -> str:
            import contacts_kb
            app_name = (cand.get("app") or "").strip()
            summary = (cand.get("summary") or "").strip()
            body = (cand.get("body") or "").strip()
            sender_raw = (cand.get("sender") or summary or app_name or "sender").strip()
            row = contacts_kb.resolve_contact(sender_raw)
            who = (row.get("name") if row else sender_raw).strip()
            res = self.skills.draft_writing(
                kind="reply",
                topic=f"{summary}: {body}",
                recipient=who,
                auto_copy=False,
                speak=False,
                cancel_ev=cancel_ev,
            )
            if res.sound == "error" or res.state == "error" or not res.text.strip():
                return ""
            return res.text.replace("\n\n(Copied to clipboard.)", "").strip()

        def _notif_offer(info: dict):
            self._pending_draft = info
            if self.draft_offer_cb:
                self.draft_offer_cb(info)
            else:
                import persona
                persona.copy_to_clipboard(info.get("draft", ""))

        def _notif_busy() -> bool:
            if self._active_user_cmds > 0 or is_speaking():
                return True
            try:
                import quiet
                if quiet.active(urgent=True):     # never read messages out over a meeting or note-taking
                    return True
            except Exception:
                pass
            return bool(self.is_user_busy_cb and self.is_user_busy_cb())

        def _notif_warm_summarize(prompt: str) -> str:
            if not self.brain or self.brain.llm is None:
                return ""
            return self.brain.summarize(
                prompt, mode="summarize", cancel_ev=self.notif_coord._draft_cancel_ev, silent=True
            )

        self.notif_coord = NotificationCoordinator(
            speak_fn=_notif_speak,
            draft_fn=_notif_draft,
            offer_draft_fn=None,
            offer_notif_fn=lambda info: self.notif_offer_cb(info) if self.notif_offer_cb else None,
            identify_cb=lambda info: self.identify_contact_cb(info) if self.identify_contact_cb else None,
            llm_judge=(
                lambda a, s, b, ctx: self.brain.classify_urgency(
                    a, s, b, ctx, cancel_ev=self.notif_coord._draft_cancel_ev
                )
            ) if self.brain else None,
            summarize_fn=_notif_warm_summarize,
            user_busy_fn=_notif_busy,
            on_status=self.status,
            urgent_task_fn=lambda item, urg: __import__("task_planner").create_from_alert(
                item.get("app", ""), extract_sender_name(item) or item.get("summary", "") or item.get("app", ""),
                item.get("body", ""), urg, brain=self.brain,
                url=item.get("url", "") or store.extract_url(f"{item.get('summary', '')} {item.get('body', '')}")),
        )
        self.notif_coord.hold_normal_fn = lambda: __import__("quiet").focusing()
        if getattr(config, "READ_NOTIFICATIONS", True):
            self.notif_coord.start()
            self.notif_watcher = NotificationWatcher(on_notification=self._on_notification)
            self.skills.notif_watcher = self.notif_watcher
            self.notif_watcher.start()

        self.work_tracker = None
        if getattr(config, "WORK_TRACKER", True) or getattr(config, "PROACTIVE_CHECKIN", True):
            from work_tracker import WorkTracker
            self.work_tracker = WorkTracker(
                on_break=self._on_work_break,
                on_checkin=self._on_checkin,
            )
            self.skills.work_tracker = self.work_tracker
            self.work_tracker.brain = self.brain          # names windows the rules can't place, when idle
            self.work_tracker.start()

        def _init_profile():
            try:
                import persona, kb
                p = persona.ensure_profile()
                kb.add_source(str(p))
            except Exception:
                pass

        threading.Thread(target=_init_profile, daemon=True).start()

    def abort_all(self, silent: bool = False):
        """Immediately stop speech, cancel running background tasks, and exit dictation."""
        stop_speaking(clear_queue=True)
        if self.tasks:
            self.tasks.cancel_all()
        if self.on_dictate_mode:
            self.on_dictate_mode(False)
        if self.clear_followup:
            self.clear_followup()
        self.status("idle", "Stopped — standing by")
        if not silent:
            play_cancel_reply()

    # ------------------------------------------------------------------ per-command helpers
    def _brain_status(self, state: str, text: str):
        """Route Brain loading/thinking states to the overlay ONLY during an active user command thread."""
        cb = getattr(self._tl, "emit", None)
        if cb is not None:
            cb(state, text)

    def _emit(self, state: str, text: str):
        (getattr(self._tl, "emit", None) or self.status)(state, text)

    def _loading(self, kind: str = "thinking") -> str:
        import random
        return random.choice(config.LOADING_TEXTS.get(kind) or ["Working…"])

    def _ask(self, question: str) -> str:
        """Ask the user a clarifying question and return their spoken answer ("" = none)."""
        self._emit("listening", question)
        if self.ask_cb:
            ans = self.ask_cb(question)
        elif sys.stdin and sys.stdin.isatty():
            play_ui("question")
            ans = input(f"  ? {question} > ")
        else:
            ans = ""
        asked = getattr(self._tl, "asked", None)
        if asked is not None:
            asked.append({"q": question, "a": ans})
        return ans

    def _stream_and_speak(self, prompt: str, mode: str = "summarize", emit=None, followup: bool = True) -> str:
        """Stream LLM tokens live into Pocket TTS (~400 ms TTFA) while updating overlay text."""
        if not self.brain:
            return ""
        out_emit = emit or (lambda s, t: self._emit(s, t))
        prev_emit = getattr(self._tl, "emit", None)
        self._tl.emit = out_emit
        try:
            tok_iter = self.brain.summarize_stream(
                prompt, mode=mode, cancel_ev=getattr(self._tl, "cancel_ev", None)
            )
            ans, was_spoken = speak_stream(
                tok_iter,
                on_text=lambda partial: out_emit("speaking", partial),
                on_done=(self.on_followup if followup else None),
                return_status=True,
            )
        finally:
            self._tl.emit = prev_emit
        ans = (ans or "").strip()
        if ans:
            if not was_spoken:
                speak_async(ans, on_done=(self.on_followup if followup else None))
            self._tl.stream_spoken = True
        return ans

    def _present(self, res: Result, emit, followup: bool = True):
        self.last_reply = res.text
        already_spoken = bool(getattr(res, "spoken", False))
        speaking_now = already_spoken and is_speaking()
        if not speaking_now:
            play_ui(res.sound)
        if speaking_now and res.state == "done":
            emit("speaking", res.text)
        else:
            emit(res.state, res.text)
        if not already_spoken:
            speak_async(res.text, on_done=self.on_followup if followup and res.state == "done" else None)

    def _open_hub(self, page: str = ""):
        import socket as _sock
        if hasattr(_sock, "AF_UNIX"):
            msg = (page or "raise").encode("utf-8")
            for cand in (
                os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "delilah-hub"),
                "/tmp/delilah-hub",
            ):
                if os.path.exists(cand):
                    try:
                        with _sock.socket(_sock.AF_UNIX, _sock.SOCK_STREAM) as s:
                            s.settimeout(0.25)
                            s.connect(cand)
                            s.sendall(msg)
                            return
                    except OSError:
                        pass
        hub_cmd = [sys.executable, str(config.BASE / "hub.py")] + ([f"--page={page}"] if page else [])
        hub_env = os.environ.copy()
        for _k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "ORT_INTRA_OP_NUM_THREADS"):
            hub_env.pop(_k, None)
        try:
            subprocess.Popen(hub_cmd, env=hub_env, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as e:
            print(f"[hub] failed to launch: {e}", flush=True)

    def prewarm(self):
        """Pre-warm TTS worker & local LLM concurrently on wake while the user speaks."""
        try:
            prewarm_tts_async()
        except Exception:
            pass
        if self.agent and self.brain.llm is None and not self.brain.lock.locked():
            threading.Thread(target=self.agent.warm, daemon=True).start()

    # ------------------------------------------------------------------ Kev decisions
    def _kev_decide(self, request: str):
        """One Kev pass: route + enough-info + risk. None when Kev isn't running."""
        th, holder = getattr(self._tl, "ctx", (None, {}))
        if th:
            th.join(1.0)
        d = decisions.decide_many(request, holder)
        if d:
            r = d["route"]
            self._tl.actions.append({"kev": {
                "route": r.choice, "confidence": round(r.confidence, 2),
                "top": {k: round(v, 2) for k, v in sorted(r.probs.items(), key=lambda kv: -kv[1])[:3]},
                "enough_info": d["enough"], "risky": d["risky"], "ms": d["ms"]}})
        return d

    def _kev_hint(self, d: dict, request: str):
        """Turn Kev's decision into: a finished Result, an agent hint, or None (let the agent decide)."""
        r = d["route"]
        if "risky" in config.KEV_DECISIONS and d.get("risky") is not None and d["risky"] >= config.KEV_RISKY_MAX:
            play_ui("error")
            return Result("That sounds hard to undo, so I'd rather not do it for you.", "error", "error")
        choice, p1 = r.choice, r.probs.get(r.choice, 0)
        ru, p2 = r.runner_up
        torn = (p1 - p2 < config.KEV_ROUTE_ASK_GAP and p2 >= 0.2
                and choice in decisions.CONFUSABLE and ru in decisions.CONFUSABLE)
        if torn:
            q = f"Do you want {decisions.ROUTE_LABELS[choice]}, or {decisions.ROUTE_LABELS[ru]}?"
            ans = self._ask(q)
            if not ans or re.match(r"^(?:never ?mind|cancel|forget it|stop)\b", ans, re.I):
                return Result("Okay, never mind.", "dismiss", "idle")
            picked = decisions.pick(q, ans, {choice: decisions.ROUTES[choice], ru: decisions.ROUTES[ru]})
            if not picked:
                return None
            choice = picked
        elif r.confidence < config.KEV_ROUTE_CONFIDENT:
            return None
        if choice == "send_message":
            return Result("I can't send messages yet. Want me to set a reminder to do it instead?", "question", "done")
        tool = decisions.ROUTE_TOOLS.get(choice)
        return ("call", tool) if tool else ("reply", None)

    def _context_text(self, query: str = "") -> str:
        holder = dict(getattr(self._tl, "holder", None) or context.fast_snapshot())
        if DEICTIC_RE.search(query or ""):
            if "selection" in config.CONTEXT_SOURCES:
                sel = context.selection()
                if sel:
                    holder["selection"] = sel[:600]
            if "clipboard" in config.CONTEXT_SOURCES:
                clip = context.clipboard()
                if clip and clip[:600] != holder.get("selection"):
                    holder["clipboard"] = clip[:600]
        hist = store.recent_history(6) if "history" in config.CONTEXT_SOURCES else None
        try:
            upcoming = upcoming_summary(self.timers)
        except Exception:
            upcoming = []
        try:
            todos = [t["title"] for t in store.list_todos(include_done=False)[:5]]
        except Exception:
            todos = []
        kb_hits = []
        if query and len(query.strip()) >= 4:
            try:
                import kb
                if kb.has_chunks():
                    kb_hits = [h for h in kb.search(query.strip(), limit=2) if h.get("score", 0) >= 0.40]
            except Exception:
                kb_hits = []
        return context.render(holder, history=hist, upcoming=upcoming,
                              memory=store.recall_all(), kb_hits=kb_hits, todos=todos)

    # ------------------------------------------------------------------ alarms / reminders
    @staticmethod
    def _notify(title: str, body: str, urgent: bool = False):
        icon = config.BASE / "assets" / "delilah.png"
        args = ["notify-send", "-a", "Delilah", title, body]
        if icon.exists():
            args[1:1] = ["-i", str(icon)]
        # Never force a critical OS banner over Delilah's own Pill when the Pill is already visible
        try:
            import quiet as _q_mod
            pill_up = _q_mod.pill_owns_banners()
        except Exception:
            pill_up = False
        if urgent and not pill_up:
            args[1:1] = ["-u", "critical"]
        subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _held(self, title: str, msg: str, urgent: bool = False) -> bool:
        """In a meeting or taking notes (or, for anything not urgent, a focus session): keep this for
        afterwards and say nothing now."""
        import quiet
        if not quiet.active(urgent):
            return False
        quiet.hold(title, msg)
        store.log_event("held_quiet", f"{title}: {msg}"[:120])
        return True

    def _on_timer_fire(self, row):
        label, kind = row.get("label", ""), row.get("kind", "reminder")
        import quiet
        if quiet.active(urgent=True):        # a focus session never holds what you set yourself
            # something you asked for at this exact time: a silent desktop notice, no voice, no sound
            if "briefing" in label.lower() and kind != "timer":
                quiet.hold("Daily briefing", "Your daily briefing is ready when you want it.")
            else:
                self._notify("Timer" if kind == "timer" else "Reminder", label or "Time's up")
            store.log_event(f"{kind}_fired", label)
            return
        if kind == "timer":
            msg = (f"Your {label} timer is done." if label and label != "Timer finished"
                   else "Time's up! Your timer is done.")
            ui = "timer"
            title = "Timer"
        elif "briefing" in label.lower():
            msg = self.skills.daily_briefing().text
            queue_speak(
                msg,
                priority=1,
                ui_sound="reminder",
                on_start=lambda: (
                    self.status("done", msg),
                    self._notify("Daily Briefing", msg[:180]),
                    store.log_event("briefing_fired", label),
                ),
            )
            return
        else:
            msg = f"Reminder: {label}."
            if time.time() - row.get("fire_at", time.time()) > 120:
                msg = f"I missed this while I was off. Reminder: {label}."
            ui = "reminder"
            title = "Reminder"
        queue_speak(
            msg,
            priority=1,
            ui_sound=ui,
            on_start=lambda: (
                self.status("done", msg),
                self._notify(title, label or msg),
                store.log_event(f"{kind}_fired", label),
            ),
        )

    def _on_system_alert(self, msg: str):
        if self._held("System", msg):
            return
        queue_speak(
            msg,
            priority=3,
            ui_sound="reminder",
            on_start=lambda: (
                self.status("done", msg),
                self._notify("System Monitor", msg),
                store.log_event("system_alert", msg),
            ),
        )

    def _on_power_event(self, kind: str, msg: str):
        """Charger pulled or connected, or the battery is running low (power.PowerMonitor)."""
        if kind == "plugged":                       # nothing to act on: show it, don't say it
            self.status("done", msg)
            return
        if kind == "unplugged":
            import power
            s = power.status()
            if s.get("minutes") is not None:
                msg += f" About {power.span(s['minutes'])} left."
        urgent = kind in ("low", "critical")
        import quiet
        if quiet.active(urgent):
            if urgent:
                self._notify("Battery", msg, urgent=(kind == "critical"))   # silent, but you need to know
            else:
                quiet.hold("Battery", msg)
            return
        queue_speak(
            msg,
            priority=3 if urgent else 2,
            ui_sound="reminder" if urgent else "",
            on_start=lambda: (
                self.status("done", msg),
                self._notify("Battery", msg) if urgent else None,
                store.log_event("power", msg),
            ),
        )

    def _on_notification(self, item: dict):
        eng = getattr(self, "automation_engine", None)
        if eng is not None:
            try:
                eng.fire("notification", {"app": item.get("app", ""), "sender": item.get("summary", ""),
                                          "text": item.get("body", ""), "title": item.get("summary", "")})
            except Exception:
                pass
        if self.notif_coord is not None:
            self.notif_coord.enqueue(item)

    def _on_work_break(self, msg: str):
        if __import__("quiet").active():        # the tracker asks again once you are free
            return
        queue_speak(
            msg,
            priority=6,
            ui_sound="reminder",
            on_start=lambda: (
                self.status("done", msg),
                self._notify("Break Reminder", msg),
                store.log_event("break_reminder", msg),
            ),
        )

    def _on_checkin(self, msg: str):
        if __import__("quiet").active():
            return
        queue_speak(
            msg,
            priority=7,
            on_start=lambda: (
                self.status("done", msg),
                store.log_event("proactive_checkin", msg),
            ),
            on_done=self.on_followup,
        )

    def _on_alarm(self, row):
        label = row.get("label") or "Alarm"
        import datetime as _dt
        from when import clock
        now = clock(_dt.datetime.now())
        self.status("alarm", f"⏰ {label} · {now}\nSay “stop” or “snooze”")
        self._notify(f"⏰ {label}", f"{now} — say “stop” or “snooze”", urgent=True)
        store.log_event("alarm_fired", label)

    def _on_alarm_end(self, row, how: str):
        store.log_event(f"alarm_{how}", row.get("label", ""))
        if how == "snoozed":
            self.status("done", f"Snoozed for {config.ALARM_SNOOZE_MIN} minutes")
            return
        if how != "dismissed":
            self.status("idle", "Alarm stopped")
            return
        play_ui("dismiss")
        hour = int(time.strftime("%H"))
        if 4 <= hour < 12:  # morning brief after a wake-up alarm
            parts = [f"Good morning! It's {int(time.strftime('%I'))}:{time.strftime('%M')}."]
            try:
                parts.append(context.weather_sentence(0))
                sched = self.skills.get_schedule("today")
                if sched.data.get("items"):
                    parts.append(sched.text)
            except Exception:
                pass
            msg = " ".join(parts)
            self.status("done", msg)
            speak_async(msg)
        else:
            self.status("done", "Alarm off")

    # ------------------------------------------------------------------ agent tools
    def _agent_executors(self) -> dict:
        sk = self.skills

        def skill(fn):
            return lambda **kw: sk.run(fn, **kw).text

        def open_app(name=""):
            app, _ = self.apps.match(name)
            if app:
                launch(app)
                return f"Opening {app.name}."
            p, _ = find_local(name)
            if p:
                open_path(p)
                return f"Opening {p.name}."
            return f"error: no app called {name}"

        def find_file(name=""):
            p, _ = find_local(name)
            if p:
                open_path(p)
                return f"Opening {p.name}."
            return f"error: no file like {name}"

        def read_file(query="", folder=""):
            ok_f, _path, content = read_local_file(query, folder=folder)
            return content if ok_f else content

        def web(query=""):
            ans = search_in_browser(query, summarize_fn=self.brain.summarize if self.brain else None)
            self.history.append((query, ans or ""))
            return ans or f"I opened a search for {query} in Delilah's browser."

        def media(action=""):
            return media_control(action)[1]

        def system(action=""):
            entry = SAFE_SYSTEM_CMDS.get(action)
            if not entry:
                return "error: not allowed"
            subprocess.Popen(entry[0], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return entry[1].rstrip("…") + "."

        def typer(text=""):
            return "Typed it." if type_text(text) else "error: couldn't type"

        return {
            "set_alarm": skill(sk.set_alarm), "set_timer": skill(sk.set_timer),
            "set_reminder": skill(sk.set_reminder), "add_event": skill(sk.add_event),
            "get_schedule": skill(sk.get_schedule), "cancel": skill(sk.cancel),
            "find_free_time": skill(sk.find_free_time), "plan_event": skill(sk.plan_event),
            "connect_calendar": skill(sk.connect_calendar),
            "analyze_disk": skill(sk.analyze_disk),
            "read_app_messages": skill(sk.read_app_messages), "post_to_app": skill(sk.post_to_app),
            "sort_mail_sender": skill(sk.sort_mail_sender),
            "add_todo": skill(sk.add_todo), "list_todos": skill(sk.list_todos),
            "move_todo": skill(sk.move_todo),
            "complete_todo": skill(sk.complete_todo), "browse_page": skill(sk.browse_web),
            "browser_click": skill(sk.browser_click_el), "browser_type": skill(sk.browser_type_el), "browser_scroll": skill(sk.browser_scroll_page),
            "screen_click": skill(sk.screen_click), "screen_scroll": skill(sk.screen_scroll),
            "read_screen": skill(sk.read_screen),
            "manage_window": skill(sk.manage_window), "fill_from_memory": skill(sk.fill_from_memory),
            "daily_briefing": skill(sk.daily_briefing),
            "search_kb": skill(sk.search_kb), "add_kb_note": skill(sk.add_kb_note),
            "save_clipboard_to_kb": skill(sk.save_clipboard_to_kb),
            "send_whatsapp": skill(sk.send_whatsapp),
            "send_email": skill(sk.send_email_msg),
            "send_telegram": skill(sk.send_telegram_msg),
            "draft_writing": skill(sk.draft_writing),
            "check_system": skill(sk.check_system),
            "battery_status": skill(sk.battery_status), "power_mode": skill(sk.power_mode),
            "read_notifications": skill(sk.read_notifications),
            "read_inbox": skill(sk.read_inbox),
            "read_news": skill(sk.read_news),
            "start_meeting_notes": skill(sk.start_meeting_notes),
            "stop_meeting_notes": skill(sk.stop_meeting_notes),
            "jot_meeting": skill(sk.jot_meeting),
            "ask_meetings": skill(sk.ask_meetings_skill),
            "prep_meeting": skill(sk.prep_meeting),
            "start_voice_memo": skill(sk.start_voice_memo),
            "time_spent": skill(sk.time_spent),
            "stop_voice_memo": skill(sk.stop_voice_memo),
            "news_topics": skill(sk.news_topics),
            "work_summary": skill(sk.work_summary),
            "yesterday_summary": skill(sk.yesterday_summary),
            "about_self": skill(sk.about_self),
            "emote": skill(sk.do_emote),
            "set_avatar_visibility": skill(sk.set_avatar_visibility),
            "control_hub": skill(sk.control_hub),
            "set_theme": skill(sk.set_theme),
            "get_weather": skill(sk.get_weather), "remember": skill(sk.remember),
            "recall": skill(sk.recall), "open_hub": skill(sk.open_hub),
            "open_app": open_app, "find_file": find_file, "read_file": read_file, "web_search": web,
            "media": media, "play_music": skill(sk.play_music),
            "system": system, "type_text": typer,
        }

    def _expand_followup(self, cmd: str) -> str:
        """If user says 'how old is he?' after 'who is ...', attach prior topic."""
        if not self.history:
            return cmd
        last_q, _ = self.history[-1]
        low = cmd.lower().strip()
        if low in ("tell me more", "more", "go on", "continue"):
            return f"more about {last_q}"
        if PRONOUN_RE.search(low) and len(low.split()) <= 8:
            return f"{cmd} ({last_q})"
        return cmd

    def _step_label(self, step: dict) -> str:
        a, t = step["action"], step["target"]
        if a == "open":
            return f"Open {t}"
        if a == "find_file":
            return f"Find {t}"
        if a == "search_content":
            return f"Search notes: {t}"
        if a == "search":
            return f"Google {t}"
        if a == "media":
            return f"Media: {t}"
        if a == "clipboard":
            return f"Clipboard: {t}"
        if a == "dictate":
            return f"Type: {t[:24]}"
        if a == "system":
            return SAFE_SYSTEM_CMDS.get(t, (None, t))[1].rstrip("…")
        if a == "refuse":
            return "Refuse unsafe action"
        if a == "quit":
            return "Stop assistant"
        if a == "pause":
            return "Pause listening"
        return t or a

    def _format_plan(self, steps, current_idx: int) -> str:
        lines = ["Plan:"]
        for i, s in enumerate(steps):
            mark = "✓" if i < current_idx else ("▶" if i == current_idx else "○")
            lines.append(f"{mark} {i + 1}. {self._step_label(s)}")
        return "\n".join(lines)

    def _run_action(self, action: str, target: str, emit, quiet_status: bool = False) -> bool:
        """Execute a single resolved action. Returns True if handled, False to fall back."""
        if action == "none":
            if not quiet_status:
                emit("idle", "Cancelled")
            return True
        if action == "cancel":
            self.abort_all()
            return True
        if action == "dictate_mode":
            if self.on_dictate_mode:
                self.on_dictate_mode(target == "on")
            return True
        if action == "open_notif_link":
            url = ""
            try:
                for row in store.list_notifications_index(limit=10):
                    found = re.findall(r"https?://[^\s<>\"')]+", row.get("body") or "", flags=re.I)
                    if found:
                        url = found[0].rstrip(".,;:!?")
                        break
            except Exception:
                pass
            if url:
                subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                msg = "Opened the link in your browser."
                emit("done", msg)
                speak_async(msg)
            else:
                msg = "I don't see a recent link in your notifications."
                emit("done", msg)
                speak_async(msg)
            return True
        if action == "say":
            emit("done", target)
            speak_async(target, on_done=self.on_followup)
            return True
        if action == "refuse":
            play_refuse_reply()
            emit("error", config.REFUSE_PROMPT)
            return True
        if action == "system":
            entry = SAFE_SYSTEM_CMDS.get(target)
            if not entry:
                play_refuse_reply()
                emit("error", config.REFUSE_PROMPT)
                return True
            cmd_args, label = entry
            if not quiet_status:
                emit("done", label)
            subprocess.Popen(cmd_args, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        if action == "media":
            ok, msg = media_control(target)
            if not quiet_status:
                emit("done" if ok else "error", msg)
            if target == "now_playing" or not ok:
                speak_async(msg)
            return True
        if action == "dictate":
            ok = type_text(target)
            if not quiet_status:
                emit("done" if ok else "error", f"Typed: {target}" if ok else "Couldn't type text")
            return True
        if action == "clipboard":
            clip = read_clipboard(3500) or self.last_copied_text
            if not clip:
                emit("error", "Clipboard is empty.")
                speak_async("Your clipboard is empty.")
                return True
            if target == "read":
                short = clip[:2500]
                emit("done", short)
                speak_async(short)
                return True
            if self.brain:
                if self.brain.llm is None:
                    play_working_reply()
                ans = self._stream_and_speak(clip, mode=target, emit=emit, followup=False)
                if ans:
                    emit("speaking" if is_speaking() else "done", ans)
                    return True
            emit("done", clip[:240])
            speak_async(clip[:240])
            return True
        if action == "quit":
            stop_speaking()
            emit("done", "Stopping…")
            if self.on_quit:
                self.on_quit()
            return True
        if action == "pause":
            stop_speaking()
            if self.on_pause:
                self.on_pause(True)
            else:
                emit("paused", "Paused")
            return True
        if action == "search_content" and target:
            play_local_search_reply()
            if not quiet_status:
                emit("searching", f"Searching notes for “{target}”…")
            hits = search_in_files(target, limit=2)
            if hits:
                path_str, snippet = hits[0]
                from pathlib import Path
                fname = Path(path_str).name
                msg = f"In {fname}: {snippet}"
                if not quiet_status:
                    emit("done", msg)
                speak_async(f"Found in {fname}. {snippet[:200]}")
                return True
            if not quiet_status:
                emit("error", f"No notes mentioning “{target}”")
            return True
        if action == "find_file" and target:
            play_local_search_reply()
            if not quiet_status:
                emit("searching", f"Checking files for “{target}”…")
            p, _ = find_local(target)
            if p:
                open_path(p)
                if not quiet_status:
                    emit("done", f"Opening {p.name}")
                return True
            if not quiet_status:
                emit("error", f"No file like “{target}”")
            return True
        if action == "search" and target:
            import planner
            spoke = []      # set when the summary was streamed aloud; API answers (news feed etc.) skip it

            def _speak_summary(p, mode="browser_answer"):
                out = self._stream_and_speak(p, mode=mode, emit=emit)
                if (out or "").strip():
                    spoke.append(True)
                return out
            stream_fn = _speak_summary if self.brain else None
            ok_p, ans = planner.run_search_plan(
                target,
                summarize_fn=stream_fn,
                emit=(None if quiet_status else emit),
                cancel_ev=getattr(self._tl, "cancel_ev", None),
            )
            self.history.append((target, ans or ""))
            if ans:
                if not quiet_status:
                    emit("done" if ok_p else "error", ans)
                if not (ok_p and spoke):
                    speak_async(ans, on_done=self.on_followup)
            else:
                if not quiet_status:
                    emit("done", f"Opened in browser: {target}")
            return True
        if action == "open" and target:
            app, _ = self.apps.match(target)
            if app:
                launch(app)
                if not quiet_status:
                    emit("done", f"Opening {app.name}")
                return True
            return False
        return False

    def _execute_plan(self, steps, emit):
        """Show step-by-step plan in the expanding glass pill and execute in order."""
        if len(steps) == 1:
            s = steps[0]
            ok = self._run_action(s["action"], s["target"], emit)
            if not ok and s["action"] == "open":
                p, _ = find_local(s["target"])
                if p:
                    open_path(p)
                    emit("done", f"Opening {p.name}")
                    return True
                emit("error", f"No app like “{s['target']}”")
                return False
            return ok

        any_ok = False
        for idx, s in enumerate(steps):
            emit("searching", self._format_plan(steps, idx))
            ok = self._run_action(s["action"], s["target"], emit, quiet_status=True)
            if not ok and s["action"] == "open":
                p, _ = find_local(s["target"])
                if p:
                    open_path(p)
                    ok = True
            any_ok = any_ok or ok
            if s["action"] in ("quit", "pause", "refuse"):
                return True
            time.sleep(0.45)
        emit("done", self._format_plan(steps, len(steps)))
        return any_ok

    def _offer_search(self, cmd: str, emit):
        """Ask the user if they want a quick Google search when Delilah isn't sure."""
        emit("listening", config.UNSURE_PROMPT)
        if self.ask_cb:
            yes = decisions.is_yes(config.UNSURE_PROMPT, self._ask(config.UNSURE_PROMPT))
        else:
            yes = bool(self.confirm_search and self.confirm_search())
        if yes:
            self._run_action("search", cmd, emit)
        else:
            emit("idle", "Cancelled")

    def _try_semantic_route(self, cmd: str, emit) -> bool:
        """15 ms MiniLM semantic router fast-path before falling back to Qwen LLM."""
        intent, score = self.router.route(cmd, threshold=config.ROUTER_THRESHOLD)
        if not intent:
            return False
        if intent == "open":
            app, _ = self.apps.match(cmd)
            if app:
                launch(app)
                emit("done", f"Opening {app.name}")
                return True
        elif intent == "search":
            return self._run_action("search", cmd, emit)
        elif intent == "media":
            low = cmd.lower()
            if "next" in low or "skip" in low:
                return self._run_action("media", "next", emit)
            if "prev" in low or "back" in low:
                return self._run_action("media", "previous", emit)
            if "what" in low or "playing" in low:
                return self._run_action("media", "now_playing", emit)
            return self._run_action("media", "play_pause", emit)
        return False

    def _chat_turn(self, cmd: str, emit) -> bool:
        """Answer conversationally with multi-turn memory. False if `cmd` isn't conversation."""
        import conversation
        if not (getattr(config, "CHAT_ENABLED", True) and self.brain):
            return False
        live = self.chat.active()
        if conversation.looks_like_command(cmd):
            return False
        ending = live and conversation.ends_conversation(cmd)
        if not (live or conversation.starts_conversation(cmd)):
            return False
        self._tl.route = "chat"
        system, messages = self.chat.begin_turn(cmd, conversation.turn_kind(cmd, live))
        play_ui("thinking")
        emit("thinking", self._loading("thinking"))
        reply = ""
        try:
            tok_iter = conversation.cap_sentences(
                conversation.strip_notes(
                    self.brain.chat_stream(system, messages, cancel_ev=getattr(self._tl, "cancel_ev", None))),
                config.CHAT_MAX_SENTENCES,
            )
            done_cb = None if ending else self.on_followup
            reply, was_spoken = speak_stream(
                tok_iter,
                on_text=lambda partial: emit("speaking", partial),
                on_done=done_cb,
                return_status=True,
            )
            reply = re.sub(r"\s{2,}", " ", (reply or "")).strip()
            if reply and not was_spoken:
                speak_async(reply, on_done=done_cb)
        finally:
            self.chat.end_turn(reply)
            if ending:
                self.chat.reset()
        if not reply:
            play_ui("error")
            emit("error", "I lost my train of thought. Say that again?")
            return True
        self.last_reply = reply
        self.history.append((cmd, reply))
        self._tl.stream_spoken = True
        emit("done", reply)
        return True

    def _run_command(self, cmd: str, emit):
        if is_cancel_phrase(cmd):
            self._tl.route = "cancel"
            stop_speaking()
            play_cancel_reply()
            emit("idle", "Cancelled")
            return
        words_clean = re.findall(r"[a-zA-Z0-9']+", cmd.lower())
        if len(words_clean) == 1 and words_clean[0] in {
            "what", "who", "where", "when", "why", "how", "or", "and",
            "the", "a", "an", "uh", "um", "huh", "one", "is",
            "about", "for", "to", "in", "on",
        }:
            self._tl.route = "ignore"
            emit("idle", IDLE_TEXT)
            return

        # 0-chat) Conversation: talk aimed at Delilah ("how are you doing?", opinions, small talk),
        # or anything that isn't a command while a conversation is live
        if self._chat_turn(cmd, emit):
            return

        # 0-pre) Sub-1ms ambient room chatter / filler / closing filter
        try:
            import intent_triage
            amb = intent_triage.triage_ambient(cmd)
            if amb == "ignore":
                self._tl.route = "ignore"
                emit("idle", IDLE_TEXT)
                return
            if amb == "ack":
                self._tl.route = "ack"
                ack_msg = "You're welcome."
                emit("done", ack_msg)
                speak_async(ack_msg)
                return
        except Exception:
            pass

        # 0a) Instant local math / date / time calculator (<0.2 ms)
        calc_ans = try_calculate(cmd)
        if calc_ans:
            self._tl.route = "calc"
            self.history.append((cmd, calc_ans))
            emit("done", calc_ans)
            if not self.headless:
                speak_async(calc_ans, on_done=self.on_followup)
            return

        emit("searching", f"Searching… “{cmd}”")

        # 0a) A call ringing on your iPhone: "answer" / "decline" (phone_ble, over Bluetooth)
        if re.match(r"^(?:please\s+)?(?:answer|pick up|accept|take)(?: it| the call| the phone| that)?(?: please)?[.!]?$|"
                    r"^(?:please\s+)?(?:decline|reject|ignore|hang up|don't answer)(?: it| the call| the phone| that)?(?: please)?[.!]?$",
                    cmd.strip(), re.I):
            try:
                import phone_ble
                call = phone_ble.current_call()
            except Exception:
                call = None
            if call:
                yes = bool(re.match(r"^(?:please\s+)?(?:answer|pick up|accept|take)", cmd.strip(), re.I))
                ok = phone_ble.perform(call["uid"], yes)
                self._tl.route = "iphone_call"
                who = call.get("summary") or "the caller"
                self._present(Result((f"Answered {who} on your iPhone." if yes else f"Declined {who}.") if ok
                                     else "I couldn't reach your iPhone to do that.", "success" if ok else "error",
                                     "done" if ok else "error"), emit)
                return

        # 0a) Focus mode, the same switch as the bell on the pill. "focus mode" also still runs your
        #     "focus mode" routine if you have one.
        fm = _focus_mode_cmd(cmd)
        if fm is not None:
            import quiet
            quiet.set_focus_mode(fm)
            self._tl.route = "focus_mode"
            msg = ("Focus mode on. Only urgent things will reach you until you turn it off." if fm
                   else "Focus mode off.")
            r_name, r_steps = match_routine("focus mode") if fm else (None, None)
            if r_steps:
                emit("done", msg)
                self._tl.actions = r_steps
                self._execute_plan(r_steps, emit)
            else:
                self._present(Result(msg), emit)
            return

        # 0b) Built-in skills: alarms, timers, reminders, calendar, weather, memory, Hub (<5 ms)
        # Skip single-skill hijack on multi-app compound workflows so DynamicPlanRunner handles all steps
        import planner as _planner
        skip_single_skill = (
            self.agent is not None
            and not self.timers.ringing()
            and _planner.is_multi_step_request(cmd)
        )
        res = None if skip_single_skill else self.skills.try_handle(cmd)
        if res:
            self._tl.route = "skill"
            self._present(res, emit)
            return

        # 0c) Voice routines / macros ("work mode", "chill mode", "focus mode")
        r_name, r_steps = match_routine(cmd)
        if r_steps:
            self._tl.route, self._tl.actions = "routine", r_steps
            self._execute_plan(r_steps, emit)
            return

        # 0d) Pre-search Knowledge Base & Memory Grounding (~2 ms BLAS matrix search when personal/notes)
        if (re.search(r"\b(?:my|our|we|notes?|docs?|vault|project)\b", cmd, re.I)
                and re.match(r"^(?:who|what|where|when|why|how|tell me|explain|do we|does (?:my|our))\b", cmd.strip(), re.I)
                and not re.search(r"\b(?:news|headlines?|weather|temperature|rain|forecast)\b", cmd, re.I)):
            try:
                import kb
                if kb.has_chunks():
                    t_kb = time.time()
                    hits = kb.search(cmd, limit=2)
                    if hits and hits[0]["score"] >= 0.48:
                        kb_ms = int((time.time() - t_kb) * 1000)
                        stream_fn = (lambda p, mode="summarize": self._stream_and_speak(p, mode=mode, emit=emit)) if self.brain else None
                        ok_kb, ans_kb, _ = kb.answer(cmd, summarize_fn=stream_fn)
                        if ok_kb and ans_kb:
                            self._tl.route = "kb"
                            self._tl.trace_steps = [
                                f"✓ Searched KB ({kb_ms} ms)",
                                f"✓ Found {hits[0]['title'][:24]}",
                                "● Speaking answer",
                            ]
                            self.history.append((cmd, ans_kb))
                            self._present(Result(ans_kb, "success", "done", spoken=bool(stream_fn)), emit)
                            return
            except Exception:
                pass

        # 1) Fast rule-based path (single or compound "and then" commands)
        effective = self._expand_followup(cmd)
        steps = rule_parse_plan(effective)
        if (steps and self.agent and len(steps) == 1 and steps[0]["action"] == "search"
                and (DEICTIC_RE.search(cmd) or (FOLLOWUP_CONV_RE.search(cmd) and bool(store.recent_history(2))))):
            steps = None  # screen/clipboard deictic or multi-turn follow-up -> agent
        if steps:
            self._tl.route, self._tl.actions = "rule", steps
            if len(steps) == 1:
                if self._run_action(steps[0]["action"], steps[0]["target"], emit):
                    return
            else:
                self._execute_plan(steps, emit)
                return

        # 2) Local frequent-request cache (<1 ms, skips LLM)
        cached = self.cache.lookup(cmd)
        if cached:
            self._tl.route, self._tl.actions = "cache", cached.get("steps") or [cached]
            if "steps" in cached and isinstance(cached["steps"], list):
                self._execute_plan(cached["steps"], emit)
                return
            if self._run_action(cached["action"], cached["target"], emit):
                return

        # 3) 15 ms MiniLM semantic intent router (skips LLM for clear single intents)
        if self._try_semantic_route(effective, emit):
            self._tl.route = "router"
            return

        # 3b) Sub-5 ms fast intent triage: widgets (0 ms LLM) + factual questions -> instant SearXNG/ddgs (<1 s)
        try:
            import intent_triage
            w_act = intent_triage.fast_widget_intent(effective)
            if w_act and getattr(self, "fast_widget_cb", None):
                self._tl.route = f"widget:{w_act}"
                msg = self.fast_widget_cb(w_act)
                if msg:
                    emit("done", msg)
                    speak_async(msg, on_done=self.on_followup)
                return
            fast_kind, fast_q = intent_triage.fast_route_intent(effective)
            if fast_kind == "web_search":
                self._tl.route = "triage_search"
                if self._run_action("search", fast_q, emit):
                    return
        except Exception:
            pass

        # 4) Local agent: tools + context + clarifying questions
        if not self.agent:
            return self._offer_search(effective, emit)
        self._tl.route = "agent"
        if self.brain.llm is None:
            play_working_reply()
        else:
            play_ui("thinking")
        emit("thinking", self._loading("thinking"))
        hint = None
        kev = self._kev_decide(effective)
        if kev:
            outcome = self._kev_hint(kev, effective)
            if isinstance(outcome, Result):
                return self._present(outcome, emit)
            hint = outcome
        try:
            plan_sum = (lambda p, mode="summarize": self._stream_and_speak(p, mode=mode, emit=emit)) if self.brain else None
            reply_stream_flag = {"spoken": False}

            def _agent_reply_stream(tok_iter):
                ans_s, was_s = speak_stream(
                    tok_iter,
                    on_text=lambda partial: emit("speaking", partial),
                    on_done=self.on_followup,
                    return_status=True,
                )
                ans_s = (ans_s or "").strip()
                if ans_s:
                    if not was_s:
                        speak_async(ans_s, on_done=self.on_followup)
                    reply_stream_flag["spoken"] = True

            text, calls = self.agent.run(
                effective,
                self._context_text(effective),
                hint=hint,
                emit=emit,
                summarize_fn=plan_sum,
                cancel_ev=getattr(self._tl, "cancel_ev", None),
                reply_stream_fn=_agent_reply_stream,
            )
            if reply_stream_flag["spoken"]:
                self._tl.stream_spoken = True
        except Exception as e:
            play_ui("error")
            return emit("error", f"Brain error: {e}")
        self._tl.actions = calls
        ok = not (calls and str(calls[-1].get("result", "")).startswith("error"))
        self.history.append((effective, text))
        self._present(
            Result(text, "" if calls else "success", "done" if ok else "error",
                   spoken=getattr(self._tl, "stream_spoken", False)),
            emit,
        )

    def _run_and_log(self, cmd: str, emit):
        """Run one command with zero-fork per-thread state, then record it in the history DB."""
        t0 = time.time()
        last = {"state": "", "text": ""}
        holder: dict = context.fast_snapshot()

        def emit2(state: str, text: str):
            if state in ("done", "error"):
                last.update(state=state, text=text)
            emit(state, text)
            if not self.headless and state in ("searching", "thinking"):
                try:
                    import browser_client
                    browser_client.push_trace(state, cmd, text)
                except Exception:
                    pass

        self._tl.emit, self._tl.holder, self._tl.ctx = emit2, holder, (None, holder)
        self._tl.route, self._tl.actions, self._tl.asked, self._tl.trace_steps = "", [], [], []
        self._tl.stream_spoken = False
        with self._user_cmd_lock:
            self._active_user_cmds += 1
        try:
            self._run_command(cmd, emit2)
        except TaskCancelled:
            last.update(state="error", text="Stopped by you")   # red stop button: no error sound
            raise
        except Exception as e:
            play_ui("error")
            emit2("error", f"Something went wrong: {e or type(e).__name__}")
        finally:
            with self._user_cmd_lock:
                self._active_user_cmds = max(0, self._active_user_cmds - 1)
            total_ms = int((time.time() - t0) * 1000)
            actions = list(self._tl.actions)
            if self._tl.asked:
                actions.append({"clarifications": self._tl.asked})
            if self._tl.route not in ("cancel", "ignore") and last["state"]:
                store.log_history(cmd, self._tl.route or "rule", actions, last["text"],
                                  last["state"] != "error", total_ms, holder)
            if not self.headless:
                try:
                    import browser_client
                    custom_steps = list(getattr(self._tl, "trace_steps", []) or [])
                    if custom_steps:
                        step_tags = custom_steps
                    else:
                        step_tags = [f"✓ {self._tl.route or 'rule'} ({total_ms} ms)"]
                        for a in actions[:4]:
                            if isinstance(a, dict) and a.get("tool"):
                                ms_part = f" ({a['ms']} ms)" if "ms" in a else ""
                                step_tags.append(f"✓ {a['tool']}{ms_part}")
                            elif isinstance(a, dict) and a.get("action"):
                                step_tags.append(f"✓ {a['action']}")
                    browser_client.push_trace(
                        "error" if last["state"] == "error" else "done",
                        cmd,
                        last["text"] or "Done",
                        steps=step_tags,
                    )
                except Exception:
                    pass
            self._tl.emit = None

    _last_voice: tuple[str, float] | None = None
    _last_fixes: list = []

    def ask_from_phone(self, cmd: str) -> str:
        """A request from your iPhone (Siri shortcut or the phone page). Runs like a typed command, but she
        says nothing out loud: the answer goes back to the phone. Shown on the pill so you can see it."""
        import voice
        cmd = (cmd or "").strip()
        if not cmd:
            return "I didn't get a question."
        with self._phone_lock:
            out = {"text": ""}

            def emit(state: str, text: str):
                if text and state in ("done", "error", "speaking", "alarm"):
                    out["text"] = text
                self.status(state, text)

            followup, self.on_followup = self.on_followup, None     # don't open the laptop's mic afterwards
            self._tl.cancel_ev = threading.Event()
            self.last_reply = ""
            voice.set_silent(True)
            try:
                self.status("thinking", f"From your phone: {cmd}")
                self._run_and_log(cmd, emit)
            except Exception as e:
                print(f"[phone] ask failed: {e!r}", flush=True)
                out["text"] = out["text"] or "Something went wrong on the laptop. Try again."
            finally:
                voice.set_silent(False)
                self.on_followup = followup
            return (out["text"] or self.last_reply or "Done.").strip()

    def handle_voice(self, cmd: str):
        """A command Delilah heard (not typed): remembered so "no, I said ..." can correct it."""
        self._pending_voice = (cmd or "").strip()
        self.handle(cmd)

    def _apply_correction(self, cmd: str) -> str:
        """'No, I said X' / 'I meant X': learn what she misheard in the last voice command, undo any
        learned fix that caused it, and run X instead."""
        try:
            import speech_fixes
        except Exception:
            return cmd
        meant = speech_fixes.parse_correction(cmd)
        last = self._last_voice
        if not meant or not last or time.time() - last[1] > 180:
            return cmd
        heard = last[0]
        undone = []
        for h, f in (self._last_fixes or []):             # a fix she applied caused this: forget it
            if f.lower() not in meant.lower() and h.split()[-1] in meant.lower():
                speech_fixes.forget(h, f)
                undone.append(h)
                print(f"[stt] forgot wrong fix {h!r} -> {f!r}", flush=True)
        if undone:                                        # the fix was the mistake: don't learn the reverse
            self.status("searching", "Sorry, I'll stop changing that word.")
            return meant
        learned = speech_fixes.learn(heard, meant)
        if learned:
            print(f"[stt] learned from correction: {heard!r} -> {meant!r}: {learned}", flush=True)
            shown = ", ".join(f"“{w.capitalize()}” is “{r}”" for w, r in learned if " " not in w)[:120] or \
                ", ".join(f"“{w}” is “{r}”" for w, r in learned[:1])
            self.status("searching", f"Got it, I'll remember: {shown}")
        return meant

    _VOICE_SWITCH_RE = re.compile(
        r"^(?:(?:ok(?:ay)?|please|can you|could you|can i|could i|let me|i want to|i'd like to)\s+)*"
        r"(?:switch|swap|change|go|hand(?: me)?|pass(?: me)?|put|bring|get|talk|speak|use|give me)"
        r"(?:\s+(?:me|it|over|back|the voice|your voice|voices?))*"
        r"(?:\s+(?:to|with|on|in))?\s+(delilah|samp?son|sam)(?:'?s)?(?:\s+(?:voice|on|instead|now|please))*[.!?]*$"
        r"|^(switch|swap|change)\s+(?:the\s+|your\s+)?voices?(?:\s+(?:please|now))?[.!?]*$",
        re.IGNORECASE)

    def _switch_voice_command(self, cmd: str) -> bool:
        """'Switch to Delilah' / 'let me talk to Samson' / 'swap voices': change who speaks, right away."""
        m = self._VOICE_SWITCH_RE.match(cmd.strip())
        if not m:
            return False
        import random
        current = str(getattr(config, "VOICE", "delilah")).lower()
        named = (m.group(1) or "").lower()
        target = ("samson" if named.startswith("sam") else named) or ("delilah" if current == "samson" else "samson")
        who = target.capitalize()
        if str(getattr(config, "TTS_ENGINE", "pocket")) != "pocket":
            reply = f"{who}'s voice only works with my own voice engine. Change the voice engine in Settings first."
        elif target in config.ALT_VOICES and not config.ALT_VOICES[target].exists():
            reply = f"{who}'s voice isn't installed on this computer."
        elif target == current:
            reply = f"You're already talking to {who}."
        else:
            set_voice(target)
            reply = random.choice([f"{who} here.", f"Hi, it's {who}.", f"{who} speaking. What can I do?"])
        print(f"[voice] switch command {cmd!r} -> {target}", flush=True)
        self.status("done", reply)
        speak_async(reply)
        return True

    def handle(self, cmd: str):
        cmd = cmd.strip()
        pending = getattr(self, "_pending_voice", None)
        self._pending_voice = None
        is_voice = pending is not None and pending == cmd
        cmd = self._apply_correction(cmd)
        if is_voice:
            self._last_voice = (cmd, time.time())
        if self.notif_coord is not None:
            self.notif_coord.preempt_draft()
        if self.work_tracker:
            self.work_tracker.note_interaction()
        if cmd:
            try:
                import persona
                persona.learn_from_utterance(cmd)
            except Exception:
                pass
        if not cmd:
            self.status("idle", "No command heard")
            return
        if self._switch_voice_command(cmd):
            return
        if self.tasks is None:
            self._run_and_log(cmd, self.status)
            return

        prio = classify_command_priority(cmd)
        if prio == PRIORITY_LISTEN:
            stop_speaking(clear_queue=True)
            self.tasks.cancel_all()
            self.status("idle", "Stopped all tasks.")
            return

        def _work(task_update, cancel_ev):
            self._tl.cancel_ev = cancel_ev
            def emit(state: str, text: str):
                task_update(state, text)
                self.status(state, text)
            self._run_and_log(cmd, emit)
            # First task Delilah performs each day when triggered by the user:
            # deliver yesterday's app/productivity recap + improvement tips + ask for today's tasks.
            try:
                import self_review
                if self_review.should_run_first_task_today():
                    recap = self_review.yesterday_productivity_summary(
                        summarize_fn=self.brain.summarize if self.brain else None
                    )
                    if recap:
                        queue_speak(
                            recap,
                            priority=2,
                            on_start=lambda: self.status("done", recap),
                        )
            except Exception:
                pass

        self.tasks.submit(cmd, _work, priority=prio)


def active_timer_info(now: float) -> dict | None:
    """Return {'id', 'label', 'remaining', 'fire_at'} for the soonest pending timer, else None."""
    import math
    import timers as _tdb
    try:
        with _tdb._con() as con:
            row = con.execute(   # a paused timer stays on the pill (so you can resume it), else the soonest
                "SELECT id, label, fire_at, created_at, status, paused_left FROM timers WHERE kind='timer' AND "
                "(status='paused' OR (status='pending' AND fire_at > ?)) "
                "ORDER BY status='paused' DESC, fire_at LIMIT 1",
                (now,),
            ).fetchone()
    except Exception:
        return None
    if not row:
        return None
    paused = row["status"] == "paused"
    left = float(row["paused_left"] or 0) if paused else float(row["fire_at"]) - now
    secs = max(0, int(math.ceil(left)))
    name = row["label"] if row["label"] and row["label"] != "Timer finished" else "Timer"
    if "timer" not in name.lower():
        name = f"{name[:1].upper()}{name[1:]} timer"
    total = float(row["fire_at"]) - float(row["created_at"] or 0) if (row["created_at"] or 0) > 0 else 0.0
    return {"id": int(row["id"]), "label": name, "remaining": secs, "fire_at": now + left,
            "total": max(float(secs), total), "paused": paused}


def timer_countdown(now: float, window: float = 10):
    """(timer_id, "Pasta timer  ·  7") for a timer in its final `window` seconds, else None."""
    import math
    import timers as _tdb
    try:
        with _tdb._con() as con:
            row = con.execute(
                "SELECT id, label, fire_at FROM timers WHERE kind='timer' AND status='pending' "
                "AND fire_at > ? AND fire_at <= ? ORDER BY fire_at LIMIT 1", (now, now + window + 0.5)).fetchone()
    except Exception:
        return None
    if not row:
        return None
    secs = max(1, math.ceil(row["fire_at"] - now))
    name = row["label"] if row["label"] and row["label"] != "Timer finished" else "Timer"
    if "timer" not in name.lower():
        name = f"{name[:1].upper()}{name[1:]} timer"
    return row["id"], f"{name}  ·  {secs}"


def timer_status(timer_id: int) -> str:
    import timers as _tdb
    try:
        with _tdb._con() as con:
            r = con.execute("SELECT status FROM timers WHERE id=?", (timer_id,)).fetchone()
            return r["status"] if r else ""
    except Exception:
        return ""


def strip_wake(text: str) -> str:
    """Remove any repeated wake phrase from the start of a transcript."""
    clean = re.sub(r"^[,.\s]+", "", text.strip())
    m = re.search(rf"\b(?:{VERBS_OPEN}|{VERBS_SEARCH}|{VERBS_FILE}|{VERBS_STOP}|{VERBS_PAUSE}|{VERBS_SYSTEM})\b.*",
                  clean, flags=re.IGNORECASE)
    if m and m.start() <= 18:
        return m.group(0)
    words = clean.split()
    for n in (2, 1):
        head = re.sub(r"[^a-z ]", "", " ".join(words[:n]).lower()).strip()
        # short names ("sam") must match exactly, or "same time tomorrow" would lose its first word
        if head and any(head == w if len(w) <= 4 else fuzz.ratio(head, w) >= config.WAKE_STRIP_FUZZ
                        for w in config.WAKE_PHRASES):
            return " ".join(words[n:]).lstrip(",. ")
    return clean


# --------------------------------------------------------------------------
# Audio + STT thread
# --------------------------------------------------------------------------
# Phrases Delilah speaks herself — never accept these back as user commands
def _self_phrases() -> list[str]:
    return [
        p.lower().strip("?.! ")
        for p in (
            [config.UNSURE_PROMPT, config.REFUSE_PROMPT, config.DICTATE_START_REPLY]
            + list(config.WAKE_REPLIES)
            + list(config.WORKING_REPLIES)
            + list(config.LOCAL_SEARCH_REPLIES)
            + list(config.CANCEL_REPLIES)
        )
        if p and p.strip()
    ]


_ECHO_NUM_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13",
    "fourteen": "14", "fifteen": "15", "sixteen": "16", "seventeen": "17",
    "eighteen": "18", "nineteen": "19", "twenty": "20", "thirty": "30",
    "forty": "40", "fifty": "50",
}


def _norm_echo_text(s: str) -> str:
    """Normalize text for speaker-echo comparison (handles '6 p.m.' / 'six pm' / '6 PM')."""
    t = (s or "").lower()
    t = re.sub(r"\bp\.?\s*m\.?\b", "pm", t)
    t = re.sub(r"\ba\.?\s*m\.?\b", "am", t)
    t = re.sub(r"\bo'?clock\b", "oclock", t)
    t = re.sub(r"[^a-z0-9 ]", " ", t)
    words = [_ECHO_NUM_WORDS.get(w, w) for w in t.split()]
    return " ".join(words)


def _is_self_echo(cmd: str, heard_at: float | None = None) -> bool:
    c = re.sub(r"\s+", " ", cmd.lower().strip("?.! "))
    if len(c) < 3:
        return False
    if any(fuzz.ratio(c, p) >= 78 for p in _self_phrases()):
        return True
    # Anything that is mostly a piece of what Delilah said in the last few seconds is her own
    # voice leaking back through the speakers (stops reply -> hears reply -> replies loops).
    ref_t = float(heard_at) if heard_at is not None else time.time()
    c_norm = _norm_echo_text(c)
    window = max(20.0, float(getattr(config, "SELF_ECHO_WINDOW_SEC", 15.0)))
    recent = " ".join(
        _norm_echo_text(t) for ts, t in list(RECENT_SPOKEN) if -2.0 <= (ref_t - ts) <= window
    ).strip()
    if len(c_norm) >= 3 and recent and len(c_norm) <= len(recent) + 12:
        # Short 1-2 word fragments (e.g. "6 p.m." -> "6 pm") must match a contiguous substring
        # or high-threshold partial ratio so real short commands aren't suppressed.
        if f" {c_norm} " in f" {recent} ":
            return True
        thr = 88 if len(c_norm) < 6 else (84 if len(c_norm.split()) <= 6 else 80)
        if len(c_norm) >= 4 and fuzz.partial_ratio(c_norm, recent) >= thr:
            return True
    return False


def _is_reply_echo(cmd: str, last_reply: str) -> bool:
    """True if a barge-in transcript closely matches what Delilah was just saying."""
    if not cmd or not last_reply:
        return False
    c = _norm_echo_text(cmd)
    r = _norm_echo_text(last_reply)
    if len(c) < 3 or len(r) < 3:
        return False
    if f" {c} " in f" {r} ":
        return True
    return len(c) >= 4 and fuzz.partial_ratio(c, r) >= 78


_BARGE_STOP_RE = re.compile(
    r"^(?:stop|stop it|stop talking|be quiet|quiet|shh+|hush|shut up|enough|"
    r"hold on|wait|wait a sec(?:ond)?|okay|ok|got it|thanks|thank you)$",
    re.I,
)


def _configure_aec_input(sd) -> tuple[int | None, bool]:
    """Point PortAudio/Pulse at PipeWire's WebRTC echo-cancelled source when available."""
    try:
        out = subprocess.check_output(["pactl", "list", "short", "sources"],
                                      text=True, timeout=2, stderr=subprocess.DEVNULL)
        if "delilah_aec_source" in out:
            os.environ["PULSE_SOURCE"] = "delilah_aec_source"
            os.environ["PIPEWIRE_NODE"] = "delilah_aec_source"
            devs = sd.query_devices()
            for want in ("pulse", "pipewire"):
                for i, d in enumerate(devs):
                    if d.get("max_input_channels", 0) > 0 and d.get("name", "").lower() == want:
                        return i, True
            return None, True
    except Exception:
        pass
    return None, False


class Listener(threading.Thread):
    def __init__(self, status, commander):
        super().__init__(daemon=True)
        self.status = status
        self.cmd = commander
        self.paused = False
        self.dictating = False
        self._mic_busy = threading.Event()
        self._capture_lock = threading.Lock()
        self.abort_ev = threading.Event()      # Stop was pressed: drop what is being heard or transcribed
        self._ptt_trigger = threading.Event()  # Global hotkey / push-to-talk immediate wake
        self.capturing = False
        set_speech_hold(
            lambda: self._capture_lock.locked() or self.dictating or self.paused or self.cmd.timers.ringing()
        )
        self._aec_active = False
        self._followup_until = 0.0
        self._last_audio_ts = time.time()
        self._stream = None
        self.q = queue.Queue(maxsize=2500)
        self.whisper = None
        self._dictation_stack: list[str] = []
        self._whisper_prompt_at = 0.0
        self.whisper_prompt = self._build_whisper_prompt()

    # Vocabulary hint, in priority order: what's lower in a list is dropped first when it won't fit.
    _PROMPT_CORE = ["Delilah", "what time is it", "read aloud", "summarise", "open Firefox", "Chrome", "Spotify",
                    "WhatsApp", "Telegram", "VS Code", "Terminal", "Google search", "latest news", "headlines",
                    "Nigeria news", "to-do list", "calendar", "timer", "take notes", "voice memo", "pause music", "next track",
                    "go to sleep", "never mind", "start dictation", "stop dictation"]
    _PROMPT_EXTRA = ["show yourself", "hide yourself", "explain", "knowledge base", "clipboard", "work mode",
                     "chill mode", "Files", "Downloads", "Documents", "Settings", "Calculator", "smile", "chuckle",
                     "laugh"]
    # Nigerian places and words a UK/US-trained model doesn't expect (tested on the user's voice:
    # this kind of list cut word errors from 15.8% to 9.7% with no speed cost)
    _PROMPT_NG = ["Lagos", "Abuja", "Ibadan", "Port Harcourt", "Ikeja", "Lekki", "Enugu", "Kano", "naira", "kobo",
                  "jollof", "Burna Boy", "Wizkid", "Davido"]
    _NOT_NAMES = {"the", "a", "an", "and", "of", "father", "mother", "project", "milestone", "team", "internal",
                  "hq", "backend", "master", "platform", "rehearsal", "dev", "twin", "them", "group", "family",
                  "bro", "sis", "aunty", "uncle", "mummy", "daddy", "official", "admin", "class", "chat"}
    _PROMPT_MAX = 600     # characters: names split into many tokens; this stays under Whisper's ~220

    def _build_whisper_prompt(self) -> str:
        """The vocabulary hint Whisper reads before each command. Kept first: your own words
        (Meetings > Options > Names and words to listen for), Delilah's core commands, Nigerian
        places, then your contacts' names, then the less common commands."""
        import re as _re
        names = []
        try:
            for c in store.list_contacts(40):
                for w in _re.split(r"[\s|/,]+", c["name"]):
                    w = _re.sub(r"[^A-Za-z'\-]", "", w).strip("-'")
                    if len(w) >= 3 and w[0].isupper() and w.lower() not in self._NOT_NAMES and not w.isupper():
                        if w not in names:
                            names.append(w)
        except Exception:
            pass
        own = []
        try:
            raw = store.get_setting("meeting_vocab", "") or ""
            own = [w.strip(" .") for w in raw.split(",") if w.strip(" .")]
        except Exception:
            pass
        try:                                   # names you've corrected her on
            import speech_fixes
            own += [w for w in speech_fixes.vocab(15) if w.lower() not in {o.lower() for o in own}]
        except Exception:
            pass
        budget = self._PROMPT_MAX
        picked = {"own": [], "core": [], "ng": [], "names": [], "extra": []}
        for key, items, cap in (("own", own, 220), ("core", self._PROMPT_CORE, 10_000), ("ng", self._PROMPT_NG, 10_000),
                                ("names", names[:25], 10_000), ("extra", self._PROMPT_EXTRA, 10_000)):
            used = 0
            for w in items:
                cost = len(w) + 2
                if cost > budget or used + cost > cap:
                    continue
                picked[key].append(w)
                budget -= cost
                used += cost
        parts = [", ".join(picked["core"] + picked["extra"]) + "."]
        if picked["ng"]:
            parts.append(", ".join(picked["ng"]) + ".")
        if picked["names"]:
            parts.append("People: " + ", ".join(picked["names"]) + ".")
        if picked["own"]:
            parts.append(", ".join(picked["own"]) + ".")       # last: closest to what you say, never cut
        self._whisper_prompt_at = time.time()
        return " ".join(parts)

    def _current_whisper_prompt(self) -> str:
        if time.time() - self._whisper_prompt_at > 600:      # new contacts / words every 10 minutes
            self.whisper_prompt = self._build_whisper_prompt()
        return self.whisper_prompt

    def arm_followup(self):
        """Stay open for a follow-up command without needing the wake word."""
        window = config.FOLLOWUP_WINDOW_SEC
        if self.cmd.chat.active():   # mid-conversation: give time to think before replying
            window = max(window, config.CHAT_FOLLOWUP_WINDOW_SEC)
        if window > 0:
            self._followup_until = time.time() + window

    def clear_followup(self):
        self._followup_until = 0.0

    def set_dictating(self, enabled: bool):
        self.dictating = enabled
        self._dictation_stack.clear()
        if enabled:
            self._followup_until = 0.0
            play_dictate_start_reply()
            self.status("listening", "Dictating… (say 'scratch that', 'new line', or 'stop dictation')")
        else:
            self.status("idle", IDLE_TEXT)

    def _handle_dictation_command(self, text: str) -> bool:
        t = re.sub(r"[?.!,]+$", "", (text or "").strip().lower())
        if t in ("scratch that", "undo that", "delete that", "erase that", "delete last phrase"):
            if self._dictation_stack:
                last = self._dictation_stack.pop()
                send_backspaces(len(last))
                self.status("listening", "Dictating… (erased last phrase)")
            else:
                dictation_key_action("delete_word")
            return True
        if t in ("delete last word", "erase last word", "backspace word"):
            dictation_key_action("delete_word")
            return True
        if t in ("new line", "next line", "press enter", "hit enter"):
            dictation_key_action("enter")
            self._dictation_stack.append("\n")
            return True
        if t in ("new paragraph", "next paragraph"):
            dictation_key_action("paragraph")
            self._dictation_stack.append("\n\n")
            return True
        if t in ("press tab", "next field", "tab"):
            dictation_key_action("tab")
            return True
        if t == "select all":
            dictation_key_action("select_all")
            return True
        return False

    def _cb(self, data, frames, t, st):
        self._last_audio_ts = time.time()
        raw = bytes(data)
        if self.capturing and not is_speaking():
            update_levels_from_pcm(raw)
        try:
            self.q.put_nowait(raw)
        except queue.Full:
            pass

    def _drain(self):
        while not self.q.empty():
            try:
                self.q.get_nowait()
            except queue.Empty:
                break

    _recheck_whisper = None
    _recheck_last_used = 0.0
    _recheck_lock = threading.Lock()

    def trigger_push_to_talk(self):
        """Instant 0-ms wake via Ctrl+Alt+Space global hotkey (works even while paused or playing media)."""
        stop_speaking(clear_queue=True)
        self._ptt_trigger.set()
        try:
            self.q.put_nowait(b"")
        except queue.Full:
            pass

    def reap_idle_models(self):
        """Free optional 340 MB small.en Whisper when idle or when 8GB-RAM pressure rises."""
        if not self._recheck_whisper:
            return
        import mem_governor
        ttl = mem_governor.idle_ttl(60.0)
        if (time.time() - self._recheck_last_used) > ttl and self._recheck_lock.acquire(blocking=False):
            try:
                if self._recheck_whisper and (time.time() - self._recheck_last_used) > ttl:
                    self._recheck_whisper = None
                    mem_governor.trim_heap()
            finally:
                self._recheck_lock.release()

    def _load_recheck_whisper(self):
        """Lazy on-demand bigger model for low-confidence commands (skipped under tight RAM pressure)."""
        name = getattr(config, "WHISPER_RECHECK_MODEL", "")
        if not name or name == config.WHISPER_MODEL:
            return None
        import mem_governor
        with self._recheck_lock:
            if self._recheck_whisper is None:
                if not mem_governor.can_load_optional_model(1350.0):
                    return None
                try:
                    from faster_whisper import WhisperModel
                    self._recheck_whisper = WhisperModel(
                        name, device="cpu", compute_type="int8",
                        cpu_threads=min(2, config.WHISPER_THREADS), num_workers=1,
                        download_root=str(config.WHISPER_DIR),
                    )
                except Exception as e:
                    print(f"[stt] couldn't load {name}: {e}", flush=True)
                    self._recheck_whisper = False
            self._recheck_last_used = time.time()
        return self._recheck_whisper or None

    def _whisper_pass(self, model, audio) -> tuple[list[str], float]:
        segs, _ = model.transcribe(
            audio,
            language="en",
            beam_size=1,
            best_of=1,
            temperature=0.0,
            vad_filter=False,
            condition_on_previous_text=False,
            without_timestamps=True,
            initial_prompt=self._current_whisper_prompt(),
        )
        kept, conf = [], 0.0
        for s in segs:
            if getattr(s, "no_speech_prob", 0.0) > config.WHISPER_MAX_NO_SPEECH:
                continue
            txt = s.text.strip()
            if txt:
                kept.append(txt)
                conf = min(conf, s.avg_logprob)
        return kept, conf

    def _transcribe_whisper(self, pcm_bytes: bytes) -> str:
        audio = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        if audio.size < config.SAMPLE_RATE * 0.20:
            return ""
        if not vad.has_speech(pcm_bytes, threshold=0.38, min_voiced_frames=2):
            return ""
        if hasattr(self, "_whisper_ready"):
            self._whisper_ready.wait(timeout=12.0)
        if getattr(self, "whisper", None) is None:
            return ""
        rms = float(np.sqrt(np.mean(audio ** 2)))
        kept, conf = self._whisper_pass(self.whisper, audio)
        # Only recheck with heavy small.en when audio is genuinely garbled (<-0.58 logprob)
        if kept and conf < min(-0.58, float(getattr(config, "WHISPER_RECHECK_BELOW", -0.58))):
            big = self._load_recheck_whisper()
            if big is not None:
                kept2, _conf2 = self._whisper_pass(big, audio)
                if kept2:
                    print(f"[stt] unsure ({conf:.2f}): {' '.join(kept)!r} -> rechecked: {' '.join(kept2)!r}", flush=True)
                    kept = kept2
        out = " ".join(kept).strip()
        low = out.lower().strip(".!? ")
        _hallucinations = {
            "thank you", "thanks for watching", "thank you for watching",
            "you", "bye", "bye bye", "bye-bye", "thanks", "subtitles by", "amara.org",
        }
        if low in _hallucinations and (rms < 0.032 or len(out.split()) <= 4):
            return ""
        if rms < 0.035 and out.endswith("-") and len(out.split()) <= 5:
            return ""
        try:                                   # words you've taught her she mishears
            import speech_fixes
            fixed, used = speech_fixes.apply(out)
            if used:
                print(f"[stt] learned fixes {used}: {out!r} -> {fixed!r}", flush=True)
                out = fixed
            self.cmd._last_fixes = used
        except Exception as e:
            print(f"[stt] fixes: {e}", flush=True)
        return out

    def _capture_command(self, timeout_sec: float, initial_pcm: bytes = b"") -> str:
        rec = self.KR(self.model, config.SAMPLE_RATE)
        vstream = vad.SileroStream()
        pre_roll: deque[bytes] = deque(maxlen=8)  # 256 ms pre-onset ring so first consonant never clips
        start = time.time()
        speech_started = False
        onset_streak = 0
        voiced_frames = 0
        silence_frames = 0
        end_frames_needed = max(4, int(round(float(config.SILENCE_AFTER_SPEECH_SEC) / 0.032)))
        vad_start_thr = float(getattr(config, "VAD_START_THRESHOLD", 0.50))
        vad_end_thr = float(getattr(config, "VAD_END_THRESHOLD", 0.32))

        pcm_chunks: list[bytes] = []
        parts: list[str] = []
        last_shown = ""

        if initial_pcm:
            speech_started = True
            voiced_frames = max(5, len(initial_pcm) // vad.FRAME_BYTES)
            pcm_chunks.append(initial_pcm)
            vstream.feed_pcm(initial_pcm)
            if rec.AcceptWaveform(initial_pcm):
                seg = json.loads(rec.Result()).get("text", "").strip()
                if seg:
                    parts.append(seg)
            else:
                part = json.loads(rec.PartialResult()).get("partial", "").strip()
                if part:
                    self.status("listening", f"Listening… {part}")

        self.abort_ev.clear()
        self.capturing = True
        try:
            return self._capture_loop(rec, vstream, pre_roll, start, timeout_sec, initial_pcm, speech_started,
                                      onset_streak, voiced_frames, silence_frames, end_frames_needed,
                                      vad_start_thr, vad_end_thr, pcm_chunks, parts, last_shown)
        finally:
            self.capturing = False

    def _capture_loop(self, rec, vstream, pre_roll, start, timeout_sec, initial_pcm, speech_started, onset_streak,
                      voiced_frames, silence_frames, end_frames_needed, vad_start_thr, vad_end_thr, pcm_chunks,
                      parts, last_shown) -> str:
        while True:
            if self.abort_ev.is_set():
                print("[stop] listening stopped by the user", flush=True)
                return ""
            now = time.time()
            if not speech_started:
                if now - start >= timeout_sec:
                    break
            else:
                if voiced_frames >= 5 and silence_frames >= end_frames_needed:
                    break
                if now - start >= config.MAX_COMMAND_SEC:
                    break

            if is_speaking() and not initial_pcm:
                wait_until_silent(0.35)
                self._drain()
                vstream.reset()
                pre_roll.clear()
                if not speech_started:
                    start = time.time()
                continue

            try:
                data = self.q.get(timeout=0.10)
            except queue.Empty:
                continue

            endpoint_hit = False
            for prob, _frm_rms, raw_frame in vstream.feed_pcm(data):
                if not speech_started:
                    pre_roll.append(raw_frame)
                    if prob >= vad_start_thr:
                        onset_streak += 1
                    else:
                        onset_streak = 0
                    if onset_streak >= 2 or prob >= 0.75:
                        speech_started = True
                        voiced_frames = onset_streak or 1
                        silence_frames = 0
                        for pr in pre_roll:
                            pcm_chunks.append(pr)
                            rec.AcceptWaveform(pr)
                        pre_roll.clear()
                else:
                    pcm_chunks.append(raw_frame)
                    if prob >= vad_end_thr:
                        voiced_frames += 1
                        silence_frames = 0
                    else:
                        silence_frames += 1
                        if voiced_frames >= 5:
                            # Smart dual-tier endpointing: crisp 2-6 word complete commands endpoint at ~0.52s;
                            # long descriptive sentences or trailing connectors keep the full 0.85s breath window
                            w_prev = last_shown.split()
                            dangling = bool(w_prev and w_prev[-1].lower() in {
                                "and", "or", "to", "for", "with", "that", "which", "about",
                                "in", "on", "at", "from", "into", "because", "if", "when", "the", "a", "an",
                            })
                            fast_need = max(16, int(end_frames_needed * 0.62)) if (2 <= len(w_prev) <= 6 and not dangling and prob < 0.10) else end_frames_needed
                            if silence_frames >= fast_need:
                                endpoint_hit = True
                                break

            if speech_started:
                if rec.AcceptWaveform(data):
                    seg = json.loads(rec.Result()).get("text", "").strip()
                    if seg:
                        parts.append(seg)
                        shown = " ".join(parts)
                        if shown != last_shown:
                            last_shown = shown
                            self.status("listening", f"Listening… {shown}")
                else:
                    part = json.loads(rec.PartialResult()).get("partial", "").strip()
                    if part:
                        shown = " ".join(parts + [part])
                        if shown != last_shown:
                            last_shown = shown
                            self.status("listening", f"Listening… {shown}")

            if endpoint_hit:
                break

        if not speech_started or not pcm_chunks:
            return ""

        self.status("searching", "Transcribing…")
        cmd = self._transcribe_whisper(b"".join(pcm_chunks))
        if self.abort_ev.is_set():             # stopped while transcribing: what was heard is thrown away
            print("[stop] transcription dropped by the user", flush=True)
            return ""
        if not cmd:
            tail = json.loads(rec.FinalResult()).get("text", "").strip()
            if tail:
                parts.append(tail)
            cmd = " ".join(parts).strip()
        cmd = strip_wake(cmd)
        if _is_self_echo(cmd, heard_at=start):
            print(f"[echo-guard] Ignored self-phrase: {cmd!r}", flush=True)
            return ""
        return cmd

    def _open_stream(self, sd):
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
        mode = str(getattr(config, "ECHO_CANCEL", "aec3")).lower()
        if mode == "aec3":
            try:
                import aec3
                if aec3.available():
                    self._stream = aec3.Aec3Stream(self._cb, blocksize=vad.FRAME_SAMPLES)
                    self._stream.start()
                    self._aec_active = True
                    self._last_audio_ts = time.time()
                    print(f"[audio] Input opened (AEC3: mic={self._stream.mic_dev}, "
                          f"speakers={self._stream.ref_dev}, block={vad.FRAME_SAMPLES})", flush=True)
                    return
            except Exception as e:
                print(f"[audio] AEC3 unavailable ({e}); using PipeWire echo cancel", flush=True)
        if mode == "off":
            dev, self._aec_active = None, False
        else:
            dev, self._aec_active = _configure_aec_input(sd)
        self._stream = sd.RawInputStream(
            samplerate=config.SAMPLE_RATE, blocksize=vad.FRAME_SAMPLES,
            dtype="int16", channels=1, device=dev, callback=self._cb,
        )
        self._stream.start()
        self._last_audio_ts = time.time()
        print(f"[audio] Input opened (device={dev}, aec={self._aec_active}, block={vad.FRAME_SAMPLES})", flush=True)

    @staticmethod
    def _avg_conf(res: dict) -> float:
        words = res.get("result") or []
        if not words:
            return 1.0
        return sum(float(w.get("conf", 1.0)) for w in words) / len(words)

    @staticmethod
    def _is_dictation_stop(text: str) -> bool:
        t = re.sub(r"[?.!,]+$", "", text.strip().lower())
        if any(c in t for c in config.CANCEL_PHRASES):
            return True
        return bool(re.fullmatch(
            r"(?:stop|end|exit|finish|disable) (?:dictation|typing|the station|the equation)", t
        ))

    def run(self):
        try:
            import sounddevice as sd
            from vosk import Model, KaldiRecognizer, SetLogLevel
            from faster_whisper import WhisperModel

            SetLogLevel(-1)
            self._whisper_ready = threading.Event()
            self.whisper = None

            def _bg_load_whisper():
                try:
                    self.whisper = WhisperModel(
                        config.WHISPER_MODEL,
                        device="cpu",
                        compute_type="int8",
                        cpu_threads=min(4, config.WHISPER_THREADS),
                        num_workers=1,
                        download_root=str(config.WHISPER_DIR),
                    )
                except Exception as e:
                    print(f"[stt] Whisper preload error: {e}", flush=True)
                finally:
                    self._whisper_ready.set()

            threading.Thread(target=_bg_load_whisper, daemon=True, name="whisper-preload").start()
            threading.Thread(target=ensure_wake_clips, daemon=True, name="wake-clips").start()

            self.model = Model(str(config.VOSK_MODEL))
            self.KR = KaldiRecognizer
            grammar = sorted(set(config.WAKE_PHRASES + config.CANCEL_PHRASES + config.ALARM_STOP_PHRASES
                                 + config.ALARM_SNOOZE_PHRASES
                                 + ["resume listening", "unpause", "wake up delilah", "wake up samson", "wake up sam"])) + ["[unk]"]
            wake = KaldiRecognizer(self.model, config.SAMPLE_RATE, json.dumps(grammar))
            wake.SetWords(True)
            self._open_stream(sd)
        except Exception as e:
            self.status("error", f"Startup failed: {e}")
            return

        self.status("idle", IDLE_TEXT)
        play_ui("startup")
        try:
            import mem_governor
            mem_governor.trim_heap()
        except Exception:
            pass
        import meetings as _meetings_mod
        import memos as _memos_mod
        from voice import time_since_playback_end
        barge_vad = vad.SileroStream()
        barge_preroll: deque[bytes] = deque(maxlen=10)  # ~320 ms pre-roll so interrupted first word stays intact
        barge_streak = 0
        was_playing = False
        idle_vad = vad.SileroStream()
        idle_preroll: deque[bytes] = deque(maxlen=16)  # ~512 ms pre-roll so bare "Delilah" onset is never clipped
        vad_hangover = 0
        wake_partial_seen = ""      # the name a partial in this utterance heard ("delilah" / "samson")
        wake_ring: deque[bytes] = deque(maxlen=78)   # last ~2.5 s of mic audio, to double-check a wake

        def _media_playing() -> str:
            try:
                import media
                np_ = media.get_now_playing() or {}
                return np_.get("player", "media") if np_.get("status") == "Playing" else ""
            except Exception:
                return ""

        def _whisper_hears_name() -> tuple[bool, str]:
            """Second opinion from Whisper on the last ~2.5 s: did someone actually say Delilah?
            Vosk's small wake grammar maps almost any speech onto its few words, so videos and
            music trip it; Whisper transcribes freely, so it only writes the name if it's there."""
            pcm = b"".join(wake_ring)
            audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
            if audio.size < config.SAMPLE_RATE * 0.3:
                return False, ""
            try:
                if self._whisper_ready.is_set() and self.whisper is not None:
                    segs, _ = self.whisper.transcribe(audio, language="en", beam_size=1, vad_filter=False,
                                                      without_timestamps=True)
                    heard = " ".join(sg.text.strip() for sg in segs).strip()
                else:
                    return True, "(whisper warming)"
            except Exception as e:
                return True, f"(check failed: {e})"     # never lock the user out on an error
            flat = re.sub(r"[^a-z]", "", heard.lower())
            ok = bool(re.search(r"d[aeiy]l+[aeiy]l+a|delilah|lilah|dalila|samp?s[ao]n", flat)) or \
                fuzz.partial_ratio("delilah", flat) >= 80 or fuzz.partial_ratio("samson", flat) >= 80 or \
                bool(re.search(r"\bsam\b", heard.lower()))        # "Sam" as a word, not "same"/"sample"
            return ok, heard

        def _rescue_bare_wake(res: dict, partial_seen: str) -> dict:
            """Vosk's partial catches a bare "Delilah" early, but without "hey" to anchor
            it the final result often rewrites it to [unk]. Trust the partial then."""
            text = res.get("text", "")
            if not partial_seen or any(w in text for w in config.WAKE_PHRASES):
                return res
            if any(p in text for p in config.CANCEL_PHRASES + config.ALARM_STOP_PHRASES
                   + config.ALARM_SNOOZE_PHRASES):
                return res
            # With music/video coming out of the speakers, a half-heard "Delilah" is far more
            # likely to be the video than the user: only trust a clear final result then.
            try:
                import media
                np_ = media.get_now_playing() or {}
                if np_.get("status") == "Playing":
                    print(f"[wake] ignored partial 'delilah' while {np_.get('player', 'media')} plays "
                          f"(final={text!r})", flush=True)
                    return res
            except Exception:
                pass
            print(f"[wake] bare {partial_seen!r} rescued from partial (final={text!r})", flush=True)
            return {"text": partial_seen, "result": [{"word": partial_seen, "conf": 0.50}]}

        def _handle_wake_result(res: dict):
            if _meetings_mod.recording() or _memos_mod.recording():
                wake.Reset()
                self._drain()
                return
            text = res.get("text", "")
            if not text or text == "[unk]":
                return
            # Judge only the recognised words: trailing [unk] noise shouldn't drag down a clear wake word
            known = {**res, "result": [w for w in res.get("result") or [] if w.get("word") != "[unk]"]}
            name = config.called_name(text)
            min_conf = 0.38 if name else config.WAKE_MIN_CONFIDENCE
            conf = self._avg_conf(known)
            if conf < min_conf:
                if name:
                    print(f"[wake] rejected {text!r} conf={conf:.2f} < {min_conf:.2f}", flush=True)
                return

            # Ringing alarm: "stop" / "snooze" work without the wake word
            if self.cmd.timers.ringing():
                if any(p in text for p in config.ALARM_SNOOZE_PHRASES):
                    r = self.cmd.skills.snooze_alarm()
                    self.status("done", r.text)
                    speak_async(r.text)
                    wake.Reset()
                    self._drain()
                    return
                if any(p in text for p in config.ALARM_STOP_PHRASES + config.CANCEL_PHRASES):
                    self.cmd.timers.dismiss()
                    wake.Reset()
                    self._drain()
                    return

            # Always-on barge-in: "never mind" / "cancel" stops active speech, tasks, or dictation
            if any(c in text for c in config.CANCEL_PHRASES):
                has_tasks = bool(self.cmd.tasks and self.cmd.tasks.has_running())
                if is_speaking() or has_tasks or self.dictating:
                    self.cmd.abort_all()
                    wake.Reset()
                    self._drain()
                return

            # Ignore wake words caused by Delilah's own speaker echo (except an explicit name)
            if is_speaking() and not name:
                return

            if any(w in text for w in config.WAKE_PHRASES):
                player = _media_playing() if getattr(config, "WAKE_VERIFY_WHILE_MEDIA", True) else ""
                if player:
                    ok, heard = _whisper_hears_name()
                    if not ok:
                        print(f"[wake] ignored {text!r} conf={conf:.2f}: {player} is playing and "
                              f"Whisper heard {heard!r}", flush=True)
                        wake.Reset()
                        self._drain()
                        return
                    print(f"[wake] accepted {text!r} conf={conf:.2f} (checked over {player}: {heard!r})", flush=True)
                else:
                    print(f"[wake] accepted {text!r} conf={conf:.2f}", flush=True)
                if name:
                    set_voice(name)            # whoever was called answers, in their own voice
                try:
                    self.on_wake()
                except Exception as e:
                    self.status("error", str(e))
                wake.Reset()
                self._drain()
        while True:
            if self._mic_busy.is_set():
                time.sleep(0.1)
                continue

            if _meetings_mod.recording():
                self._followup_until = 0.0
                if self.dictating:
                    self.dictating = False
                    self._dictation_stack.clear()

            # Continuous hands-free dictation mode
            if not self.paused and self.dictating and not _meetings_mod.recording() and not is_speaking():
                with self._capture_lock:
                    self.status("listening", "Dictating… (say 'never mind' or 'stop dictation')")
                    self._drain()
                    cmd = self._capture_command(timeout_sec=10.0)
                if not self.dictating:
                    wake.Reset()
                    self._drain()
                    continue
                if cmd:
                    if self._is_dictation_stop(cmd):
                        self.dictating = False
                        self._dictation_stack.clear()
                        play_cancel_reply()
                        self.status("idle", "Dictation stopped")
                    elif self._handle_dictation_command(cmd):
                        pass
                    else:
                        chunk = cmd + " "
                        type_text(chunk)
                        self._dictation_stack.append(chunk)
                        self._dictation_stack[:] = self._dictation_stack[-20:]
                wake.Reset()
                self._drain()
                continue

            # Global Push-to-Talk hotkey (Ctrl+Alt+Space): 0-ms wake directly into command capture
            if self._ptt_trigger.is_set():
                self._ptt_trigger.clear()
                play_ui("wake")
                with self._capture_lock:
                    self._drain()
                    self.status("listening", "Listening…")
                    cmd = self._capture_command(timeout_sec=config.COMMAND_TIMEOUT_SEC)
                if cmd:
                    self.cmd.handle_voice(cmd)
                else:
                    self.status("paused" if self.paused else "idle", "Paused" if self.paused else IDLE_TEXT)
                wake.Reset()
                self._drain()
                continue

            # 8-second follow-up window: wait until Delilah finishes speaking + hardware DAC reverb tail
            if (
                not self.paused
                and not _memos_mod.recording()
                and not _meetings_mod.recording()
                and not is_speaking()
                and time.time() < self._followup_until
            ):
                since_end = time_since_playback_end()
                if since_end < 0.55:
                    time.sleep(max(0.05, 0.55 - since_end))
                    self._drain()
                    continue
                rem = max(1.0, self._followup_until - time.time())
                self._followup_until = 0.0
                with self._capture_lock:
                    self._drain()
                    cmd = self._capture_command(timeout_sec=rem)
                if cmd:
                    if _is_reply_echo(cmd, self.cmd.last_reply) or _is_self_echo(cmd):
                        print(f"[echo] ignored follow-up speaker echo: {cmd!r}", flush=True)
                        self.status("idle", IDLE_TEXT)
                    else:
                        p = decisions.for_me(cmd, self.cmd.last_reply)
                        if p is not None and p < config.KEV_FOR_ME_MIN:
                            print(f"[kev] ignored background speech (p={p:.2f}): {cmd}", flush=True)
                            self.status("idle", IDLE_TEXT)
                        else:
                            self.cmd.handle_voice(cmd)
                wake.Reset()
                self._drain()
                continue

            try:
                data = self.q.get(timeout=2.0)
            except queue.Empty:
                # Self-healing PipeWire stream check (after laptop sleep / headset swap)
                stream_dead = (self._stream is None) or (not getattr(self._stream, "active", True))
                if stream_dead or (time.time() - self._last_audio_ts > 5.0):
                    try:
                        self._open_stream(sd)
                        self._drain()
                        wake.Reset()
                    except Exception:
                        time.sleep(2.0)
                continue

            if self._mic_busy.is_set() or _memos_mod.recording() or _meetings_mod.recording():
                barge_streak = 0
                barge_preroll.clear()
                vad_hangover = 0
                wake_partial_seen = ""
                wake_ring.clear()
                idle_preroll.clear()
                wake.Reset()
                continue
            if self.paused:
                # VAD gate while paused too (0% Vosk CPU in silence)
                voiced_p = any(prob >= 0.24 and f_rms >= 0.005 for prob, f_rms, _ in idle_vad.feed_pcm(data))
                if voiced_p:
                    if vad_hangover == 0 and idle_preroll:
                        wake.AcceptWaveform(b"".join(idle_preroll))
                        idle_preroll.clear()
                    vad_hangover = 18
                else:
                    idle_preroll.append(data)
                    if vad_hangover <= 0:
                        continue
                    vad_hangover -= 1
                if wake.AcceptWaveform(data):
                    res = json.loads(wake.Result())
                    text = res.get("text", "")
                    if text and any(p in text for p in ("resume listening", "unpause", "wake up delilah", "wake up samson", "wake up sam")) \
                            and self._avg_conf(res) >= config.WAKE_MIN_CONFIDENCE:
                        if config.called_name(text):
                            set_voice(config.called_name(text))
                        if self.cmd.on_pause:
                            self.cmd.on_pause(False)
                        else:
                            self.paused = False
                            self.status("idle", IDLE_TEXT)
                        play_wake_reply()
                        wake.Reset()
                        self._drain()
                        vad_hangover = 0
                elif vad_hangover == 0:
                    res = json.loads(wake.FinalResult())
                    wake.Reset()
                    text = res.get("text", "")
                    if text and any(p in text for p in ("resume listening", "unpause", "wake up delilah", "wake up samson", "wake up sam")) \
                            and self._avg_conf(res) >= config.WAKE_MIN_CONFIDENCE:
                        if config.called_name(text):
                            set_voice(config.called_name(text))
                        if self.cmd.on_pause:
                            self.cmd.on_pause(False)
                        else:
                            self.paused = False
                            self.status("idle", IDLE_TEXT)
                        play_wake_reply()
                        self._drain()
                continue

            # Natural mid-sentence barge-in via Silero VAD (no wake word required)
            active_play_sec = playback_active_for()
            if getattr(config, "NATURAL_BARGE_IN", True) and active_play_sec > 0.0 and not self.cmd.timers.ringing():
                if not was_playing:
                    was_playing = True
                    barge_vad.reset()
                    barge_preroll.clear()
                    barge_streak = 0
                vad_thr = float(getattr(config, "BARGE_IN_VAD_THRESHOLD", 0.68))
                min_rms = float(getattr(config, "BARGE_IN_MIN_RMS", 0.018))
                if not self._aec_active:
                    vad_thr = max(vad_thr, 0.82)
                    min_rms = max(min_rms, 0.032)
                need_frames = max(3, int(getattr(config, "BARGE_IN_FRAMES", 5)))
                triggered = False
                for prob, f_rms, raw_frame in barge_vad.feed_pcm(data):
                    barge_preroll.append(raw_frame)
                    # Let AEC settle for first 350 ms of playback before counting barge-in frames
                    if active_play_sec < 0.35:
                        continue
                    if prob >= vad_thr and f_rms >= min_rms:
                        barge_streak += 1
                        if barge_streak >= need_frames:
                            triggered = True
                            break
                    else:
                        barge_streak = max(0, barge_streak - 1)
                if triggered:
                    preroll_pcm = b"".join(barge_preroll)
                    barge_streak = 0
                    barge_preroll.clear()
                    barge_vad.reset()
                    was_playing = False
                    vad_hangover = 0
                    wake.Reset()
                    try:
                        self.on_barge_in(preroll_pcm)
                    except Exception as e:
                        self.status("error", str(e))
                    self._drain()
                # Never run heavy Vosk decoding while Delilah is actively speaking
                continue
            elif was_playing:
                was_playing = False
                barge_streak = 0
                barge_preroll.clear()

            wake_ring.append(data)
            # Fast integer energy pre-gate + Silero VAD gate ahead of Vosk: 0% ONNX/Kaldi CPU in silence
            if vad_hangover <= 0:
                arr16 = np.frombuffer(data, dtype=np.int16)
                if arr16.size and int(np.max(np.abs(arr16))) < 120:
                    idle_preroll.append(data)
                    continue
            voiced = any(prob >= 0.22 and f_rms >= 0.0038 for prob, f_rms, _ in idle_vad.feed_pcm(data))
            if voiced:
                if vad_hangover == 0:
                    wake_partial_seen = ""   # new utterance
                    if idle_preroll:
                        wake.AcceptWaveform(b"".join(idle_preroll))
                        idle_preroll.clear()
                vad_hangover = 20
            else:
                idle_preroll.append(data)
                if vad_hangover <= 0:
                    continue
                vad_hangover -= 1

            if wake.AcceptWaveform(data):
                _handle_wake_result(_rescue_bare_wake(json.loads(wake.Result()), wake_partial_seen))
                wake_partial_seen = ""
                vad_hangover = 0
                idle_vad.reset()
            else:
                if not wake_partial_seen and (vad_hangover % 4 == 0):
                    part_words = json.loads(wake.PartialResult()).get("partial", "").split()
                    heard_name = config.called_name(" ".join(part_words))
                    if heard_name:
                        wake_partial_seen = heard_name
                if vad_hangover == 0:
                    res = json.loads(wake.FinalResult())
                    wake.Reset()
                    idle_vad.reset()
                    _handle_wake_result(_rescue_bare_wake(res, wake_partial_seen))
                    wake_partial_seen = ""

    def on_barge_in(self, preroll_pcm: bytes):
        """Interrupt Delilah mid-sentence when user starts speaking, capturing seamless command."""
        stop_speaking(clear_queue=True)
        self._followup_until = 0.0
        self.cmd.prewarm()
        with self._capture_lock:
            self.status("listening", "Listening…")
            try:
                import browser_client
                browser_client.push_voice_state("listening", "Listening…")
            except Exception:
                pass
            # Drain queued frames sequentially into initial_pcm so zero words between trigger & lock are lost
            extra = []
            while not self.q.empty():
                try:
                    extra.append(self.q.get_nowait())
                except queue.Empty:
                    break
            seed_pcm = preroll_pcm + b"".join(extra)
            cmd = self._capture_command(timeout_sec=2.5, initial_pcm=seed_pcm)
        try:
            import browser_client
            browser_client.push_voice_state("idle", "")
        except Exception:
            pass
        if not cmd:
            self.status("idle", IDLE_TEXT)
            return
        if _is_reply_echo(cmd, self.cmd.last_reply):
            print(f"[barge-in] Ignored speaker echo: {cmd!r}", flush=True)
            self.status("idle", IDLE_TEXT)
            return
        clean = re.sub(r"[?.!,]+$", "", cmd.strip().lower())
        if _BARGE_STOP_RE.fullmatch(clean) or any(c == clean for c in config.CANCEL_PHRASES):
            if self.cmd.tasks and self.cmd.tasks.has_running():
                self.cmd.tasks.cancel_all()
            self.status("idle", "Stopped — standing by")
            return
        print(f"[barge-in] Interrupted with command: {cmd!r}", flush=True)
        self.cmd.handle_voice(cmd)

    def on_wake(self):
        self._followup_until = 0.0
        self.cmd.prewarm()
        if self.cmd.tasks:
            self.cmd.tasks.set_listening(True)
            # Listening (P1) preempts passive read-only tasks (P3) while keeping active generative tasks (P2) running
            self.cmd.tasks.cancel_lower_than(PRIORITY_GENERATIVE)
        try:
            with self._capture_lock:
                play_wake_reply()
                self.status("listening", "Listening…")
                try:
                    import browser_client
                    browser_client.push_voice_state("listening", "Listening…")
                except Exception:
                    pass
                wait_until_silent(0.40)
                self._drain()
                cmd = self._capture_command(timeout_sec=config.COMMAND_TIMEOUT_SEC)
        finally:
            if self.cmd.tasks:
                self.cmd.tasks.set_listening(False)
        try:
            import browser_client
            browser_client.push_voice_state("idle", "")
        except Exception:
            pass
        if self.abort_ev.is_set():             # Stop was pressed: say nothing, not even "I didn't catch that"
            self.abort_ev.clear()
            self.status("idle", "Stopped")
            return
        self.cmd.handle_voice(cmd)

    def ask(self, question: str) -> str:
        """Speak a clarifying question, then capture the free-form spoken answer."""
        if not self._capture_lock.acquire(timeout=4):
            return ""
        self._mic_busy.set()
        try:
            time.sleep(0.15)  # let the wake loop release the queue
            play_ui("question")
            time.sleep(0.25)
            speak_async(question)
            time.sleep(0.1)
            wait_until_silent(0.35)
            self._drain()
            self.status("listening", question)
            ans = self._capture_command(timeout_sec=config.ASK_TIMEOUT_SEC)
            ans = strip_wake(ans) if ans else ""
            if ans:
                play_ui("listen_end")
                self.status("thinking", f"“{ans}”")
            return ans
        finally:
            self._drain()
            self._mic_busy.clear()
            self._capture_lock.release()

    def listen_yes_no(self, timeout_sec: float = 5.0) -> bool:
        """Speak the unsure prompt, wait for it to finish, then listen for yes/no."""
        if not self._capture_lock.acquire(blocking=False):
            return False
        self._mic_busy.set()
        try:
            play_unsure_reply()
            wait_until_silent(0.40)
            self._drain()
            yes_words = {"yes", "yeah", "yep", "sure", "please", "do it", "go ahead", "ok", "okay"}
            no_words = {"no", "nope", "nah", "cancel", "never mind", "stop"}
            rec = self.KR(self.model, config.SAMPLE_RATE,
                          json.dumps(sorted(yes_words | no_words) + ["[unk]"]))
            deadline = time.time() + timeout_sec
            while time.time() < deadline:
                if is_speaking():
                    wait_until_silent(0.30)
                    self._drain()
                    continue
                try:
                    data = self.q.get(timeout=0.25)
                except queue.Empty:
                    continue
                if rec.AcceptWaveform(data):
                    t = json.loads(rec.Result()).get("text", "").strip()
                    if any(w in t for w in yes_words):
                        return True
                    if any(w in t for w in no_words):
                        return False
            t = json.loads(rec.FinalResult()).get("text", "").strip()
            return any(w in t for w in yes_words)
        finally:
            self._drain()
            self._mic_busy.clear()
            self._capture_lock.release()


# --------------------------------------------------------------------------
# GUI
# --------------------------------------------------------------------------
def main_gui():
    import win_platform
    lock_path = (
        paths.cache("voice-assistant.lock")
        if sys.platform == "win32"
        else paths.Path(os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "voice-assistant.lock"))
    )
    lock = win_platform.acquire_instance_lock(lock_path)
    if lock is None:
        print("Already running.")
        sys.exit(0)
    lock.seek(0)
    lock.truncate(0)
    lock.write(f"{os.getpid()}\n")
    lock.flush()

    from PyQt6.QtCore import QObject, Qt, pyqtSignal, QTimer
    from PyQt6.QtWidgets import QApplication
    from avatar import FloatingAvatar, get_engine
    from overlay import Overlay

    class Bus(QObject):
        sig = pyqtSignal(str, str)
        tasks_sig = pyqtSignal(object, object)
        draft_sig = pyqtSignal(object)
        notif_sig = pyqtSignal(object)
        media_sig = pyqtSignal(object)
        vitals_sig = pyqtSignal(object)
        meeting_sig = pyqtSignal(object)
        inbox_sig = pyqtSignal(object)
        auto_sig = pyqtSignal(object)
        news_sig = pyqtSignal(object)
        rec_sig = pyqtSignal(object)
        memo_sig = pyqtSignal(object)
        smart_sig = pyqtSignal(str, object, bool)
        hotkey_sig = pyqtSignal(str)
        identify_sig = pyqtSignal(object)
        avatar_vis_sig = pyqtSignal(bool)
        quit_sig = pyqtSignal()
        pause_sig = pyqtSignal(bool)
    
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    if sys.platform == "darwin":
        # Pill-only process: no Dock icon, and its windows may float over other apps' full-screen Spaces
        import mac_platform
        mac_platform.make_accessory_app()
    ov = Overlay()
    floating_av = FloatingAvatar()
    bus = Bus()
    revert = QTimer()
    revert.setSingleShot(True)
    _last_log_state = {"state": ""}

    def _on_revert_idle():
        if is_speaking():
            revert.start(1500)
            return
        st = "paused" if ov.paused else "idle"
        tx = "Paused" if ov.paused else IDLE_TEXT
        ov.set_status(st, tx)
        floating_av.set_state(st, tx)

    revert.timeout.connect(_on_revert_idle)

    def on_status(state, text):
        sound_mixer.set_ducked(state in ("listening", "speaking"))
        ov.set_status(state, text)
        floating_av.set_state(state, text)
        if state != "speaking" or _last_log_state["state"] != "speaking":
            print(f"[{state}] {text}", flush=True)
        _last_log_state["state"] = state
        if state in ("done", "error") or (state == "idle" and text != IDLE_TEXT):
            revert.start(3000)
        else:
            revert.stop()

    bus.sig.connect(on_status)
    bus.tasks_sig.connect(ov.set_tasks)
    bus.draft_sig.connect(ov.offer_draft)
    bus.notif_sig.connect(ov.offer_notification)
    bus.media_sig.connect(ov.set_media_info)
    bus.vitals_sig.connect(ov.set_vitals_info)
    bus.meeting_sig.connect(ov.set_meeting_info)
    bus.inbox_sig.connect(ov.set_inbox_info)
    bus.auto_sig.connect(ov.set_automation_info)
    bus.news_sig.connect(ov.set_news_info)
    bus.rec_sig.connect(ov.set_rec_info)
    bus.memo_sig.connect(ov.set_memo_info)
    bus.smart_sig.connect(ov.set_smart_widget)

    import smart_widgets
    clip_ring = smart_widgets.ClipboardRing()
    drop_shelf = smart_widgets.DropShelf()
    book_player = smart_widgets.PillBookPlayer(on_change=lambda d: bus.smart_sig.emit("reader", d, False))
    screen_lens = smart_widgets.ScreenLens(on_change=lambda d: bus.smart_sig.emit("lens", d, False))
    sound_mixer = smart_widgets.FocusSoundMixer(on_change=lambda d: bus.smart_sig.emit("sound", d, False))

    _active_id_modal = {"dlg": None}

    def _open_identify_modal(info: dict):
        if _active_id_modal["dlg"] is not None:
            return
        from contact_modal import IdentifyContactDialog
        dlg = IdentifyContactDialog(
            sender_name=info.get("sender", ""),
            platform=info.get("platform", "whatsapp"),
            snippet=info.get("snippet", ""),
        )
        _active_id_modal["dlg"] = dlg

        def _cleanup(*_):
            _active_id_modal["dlg"] = None

        def _saved(name: str, rel: str):
            msg = f"Saved {name}" + (f" ({rel})" if rel else "") + " to your contacts."
            bus.sig.emit("done", msg)

        dlg.contact_saved.connect(_saved)
        dlg.finished.connect(_cleanup)
        dlg.show()

    bus.identify_sig.connect(_open_identify_modal)
    status = bus.sig.emit

    decisions.start_server()
    import atexit
    atexit.register(decisions.stop_server)
    atexit.register(sound_mixer.stop)
    def _on_task_timeout(item):
        if item.priority == PRIORITY_GENERATIVE:
            short_title = (item.title or "that action")[:60]
            msg = (
                f"I couldn't finish {short_title} within 60 seconds — "
                "it may be due to limited permissions, a slow network, heavy load, "
                "or I am not yet capable of doing that."
            )
            bus.sig.emit("error", msg)
            queue_speak(msg, priority=2)

    task_mgr = TaskManager(
        on_change=bus.tasks_sig.emit,
        max_workers=3,
        task_timeout_sec=60.0,
        on_timeout=_on_task_timeout,
    )
    commander = Commander(status, on_quit=bus.quit_sig.emit, on_pause=bus.pause_sig.emit,
                          task_mgr=task_mgr)
    listener = Listener(status, commander)
    commander.is_user_busy_cb = lambda: listener._mic_busy.is_set() or listener.dictating
    __import__("quiet").dictating_fn = lambda: listener.dictating

    def _quiet_catch_up():
        """Once the meeting or note-taking ends, show what was held back in one line. Not spoken."""
        import quiet
        while True:
            time.sleep(5)
            try:
                quiet.sync_banners()
                if quiet._held and not quiet.active():
                    time.sleep(8)                       # let the meeting wrap-up message go first
                    if quiet.active():
                        continue
                    items = quiet.take()
                    if not items:
                        continue
                    text = items[0][1] if len(items) == 1 else \
                        "While you were busy: " + "  ·  ".join(f"{t}: {m}" for t, m in items)
                    bus.sig.emit("done", text)
                    commander._notify("While you were busy" if len(items) > 1 else items[0][0],
                                      "\n".join(m for _, m in items)[:400])
            except Exception as e:
                print(f"[quiet] catch-up failed: {e}", flush=True)
    threading.Thread(target=_quiet_catch_up, daemon=True, name="quiet-catch-up").start()
    commander.confirm_search = listener.listen_yes_no
    commander.ask_cb = listener.ask

    def _offer_draft(info: dict):
        return

    commander.draft_offer_cb = _offer_draft
    commander.skills.draft_offer_cb = _offer_draft
    commander.notif_offer_cb = bus.notif_sig.emit
    commander.identify_contact_cb = bus.identify_sig.emit
    commander.on_followup = listener.arm_followup
    commander.clear_followup = listener.clear_followup
    commander.on_dictate_mode = listener.set_dictating

    def on_pause(p):
        ov.paused = p
        listener.paused = p
        status("paused", "Paused") if p else status("idle", IDLE_TEXT)
        threading.Thread(target=__import__("quiet").sync_banners, daemon=True).start()

    bus.pause_sig.connect(on_pause)
    bus.quit_sig.connect(lambda: QTimer.singleShot(500, app.quit))
    ov.pause_toggled.connect(on_pause)
    ov.clear_tasks_requested.connect(task_mgr.clear_finished)

    def stop_task(task_id: int):
        """Red stop button on one task: cancel it, silence Delilah, confirm with a soft sound."""
        if task_mgr.cancel(task_id):
            stop_speaking()
            play_ui("dismiss")
            if not task_mgr.has_running():
                listener.clear_followup()
                status("idle", "Stopped")

    def stop_all():
        hearing = listener.capturing
        if hearing:
            listener.abort_ev.set()            # ends listening now; a transcription in progress is discarded
        if hearing or task_mgr.has_running() or is_speaking() or ov.state in ("thinking", "searching", "warming"):
            commander.abort_all(silent=True)
            play_ui("dismiss")
            status("idle", "Stopped")

    ov.stop_task_requested.connect(stop_task)
    ov.stop_all_requested.connect(stop_all)
    ov.quit_requested.connect(app.quit)
    ov.hub_requested.connect(lambda: commander._open_hub())

    # Avatar mode persistence (~/.config/delilah/avatar_mode.txt) + wiring
    from pathlib import Path
    _av_mode_file = paths.config("avatar_mode.txt")

    def _apply_avatar_mode(mode: str):
        m = (mode or "both").strip().lower()
        if m not in ("both", "floating", "pill", "orb"):
            m = "both"
        config.AVATAR_MODE = m
        try:
            _av_mode_file.parent.mkdir(parents=True, exist_ok=True)
            _av_mode_file.write_text(m, encoding="utf-8")
        except Exception:
            pass
        if m in ("both", "floating") and get_engine().available():
            floating_av.show()
        else:
            floating_av.hide()
        ov.update()
        threading.Thread(target=__import__("quiet").sync_banners, daemon=True).start()

    try:
        if _av_mode_file.exists():
            config.AVATAR_MODE = _av_mode_file.read_text(encoding="utf-8").strip().lower() or config.AVATAR_MODE
    except Exception:
        pass

    ov.avatar_mode_changed.connect(_apply_avatar_mode)
    floating_av.mode_changed.connect(_apply_avatar_mode)
    floating_av.hub_requested.connect(lambda: commander._open_hub())
    floating_av.wake_requested.connect(lambda: ov.set_tucked(False))

    def _set_floating_avatar_visible(show: bool):
        cur = getattr(config, "AVATAR_MODE", "both")
        if show:
            new_mode = cur if cur in ("both", "floating") else "both"
            _apply_avatar_mode(new_mode)
            if get_engine().available():
                get_engine().wake_activity()
                floating_av.setWindowOpacity(1.0)
                floating_av.ensure_on_screen()
                floating_av.setWindowState(floating_av.windowState() & ~Qt.WindowState.WindowMinimized)
                floating_av.showNormal()
                floating_av.show()
                floating_av.raise_()
                floating_av._pin_all_desktops()
                get_engine().trigger_emote("smile", 3.5)
        else:
            new_mode = "orb" if cur == "orb" else "pill"
            _apply_avatar_mode(new_mode)

    bus.avatar_vis_sig.connect(_set_floating_avatar_visible)
    commander.avatar_vis_cb = bus.avatar_vis_sig.emit
    commander.skills.avatar_vis_cb = bus.avatar_vis_sig.emit

    # Sync Overlay & Avatar speaking waveform + visemes with TTS
    import voice as _voice_mod

    def _on_voice_state(st: str, msg: str):
        if st == "speaking" and ov.state in ("idle", "done", "speaking"):
            keep_existing = (
                ov.state in ("done", "speaking")
                and ov.text
                and ov.text != IDLE_TEXT
            )
            txt = ov.text if keep_existing else (msg[:160] or "Speaking…")
            bus.sig.emit("speaking", txt)
        elif st == "idle" and ov.state == "speaking":
            if ov.text and ov.text != IDLE_TEXT and ov.text != "Speaking…":
                bus.sig.emit("done", ov.text)
            else:
                bus.sig.emit("paused" if ov.paused else "idle", "Paused" if ov.paused else IDLE_TEXT)

    _voice_mod.VOICE_STATE_CB = _on_voice_state
    _voice_mod.VOICE_CLAUSE_CB = get_engine().on_clause_start

    # Opt-in Smart Clipboard Assistant Pill (zero auto-LLM/TTS on copy)
    _clip_guard = {"last": ""}

    def _on_clipboard_changed():
        if listener.dictating or ov.paused:
            return
        md = app.clipboard().mimeData()
        if md is not None and md.hasFormat("x-kde-passwordManagerHint"):   # passwords from KeePassXC, Bitwarden…
            return
        txt = (app.clipboard().text() or "").strip()
        if not txt or len(txt) < 2 or len(txt) > 25000 or txt == _clip_guard["last"]:
            return
        _clip_guard["last"] = txt
        commander.last_copied_text = txt
        clip_ring.push(txt)
        bus.smart_sig.emit("clip", clip_ring.snapshot(), False)
        if 25 <= len(txt) <= 8000:
            ov.offer_clipboard(txt)

    app.clipboard().dataChanged.connect(_on_clipboard_changed)

    # Clipboard history is shared with the Hub and the iPhone app: redraw the pill when either changes it.
    _clip_ver = {"v": ""}

    def _clip_sync():
        try:
            v = __import__("clip_history").version()
        except Exception:
            return
        if v != _clip_ver["v"]:
            first = not _clip_ver["v"]
            _clip_ver["v"] = v
            if not first:
                bus.smart_sig.emit("clip", clip_ring.snapshot(), False)
    _clip_timer = QTimer()
    _clip_timer.timeout.connect(_clip_sync)
    _clip_timer.start(2500)
    _clip_sync()

    def _on_clip_action(kind: str):
        txt = (_clip_guard.get("last") or read_clipboard(2500) or app.clipboard().text() or "").strip()
        if kind == "summarize":
            commander.handle("summarize my clipboard")
        elif kind == "explain":
            commander.handle("explain my clipboard")
        elif kind == "open_url" and txt:
            subprocess.Popen(["xdg-open", txt], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            bus.sig.emit("done", "Opened link in browser.")
        elif kind == "convert_money" and txt:
            commander.handle(f"convert {txt} to naira")
        elif kind == "read_aloud":
            if txt:
                bus.sig.emit("speaking", txt[:90])
                threading.Thread(target=lambda: speak_async(txt[:2500], interrupt=True), daemon=True).start()
            else:
                bus.sig.emit("done", "Clipboard is empty.")
        elif kind == "save_kb":
            commander.handle("save what I just copied to my knowledge base")

    ov.clipboard_action.connect(_on_clip_action)

    def _on_draft_action(kind: str, info=None):
        info = info if isinstance(info, dict) else commander._pending_draft
        if kind != "regen":
            commander._pending_draft = None
        if not info or kind == "dismiss":
            return
        if kind == "regen":
            who = info.get("recipient", "sender")
            def _do_regen(_upd=None, _cancel=None):
                res = commander.skills.draft_writing(
                    kind=info.get("kind", "reply"),
                    topic=info.get("topic", ""),
                    recipient=who,
                    auto_copy=False,
                    speak=False,
                    previous_draft=info.get("draft", ""),
                )
                if _cancel and _cancel.is_set():
                    return
                if res.sound == "error" or res.state == "error" or not res.text.strip():
                    bus.sig.emit("error", "Couldn't regenerate draft.")
                    return
                new_draft = res.text.replace("\n\n(Copied to clipboard.)", "").strip()
                new_info = dict(info)
                new_info["draft"] = new_draft
                _offer_draft(new_info)
            task_mgr.submit(f"Regenerate draft: {who}", _do_regen, priority=PRIORITY_GENERATIVE)
            return
        if kind == "copy":
            draft_txt = info.get("draft", "")
            _clip_guard["last"] = draft_txt
            app.clipboard().setText(draft_txt)
            bus.sig.emit("done", "Drafted response copied to clipboard.")
            queue_speak("Copied the drafted response. Ready to paste.", priority=2)
        elif kind == "send":
            bus.sig.emit("thinking", f"Sending via {info.get('channel', 'message')}…")
            def _do_send():
                try:
                    import messenger
                    ok_s, msg_s = messenger.dispatch_reply(
                        info.get("channel", "email"),
                        info.get("recipient", ""),
                        info.get("draft", ""),
                        subject=info.get("subject", "Re: your message"),
                    )
                    bus.sig.emit("done" if ok_s else "error", msg_s)
                    queue_speak(msg_s, priority=2)
                except Exception as e:
                    msg_e = f"Send failed: {e}"
                    bus.sig.emit("error", msg_e)
                    queue_speak(msg_e, priority=2)
            threading.Thread(target=_do_send, daemon=True).start()

    ov.draft_action.connect(_on_draft_action)
    ov.cancel_timer_requested.connect(lambda tid: (commander.timers.cancel(tid), ov.set_timer_info(None)))
    ov.pause_timer_requested.connect(lambda tid, pause: (
        commander.timers.pause(tid) if pause else commander.timers.resume(tid),
        ov.set_timer_info(active_timer_info(time.time()))))
    def _on_media_action(act: str):
        import media as _media
        if act in ("vol_up", "vol_down"):
            commander.skills.volume("up" if act == "vol_up" else "down")
            return
        if act == "source":
            # bring the app / browser window that is playing to the front
            mi = getattr(ov, "_media_info", None) or {}
            ok, msg = _media.raise_player(mi.get("dest"), mi.get("title", ""))
            if not ok:
                bus.sig.emit("error", msg)
            return
        media_control(act)
        bus.media_sig.emit(_media.get_now_playing())
    ov.media_action.connect(lambda act: threading.Thread(target=_on_media_action, args=(act,), daemon=True).start())
    ov.command_submitted.connect(lambda txt: commander.handle(txt))
    ov.focus_timer_requested.connect(lambda secs, lbl: (
        commander.timers.add_in(secs, lbl, kind="timer"),
        ov.set_timer_info(active_timer_info(time.time())),
    ))
    ov.meeting_join_requested.connect(lambda url: subprocess.Popen(
        ["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
    ))

    def _on_shelf_dropped(items: list):
        for it in items:
            if it.get("kind") == "path":
                drop_shelf.add_path(it.get("value", ""))
            elif it.get("kind") == "text":
                drop_shelf.add_text(it.get("value", ""))
        bus.smart_sig.emit("shelf", drop_shelf.snapshot(), True)

    def _run_predict_macro(cmd: str):
        if not cmd:
            return
        if cmd == "__join_rec__":
            mt = ov._meeting_info or {}
            if mt.get("url"):
                subprocess.Popen(["xdg-open", mt["url"]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            commander.skills.start_meeting_notes()
        elif cmd == "__start_rec__":
            commander.skills.start_meeting_notes()
        elif cmd == "__toggle_dnd__":
            ov._toggle_focus_mode()
        elif cmd == "__lens_explain__":
            bus.smart_sig.emit("lens", screen_lens.snapshot(), True)
            threading.Thread(target=lambda: screen_lens.capture(True, "explain"), daemon=True).start()
        elif cmd == "__lens_ocr__":
            bus.smart_sig.emit("lens", screen_lens.snapshot(), True)
            def _ocr_copy():
                res = screen_lens.capture(True, "ocr")
                if res:
                    _clip_guard["last"] = res
                    bus.sig.emit("done", "OCR text copied to clipboard.")
            threading.Thread(target=_ocr_copy, daemon=True).start()
        elif cmd == "__focus_50__":
            commander.timers.add_in(3000, "Deep focus", kind="timer")
            ov.set_timer_info(active_timer_info(time.time()))
        elif cmd == "__focus_25__":
            commander.timers.add_in(1500, "Focus", kind="timer")
            ov.set_timer_info(active_timer_info(time.time()))
        elif cmd == "__sound_toggle__":
            sound_mixer.toggle()
            bus.smart_sig.emit("sound", sound_mixer.snapshot(), True)
        elif cmd == "__read_clip__":
            _on_clip_action("read_aloud")
        elif cmd == "__reader_play__":
            threading.Thread(target=book_player.toggle_play, daemon=True).start()
            bus.smart_sig.emit("reader", book_player.snapshot(), True)
        elif cmd == "__switch_money__":
            bus.smart_sig.emit("money", smart_widgets.money_pulse_snapshot(), True)
        elif cmd == "__memo_start__":
            ov.memo_action.emit("start")
        else:
            commander.handle(cmd)

    def _on_widget_action(wkey: str, akey: str, payload: object):
        if wkey == "clip":
            if akey == "clear":
                clip_ring.clear()
                bus.smart_sig.emit("clip", clip_ring.snapshot(), False)
            elif akey == "open_url" and isinstance(payload, str):
                subprocess.Popen(["xdg-open", payload], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            elif akey in ("copy_fx",) or akey.startswith("pick_"):
                val = str(payload or "")
                if val:
                    _clip_guard["last"] = val
                    app.clipboard().setText(val)
                    clip_ring.push(val)
                    bus.smart_sig.emit("clip", clip_ring.snapshot(), False)
            elif akey == "open_money":
                commander._open_hub("money")
            elif akey == "open_hub":
                commander._open_hub("clipboard")
            elif akey in ("summarize", "explain", "read_aloud", "save_kb"):
                _on_clip_action(akey)
        elif wkey == "shelf":
            if akey == "clear":
                drop_shelf.clear()
                bus.smart_sig.emit("shelf", drop_shelf.snapshot(), False)
            elif akey.startswith("rm_"):
                drop_shelf.remove(int(payload or 0))
                bus.smart_sig.emit("shelf", drop_shelf.snapshot(), False)
            elif akey.startswith("act_") and isinstance(payload, dict):
                k = payload.get("kind", "file")
                p = payload.get("path", "")
                if k == "book" and p:
                    def _load_and_play():
                        if book_player.load_file(p, auto_play=True):
                            bus.smart_sig.emit("reader", book_player.snapshot(), True)
                    threading.Thread(target=_load_and_play, daemon=True).start()
                elif k == "image" and p:
                    screen_lens._last_path = p
                    screen_lens._last_ts = time.time()
                    bus.smart_sig.emit("lens", screen_lens.snapshot(), True)
                    def _img_ocr():
                        ans = screen_lens.analyze("ocr")
                        if ans:
                            _clip_guard["last"] = ans
                    threading.Thread(target=_img_ocr, daemon=True).start()
                else:
                    val = payload.get("text") or p
                    if val:
                        _clip_guard["last"] = val
                        app.clipboard().setText(val)
                        bus.sig.emit("done", f"Copied {payload.get('name', 'item')[:28]}")
        elif wkey == "reader":
            if akey == "toggle":
                threading.Thread(target=book_player.toggle_play, daemon=True).start()
            elif akey == "prev":
                threading.Thread(target=lambda: book_player.step_page(-1), daemon=True).start()
            elif akey == "next":
                threading.Thread(target=lambda: book_player.step_page(1), daemon=True).start()
            elif akey == "speed":
                book_player.cycle_speed()
            elif akey == "hub":
                commander._open_hub("reader")
        elif wkey == "lens":
            if akey == "copy":
                res = (screen_lens.snapshot().get("result") or "").strip()
                if res:
                    _clip_guard["last"] = res
                    app.clipboard().setText(res)
                    bus.sig.emit("done", "Copied Lens result to clipboard.")
            elif akey == "snap_ocr":
                def _do_snap_ocr():
                    ans = screen_lens.capture(True, "ocr")
                    if ans:
                        _clip_guard["last"] = ans
                threading.Thread(target=_do_snap_ocr, daemon=True).start()
            elif akey == "snap_explain":
                threading.Thread(target=lambda: screen_lens.capture(True, "explain"), daemon=True).start()
            elif akey == "full_explain":
                threading.Thread(target=lambda: screen_lens.capture(False, "explain"), daemon=True).start()
        elif wkey == "money":
            if akey == "hub":
                commander._open_hub("money")
            elif akey == "goal_check":
                commander.handle("have I met my financial goals for the week")
            elif akey == "ask":
                commander.handle("how much have I spent today and this month")
            elif akey == "sync":
                def _sync_fin():
                    try:
                        import finance
                        finance.sync(days=3)
                    except Exception:
                        pass
                    bus.smart_sig.emit("money", smart_widgets.money_pulse_snapshot(), False)
                threading.Thread(target=_sync_fin, daemon=True).start()
        elif wkey == "power":
            if akey.startswith("prof_") and isinstance(payload, str):
                def _set_prof():
                    try:
                        import power
                        err = power.set_profile(payload)
                    except Exception as e:
                        err = str(e)
                    if err:
                        bus.sig.emit("error", err)
                    bus.smart_sig.emit("power", smart_widgets.power_guard_snapshot(), False)
                threading.Thread(target=_set_prof, daemon=True).start()
        elif wkey == "predict":
            _run_predict_macro(str(payload or ""))
        elif wkey == "sound":
            if akey == "toggle":
                sound_mixer.toggle()
            elif akey == "level":
                sound_mixer.cycle_level()
            elif akey == "sync":
                sound_mixer.toggle_sync()
            elif akey.startswith("mode_") and isinstance(payload, str):
                sound_mixer.select_mode(payload)
        elif wkey == "net":
            if akey == "ping":
                threading.Thread(
                    target=lambda: bus.smart_sig.emit("net", smart_widgets.net_health_snapshot(ov.paused, listener.capturing), False),
                    daemon=True,
                ).start()
            elif akey == "test_voice":
                speak_async("Delilah audio and voice engine online.", interrupt=True)
            elif akey == "toggle_mic":
                ov._toggle_pause()

    def _on_shelf_zone_dropped(items: list, zone: str):
        if not items or zone == "shelf":
            return
        first = items[0]
        kind, val = first.get("kind", ""), first.get("value", "")
        if zone == "reader" and kind == "path":
            commander.skills.open_book_in_reader(val)
        elif zone == "reader" and kind == "text":
            threading.Thread(target=lambda: speak_async(val[:2500], interrupt=True), daemon=True).start()
        elif zone == "vision" and kind == "path":
            commander.handle(f"describe the image {val}")
        elif zone == "read_aloud":
            if kind == "text":
                threading.Thread(target=lambda: speak_async(val[:2500], interrupt=True), daemon=True).start()
            elif kind == "path":
                commander.handle(f"read aloud {val}")
        elif zone == "summarize":
            commander.handle(f"summarize {val}")

    def _on_orb_tapped():
        if is_speaking():
            stop_speaking(clear_queue=True)
            bus.sig.emit("idle", IDLE_TEXT)
        else:
            listener.trigger_push_to_talk()

    def _on_timer_adjust(tid: int, delta_sec: int):
        try:
            if commander.timers.adjust(tid, int(delta_sec)):
                ov.set_timer_info(active_timer_info(time.time()))
        except Exception:
            pass

    ov.shelf_dropped.connect(_on_shelf_dropped)
    ov.shelf_zone_dropped.connect(_on_shelf_zone_dropped)
    ov.orb_tapped.connect(_on_orb_tapped)
    ov.reply_replay_requested.connect(
        lambda txt: threading.Thread(target=lambda: speak_async(txt[:2500], interrupt=True), daemon=True).start()
    )
    ov.timer_adjust_requested.connect(_on_timer_adjust)
    ov.widget_action.connect(_on_widget_action)

    def _handle_fast_widget_voice(w_act: str) -> str:
        if w_act == "clip_open":
            bus.smart_sig.emit("clip", clip_ring.snapshot(), True)
            return "Here is your clipboard ring."
        if w_act == "shelf_open":
            bus.smart_sig.emit("shelf", drop_shelf.snapshot(), True)
            return "Drop shelf open."
        if w_act in ("sound_brown", "sound_rain", "sound_drone"):
            m = {"sound_brown": "brown", "sound_rain": "rain", "sound_drone": "drone"}[w_act]
            sound_mixer.select_mode(m)
            sound_mixer.start()
            bus.smart_sig.emit("sound", sound_mixer.snapshot(), True)
            return ""
        if w_act == "sound_stop":
            sound_mixer.stop()
            bus.smart_sig.emit("sound", sound_mixer.snapshot(), False)
            return "Focus sound stopped."
        if w_act == "lens_ocr":
            _run_predict_macro("__lens_ocr__")
            return ""
        if w_act in ("power_saver", "power_balanced", "power_perf"):
            prof = {"power_saver": "power-saver", "power_balanced": "balanced", "power_perf": "performance"}[w_act]
            try:
                import power
                msg = power.set_profile(prof)
            except Exception:
                msg = f"Power profile set to {prof}."
            bus.smart_sig.emit("power", smart_widgets.power_guard_snapshot(), True)
            return msg
        if w_act == "fx_rate":
            rate = smart_widgets.get_usd_ngn_rate(True)
            bus.smart_sig.emit("money", smart_widgets.money_pulse_snapshot(), True)
            return f"One US dollar is currently about {int(round(rate)):,} naira."
        if w_act == "book_play":
            threading.Thread(target=book_player.toggle_play, daemon=True).start()
            bus.smart_sig.emit("reader", book_player.snapshot(), True)
            return ""
        if w_act == "book_pause":
            if book_player._ctrl and book_player._ctrl.playing:
                book_player._ctrl.pause()
            bus.smart_sig.emit("reader", book_player.snapshot(), False)
            return "Book paused."
        return ""

    commander.fast_widget_cb = _handle_fast_widget_voice

    def _on_global_hotkey(act: str):
        if act == "wake":
            if ov.tucked:
                ov.set_tucked(False, auto=True)
            ov._switch_view("assistant")
            listener.trigger_push_to_talk()
        elif act == "cmd_bar":
            ov.toggle_command_bar(True)
        elif act == "clip":
            bus.smart_sig.emit("clip", clip_ring.snapshot(), True)
        elif act == "lens":
            _run_predict_macro("__lens_ocr__")

    bus.hotkey_sig.connect(_on_global_hotkey)
    try:
        import mem_governor
        mem_governor.X11GlobalHotkeys(bus.hotkey_sig.emit).start()
    except Exception:
        pass

    def _on_notif_quick(act: str, info: dict):
        if act == "open_source":
            if info.get("kind") == "money":
                commander._open_hub("money")
                return
            def _do_open():
                import notifications as _n_mod
                ok, target = _n_mod.open_notification_source(info, open_hub_fn=commander._open_hub)
                if ok and ov.tucked is False and not ov._notif_offer:
                    bus.sig.emit("idle", IDLE_TEXT)
            threading.Thread(target=_do_open, daemon=True).start()
            return
        if act == "money":
            commander._open_hub("money")
            return
        if act == "open_link":
            url = (info.get("url") or "").strip()
            if url:
                subprocess.Popen(
                    ["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
                )
                bus.sig.emit("done", "Opened link in browser.")
        elif act == "mute_1h":
            if commander.notif_coord:
                commander.notif_coord.mute_for(3600.0)
            bus.sig.emit("done", "Notifications muted for 1 hour.")
        elif act == "read":
            who = (info.get("sender") or info.get("app") or "Sender").strip()
            body = (info.get("body") or info.get("summary") or "").strip()
            msg = f"Message from {who}: {body}" if body else f"Notification from {who}."
            bus.sig.emit("speaking", msg)
            queue_speak(msg, priority=2)

    ov.notif_quick_action.connect(_on_notif_quick)

    # ---- Gmail: live inbox, sorted into Urgent / Important / Updates / Casual / Nonsense ----------
    commander.skills.inbox_cb = bus.inbox_sig.emit

    def _on_inbox_action(kind: str, payload):
        if kind == "open" and payload:
            subprocess.Popen(["xdg-open", str(payload)], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif kind == "hub":
            commander._open_hub(payload or "inbox")

    ov.inbox_action.connect(_on_inbox_action)

    # local command channel: the Hub sends a typed command ("read my email") to this running Delilah,
    # so it shows on the overlay and is spoken here. Unix socket in the user's runtime dir only.
    from PyQt6.QtNetwork import QLocalServer
    cmd_srv = QLocalServer()
    QLocalServer.removeServer("delilah-cmd")
    if cmd_srv.listen("delilah-cmd"):
        def _on_cmd_conn():
            sock = cmd_srv.nextPendingConnection()
            if sock is None:
                return

            def _read(sk=sock):
                txt = bytes(sk.readAll()).decode("utf-8", "replace").strip()
                sk.disconnectFromServer()
                if txt:
                    commander.handle(txt[:500])
            sock.readyRead.connect(_read)
        cmd_srv.newConnection.connect(_on_cmd_conn)

    def _on_new_mail(new: list):
        import mail_triage
        if any(__import__("finance")._match_domain(m.get("from_addr", "").rsplit("@", 1)[-1], __import__("finance").BANKS)
               for m in new):
            _money_kick.set()                       # a bank email: read it now, not in 10 minutes
        import notifications as _nt
        mode = _nt.get_notification_mode()
        policy = (getattr(config, "MAIL_ANNOUNCE", "important") or "important").lower()
        speak_cats = {"off": set(), "urgent": {"urgent"}, "important": {"urgent", "important"},
                      "all": {"urgent", "important", "updates", "casual"}}.get(policy, {"urgent", "important"})
        if mode == "ignore_all" or ov.paused or __import__("quiet").active():
            speak_cats = set()
        elif mode == "only_read_urgent" or __import__("quiet").focusing():
            speak_cats &= {"urgent"}
        order = {c: i for i, c in enumerate(mail_triage.CATEGORIES)}
        hot = sorted([m for m in new if m["category"] in ("urgent", "important")],
                     key=lambda m: (order[m["category"]], -m["ts"]))
        info = mail_triage.overlay_info()
        if hot and __import__("quiet").focusing():
            hot_alert = [m for m in hot if m["category"] == "urgent"]   # focus: only urgent mail pops up
        else:
            hot_alert = hot
        if hot_alert:
            hot = hot_alert
            info["alert"] = True
            info["current"] = hot[0]["uid"]
            info["title"] = f"New {mail_triage.LABELS[hot[0]['category']].lower()} email"
        bus.inbox_sig.emit(info)
        for m in new:
            print(f"[mail] {m['category']:9} {m['from_name'][:30]} | {m['subject'][:70]}", flush=True)
            if m["category"] == "urgent":
                threading.Thread(target=lambda mm=m: __import__("task_planner").create_from_alert(
                    "Gmail", mm["from_name"], f"{mm['subject']}. {mm.get('snippet', '')[:400]}", "urgent",
                    brain=commander.brain, source="email",
                    url=store.extract_url(mm.get("snippet", "")) or mail_triage.gmail_url(mm)), daemon=True).start()
            eng = getattr(commander, "automation_engine", None)
            if eng is not None:
                eng.fire("email", {"from": m["from_name"], "from_addr": m["from_addr"], "subject": m["subject"],
                                   "category": m["category"], "text": m.get("snippet", "")[:500],
                                   "url": mail_triage.gmail_url(m)})
        say = [m for m in hot if m["category"] in speak_cats][:3]
        if not say or listener._mic_busy.is_set() or listener.dictating:
            return
        for m in say:
            lead = "Urgent email" if m["category"] == "urgent" else "New email"
            queue_speak(f"{lead} from {m['from_name']}: {m['subject']}.", priority=4, ui_sound="reminder")
        if len(hot) > len(say):
            queue_speak(f"And {len(hot) - len(say)} more in your inbox.", priority=4)
        mail_triage.mark([m["uid"] for m in say], announced=1)

    # ---- your iPhone over Wi-Fi: Siri shortcuts and the phone page (phone_link.py) ----
    if getattr(config, "PHONE_LINK", True):
        try:
            import phone_link

            def _phone_clip(text: str, device: str = ""):
                """Text copied on (or sent from) the iPhone: into the shared history and onto this laptop's clipboard."""
                import persona
                text = (text or "").strip()
                if not text:
                    return
                clip_ring.push(text, "iphone", device)
                _clip_guard["last"] = text          # the laptop clipboard change that follows is the same item
                persona.copy_to_clipboard(text)
                bus.smart_sig.emit("clip", clip_ring.snapshot(), False)

            def _phone_share(text: str):
                import persona
                _clip_guard["last"] = text.strip()
                clip_ring.push(text, "iphone")
                persona.copy_to_clipboard(text)
                bus.sig.emit("done", f"From your iPhone (copied): {text[:300]}")
                store.log_event("phone_share", text[:120])

            def _phone_state(st: dict, raw: dict):
                place = str(raw.get("place") or "").strip()
                store.log_event("phone_checkin", json.dumps({k: raw.get(k) for k in ("battery", "charging", "place")})[:200])
                eng = getattr(commander, "automation_engine", None)
                if eng is not None:
                    eng.fire("phone", {"place": place, "battery": str(raw.get("battery") or ""),
                                       "charging": str(raw.get("charging") or ""), "text": place})

            _got = {"names": [], "timer": None}
            _got_lock = threading.Lock()

            def _got_flush():
                with _got_lock:
                    names, _got["names"], _got["timer"] = _got["names"], [], None
                if not names:
                    return
                folder = str(phone_link.inbox_dir())
                msg = (f"Got {names[0]} from your iPhone" if len(names) == 1
                       else f"Got {len(names)} files from your iPhone")
                bus.sig.emit("done", f"{msg}. In {folder.replace(str(Path.home()), '~')}.")
                store.log_event("phone_files", f"{len(names)}: " + ", ".join(names)[:160])
                if not __import__("quiet").active():
                    try:
                        subprocess.Popen(["notify-send", "-a", "Delilah", "-i", "phone", msg,
                                          "Saved in Downloads › From iPhone"],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    except OSError:
                        pass

            def _phone_received(path, text: str):
                if text:                                    # shared text: straight to the clipboard
                    _phone_share(text)
                with _got_lock:
                    _got["names"].append(Path(path).name)
                    if _got["timer"] is None:               # a burst of photos -> one message
                        _got["timer"] = threading.Timer(4.0, _got_flush)
                        _got["timer"].daemon = True
                        _got["timer"].start()

            phone_link.start(ask=commander.ask_from_phone, share=_phone_share, phone=_phone_state,
                             received=_phone_received, clip=_phone_clip)
        except Exception as e:
            print(f"[phone] link not started: {e}", flush=True)

    # ---- your iPhone over Bluetooth: its notifications and calls (phone_ble.py), when switched on in the Hub ----
    def _iphone_notification(item: dict):
        commander._on_notification(item)

    def _iphone_call(item):
        import quiet
        if item is None:
            bus.sig.emit("idle", "")
            return
        who = item.get("summary") or "Someone"
        line = f"{who} is calling on your iPhone. Say “answer” or “decline”."
        store.log_event("iphone_call", who[:80])
        if quiet.active(urgent=True) or ov.paused:          # in a meeting: on the pill only, no voice
            bus.sig.emit("done", line)
            return
        queue_speak(f"{who} is calling.", priority=1, ui_sound="reminder", on_start=lambda: bus.sig.emit("done", line))

    def _iphone_loop():
        started = False
        while True:
            try:
                want = getattr(config, "IPHONE_BLUETOOTH", True) and store.get_setting("iphone_bt", "") == "1"
                if want and not started:
                    import phone_ble
                    phone_ble.start(_iphone_notification, _iphone_call)
                    started = True
                    print("[iphone] Bluetooth link on", flush=True)
                elif not want and started:
                    import phone_ble
                    phone_ble.stop()
                    started = False
                    store.set_setting("iphone_bt_state", "")
                    print("[iphone] Bluetooth link off", flush=True)
            except Exception as e:
                print(f"[iphone] {e!r}", flush=True)
            time.sleep(5)
    threading.Thread(target=_iphone_loop, daemon=True, name="iphone-switch").start()

    # ---- automations: "when <trigger>, do <actions>" (Hub → Automations, or "create an automation") ----
    commander.skills.automation_cb = bus.auto_sig.emit
    if getattr(config, "AUTOMATIONS", True):
        try:
            import automations as _auto

            def _auto_say(text: str):
                if commander._held("Automation", text):
                    return
                queue_speak(text, priority=4, on_start=lambda t=text: bus.sig.emit("done", t))

            auto_engine = _auto.Engine(
                run_command=lambda t: commander.handle(t),
                say=_auto_say,
                notify=lambda title, body: commander._notify(title, body),
                open_target=lambda t: commander.handle(f"open {t}"),
            )
            commander.automation_engine = auto_engine
            commander.skills.automation_engine = auto_engine
            auto_engine.start()
        except Exception as e:
            print(f"[automation] engine not started: {e}", flush=True)

    # ---- time-sensitive tasks: spoken reminders as due times approach ----------------------------
    def _task_remind(text: str, task: dict):
        if ov.paused:
            return
        urgent = task.get("priority") == "urgent"
        if commander._held("Urgent task" if urgent else "Task due", text, urgent=urgent):
            return
        queue_speak(text, priority=4 if urgent else 5, ui_sound="reminder",
                    on_start=lambda t=text: bus.sig.emit("done", t))
        commander._notify("Task due" if not urgent else "Urgent task", text, urgent=urgent)
        store.log_event("todo_reminder", text[:120])

    # meeting notes: offers when a meeting starts, live captions on the pill, notes when it ends
    import meetings as _meetings

    def _on_meeting_state_push(info):
        if isinstance(info, dict) and info.get("state") == "recording":
            listener._followup_until = 0.0
            listener.dictating = False
            if listener.capturing:
                listener.abort_ev.set()
        bus.rec_sig.emit(info)

    commander.skills.meeting_cb = _on_meeting_state_push
    _offer = {}

    def _meeting_done(mid: int):
        m = _meetings.get(mid) or {}
        if m.get("status") == "ready":
            n = m.get("notes") or {}
            mine = [a for a in n.get("actions", []) if _meetings._is_mine(a.get("owner", ""))]
            summ = f"{len(n.get('decisions', []))} decisions · {len(n.get('actions', []))} action items"
            if not _meetings.recording():
                bus.rec_sig.emit({"state": "ready", "id": mid, "title": m.get("title"), "summary": summ})
            commander._notify("Meeting notes ready", f"{m.get('title')}: {summ}")
            if not ov.paused and not _meetings.recording():
                extra = f" You have {len(mine)} action item{'s' if len(mine) != 1 else ''}." if mine else ""
                queue_speak(f"Your notes for {m.get('title')} are ready.{extra}", priority=4)
        else:
            commander._notify("Meeting notes failed", f"{m.get('title')}: {m.get('error') or 'unknown error'}")
            if not _meetings.recording():
                bus.rec_sig.emit(None)

    commander.skills.meeting_done_cb = _meeting_done

    def _meeting_progress_loop():
        while True:
            time.sleep(3)
            try:
                if _meetings.recording():
                    continue
                busy = [m for m in _meetings.all_meetings(5) if m["status"] in ("transcribing", "writing")]
                if busy:
                    m = busy[0]
                    bus.rec_sig.emit({"state": "processing", "id": m["id"], "title": m["title"],
                                      "progress": m["progress"] or 0, "stage": m["stage"] or ""})
            except Exception:
                pass

    threading.Thread(target=_meeting_progress_loop, daemon=True, name="meeting-progress").start()

    def _on_meeting_action(key: str):
        if key in ("start", "start_in_person"):
            mode = "in_person" if key == "start_in_person" else _offer.get("mode", "online")
            threading.Thread(target=lambda: commander.skills.start_meeting_notes(
                mode, _offer.get("title", ""), _offer.get("attendees", "")), daemon=True).start()
        elif key == "mark":
            _meetings.mark("")
        elif key == "pause":
            rec = _meetings.current()
            if rec is not None:
                _meetings.pause(not rec.paused)
        elif key == "stop":
            threading.Thread(target=commander.skills.stop_meeting_notes, daemon=True).start()
        elif key == "open":
            commander._open_hub("meetings")
            if not _meetings.recording():
                bus.rec_sig.emit(None)
        elif key == "dismiss":
            bus.rec_sig.emit(_meetings.status_info() and dict(_meetings.status_info(), state="recording"))

    ov.meeting_action.connect(_on_meeting_action)

    # money: bank alerts -> transactions; balances; subscription reminders (all local)
    import finance as _finance
    _money_kick = threading.Event()

    def _money_pill(tx: dict):
        acc = next((a for a in _finance.accounts() if a["key"] == tx["account"]), None)
        bal = acc["current"] if acc else None
        low = bool(acc and acc.get("low_alert") and bal is not None and bal < acc["low_alert"])
        sign = "Sent" if tx["direction"] == "out" else "Received"
        prep = "to" if tx["direction"] == "out" else "from"
        bits = [tx["category"]]
        if bal is not None:
            bits.insert(0, f"Balance {_finance.fmt(bal, acc['currency'])}")
        if low:
            bits.insert(0, "Below your warning level")
        bus.notif_sig.emit({"id": f"money:{tx.get('id')}", "kind": "money", "app": tx["account_name"],
                            "sender": f"{sign} {_finance.fmt(tx['amount'], tx['currency'])} {prep} {tx['party'] or '—'}",
                            "body": "  ·  ".join(bits), "urgency": "important" if low else "normal", "url": ""})

    import power as _power

    def _deliver_weekly_goal_reminder(force: bool = False):
        try:
            rem = _finance.check_weekly_goal_reminder(force=force)
            if not rem or not rem.get("title"):
                return
            commander._notify(rem["title"], rem["body"])
            bus.notif_sig.emit({
                "id": f"goal:{rem['slot']}",
                "kind": "money",
                "app": "Financial Goals",
                "sender": rem["title"],
                "body": rem["body"],
                "urgency": "important",
                "url": "",
            })
            if rem.get("spoken") and not ov.paused:
                import quiet as _q
                if force or not _q.should_hold("normal"):
                    queue_speak(rem["spoken"], priority=3)
        except Exception as e:
            print(f"[money] weekly goal reminder: {e}", flush=True)

    def _money_loop():
        first = not store.get_setting("fin_last_sync", "")
        while True:
            try:
                on_batt = _power.defer_heavy()
                new = _finance.sync(days=120 if first and not on_batt else 3)
                fresh = [t for t in new if time.time() - t["ts"] < 3 * 3600] if not first else []
                for t in fresh[-3:]:                  # only alerts from the last few hours, at most three
                    _money_pill(t)
                    print(f"[money] {t['direction']} {t['amount']:,.0f} {t['party']} ({t['account_name']})", flush=True)
                first = first and on_batt            # the deep look-back still happens once plugged in
                # subscriptions: remind 3 days before and on the day, once each
                for sub in _finance.subscriptions():
                    dl = sub["days_left"]
                    if dl is None or dl > 3 or (sub["reminded_for"] or 0) == round(sub["next_due"]) + (dl == 0):
                        continue
                    if dl in (3, 0) or (dl < 3 and not sub["reminded_for"]):
                        amt = f" ({_finance.fmt(sub['amount'], sub['currency'])})" if sub["amount"] else ""
                        when_ = "today" if dl == 0 else "tomorrow" if dl == 1 else f"in {dl} days"
                        commander._notify("Subscription due", f"{sub['name']}{amt} renews {when_}.")
                        bus.notif_sig.emit({"id": f"sub:{sub['id']}:{dl}", "kind": "money", "app": "Subscriptions",
                                            "sender": f"{sub['name']} renews {when_}", "body": amt.strip(" ()") or
                                            "Check you have enough in the account it's paid from.",
                                            "urgency": "important" if dl == 0 else "normal", "url": ""})
                        with store.db() as con:
                            con.execute("UPDATE fin_subs SET reminded_for=? WHERE id=?",
                                        (round(sub["next_due"]) + (dl == 0), sub["id"]))
                _deliver_weekly_goal_reminder()
            except Exception as e:
                print(f"[money] sync: {e}", flush=True)
            _money_kick.wait(1800 if _power.defer_heavy() else 600)
            _money_kick.clear()
            time.sleep(20)                            # let Gmail settle a burst of alerts

    if getattr(config, "MONEY_WATCH", True):
        threading.Thread(target=_money_loop, daemon=True, name="money").start()

    # voice memos: Music/memo/<title>/ (audio + transcript)
    import memos as _memos
    commander.skills.memo_cb = bus.memo_sig.emit
    try:
        _memos.cleanup_stale()
    except Exception as e:
        print(f"[memo] cleanup: {e}", flush=True)

    def _memo_done(res: dict):
        if res.get("state") == "saved":
            commander._notify("Memo saved", f"{res['title']}  ·  Music/memo")
            if not ov.paused:
                queue_speak(f"Saved your memo, {res['title']}.", priority=4)
        else:
            commander._notify("Memo not saved", res.get("error") or "Something went wrong.")
    commander.skills.memo_done_cb = _memo_done

    def _on_memo_action(key: str):
        sk_ = commander.skills
        if key == "start":
            r = sk_.start_voice_memo()
            if r.state == "error" or not _memos.recording():
                bus.sig.emit("error" if r.state == "error" else "done", r.text)
        elif key == "pause":
            rec = _memos._current
            if rec is not None:
                _memos.pause(not rec.paused)
        elif key == "stop":
            sk_.stop_voice_memo()
        elif key == "discard":
            sk_.discard_voice_memo()
        elif key in ("open", "play"):
            info = getattr(ov, "_memo_info", None) or {}
            target = info.get("audio" if key == "play" else "folder")
            if target:
                subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
            if key == "open":
                bus.memo_sig.emit(None)
        elif key == "dismiss":
            bus.memo_sig.emit(_memos.status_info())
    ov.memo_action.connect(lambda k: threading.Thread(target=_on_memo_action, args=(k,), daemon=True).start())

    def _offer_notes(info: dict):
        if ov.paused:
            return
        _offer.clear()
        _offer.update(info)
        bus.rec_sig.emit(dict(info, state="offer"))
        try:
            play_ui("calendar")
        except Exception:
            pass

    def _auto_stop():
        print("[meeting] call ended: writing the notes", flush=True)
        commander.skills.stop_meeting_notes()

    try:
        _meetings.MeetingWatcher(_offer_notes, _auto_stop).start()
        _meetings.resume_unfinished(commander.brain, _meeting_done)
    except Exception as e:
        print(f"[meeting] watcher not started: {e}", flush=True)

    # news: morning (07:00, or when you first use the laptop), noon, evening + the day in summary
    commander.skills.news_cb = bus.news_sig.emit
    commander.skills.brain = commander.brain
    if getattr(config, "NEWS", True):
        try:
            import news as _news
            from voice import is_speaking as _is_speaking

            def _news_can_speak() -> bool:
                # never talk over you, a reply, or while you've paused her
                return (not ov.paused and ov.state in ("idle", "done") and not _is_speaking()
                        and not __import__("quiet").active())

            def _news_deliver(kind: str):
                print(f"[news] playing the {kind} edition", flush=True)
                store.log_event("news_edition", kind)
                try:
                    commander.skills.read_news(kind=kind, auto=True)
                except Exception as e:
                    print(f"[news] {kind} failed: {e}", flush=True)

            _news.NewsScheduler(_news_deliver, _news_can_speak, brain=commander.brain).start()
        except Exception as e:
            print(f"[news] scheduler not started: {e}", flush=True)

    try:
        import task_planner
        task_planner.TaskReminder(_task_remind).start()
    except Exception as e:
        print(f"[tasks] reminders not started: {e}", flush=True)

    if getattr(config, "MAIL_WATCH", True):
        try:
            import mail_triage
            mail_watcher = mail_triage.MailWatcher(
                on_new=_on_new_mail,
                on_change=lambda: bus.inbox_sig.emit(dict(mail_triage.overlay_info(), passive=True)))
            mail_watcher.start()
        except Exception as e:
            print(f"[mail] watcher not started: {e}", flush=True)

    def _pill_telemetry_loop():
        import gcal, media, sysmon
        last_cal = 0.0
        last_slow = 0.0
        last_net = 0.0
        last_sys = 0.0
        top = ""
        try:
            bus.smart_sig.emit("shelf", drop_shelf.snapshot(), False)
            bus.smart_sig.emit("reader", book_player.snapshot(), False)
            bus.smart_sig.emit("lens", screen_lens.snapshot(), False)
            bus.smart_sig.emit("sound", sound_mixer.snapshot(), False)
            threading.Thread(target=lambda: smart_widgets.get_usd_ngn_rate(True), daemon=True).start()
        except Exception:
            pass
        while True:
            now_t = time.time()
            if not ov.tucked:
                try:
                    bus.media_sig.emit(media.get_now_playing())
                except Exception:
                    pass
            if now_t - last_sys >= (10.0 if not ov.tucked else 25.0):
                last_sys = now_t
                try:
                    snap = sysmon.snapshot(0.06)
                    top = snap["top_cpu"][0]["name"] if snap.get("top_cpu") else ""
                    bus.vitals_sig.emit({
                        "cpu": snap.get("cpu_pct", 0.0),
                        "mem_used": snap.get("mem_used_gb", 0.0),
                        "mem_total": snap.get("mem_total_gb", 15.0),
                        "mem_pct": snap.get("mem_pct", 0.0),
                        "top": top,
                        "top_mem": [{"name": t["name"], "mb": t["mem_mb"]} for t in snap.get("top_mem", [])[:3]],
                        "load": snap.get("load_1m", 0.0), "ncpu": snap.get("ncpu", 8),
                    })
                except Exception:
                    pass
            try:
                bus.smart_sig.emit("power", smart_widgets.power_guard_snapshot(top), False)
                if not ov.tucked:
                    bus.smart_sig.emit(
                        "predict",
                        smart_widgets.predict_context_snapshot(clip_ring.snapshot(), ov._meeting_info, book_player.snapshot()),
                        False,
                    )
            except Exception:
                pass
            if now_t - last_net >= 20.0:
                last_net = now_t
                try:
                    listener.reap_idle_models()
                except Exception:
                    pass
            if now_t - last_slow >= 60.0:
                last_slow = now_t
                try:
                    bus.smart_sig.emit("money", smart_widgets.money_pulse_snapshot(), False)
                    _deliver_weekly_goal_reminder()
                    if not book_player._ctrl or not book_player._ctrl.playing:
                        bus.smart_sig.emit("reader", book_player.snapshot(), False)
                except Exception:
                    pass
            if now_t - last_cal >= 30.0:
                last_cal = now_t
                try:
                    evs = gcal.list_events(now_t, now_t + 1800)
                    upcoming = [e for e in evs if not e.get("all_day") and e.get("start", 0) > now_t]
                    if upcoming:
                        ev0 = upcoming[0]
                        mins = max(1, int((ev0["start"] - now_t) // 60))
                        blob = f"{ev0.get('location', '')} {ev0.get('title', '')} {ev0.get('description', '')}"
                        m_url = re.search(r"https?://[^\s<>\"')]+", blob, re.I)
                        bus.meeting_sig.emit({"title": ev0.get("title", "Meeting"), "minutes": mins, "url": m_url.group(0) if m_url else ""})
                    else:
                        bus.meeting_sig.emit(None)
                except Exception:
                    pass
            time.sleep(6.0 if not ov.tucked else 15.0)

    threading.Thread(target=_pill_telemetry_loop, daemon=True, name="delilah-pill-telemetry").start()

    # Local 0.5ms Unix domain command bus (powers instant `--text` CLI & Hub quick-commands without cold imports)
    def _cmd_socket_server():
        def _dispatch_req(req: dict) -> dict:
            cmd_txt = strip_wake(str(req.get("cmd") or "").strip())
            do_speak = bool(req.get("speak", False))
            events: list[tuple[str, str]] = []
            final_reply = {"text": ""}

            def _ipc_emit(st: str, tx: str):
                events.append((st, tx))
                if tx and st in ("done", "error", "speaking", "alarm"):
                    final_reply["text"] = tx
                bus.sig.emit(st, tx)

            if cmd_txt == "__refresh_money_pulse__":
                bus.smart_sig.emit("money", smart_widgets.money_pulse_snapshot(), False)
                _deliver_weekly_goal_reminder()
                return {"ok": True, "reply": "Refreshed.", "events": []}
            if cmd_txt:
                import voice as _vm
                if not do_speak:
                    _vm.set_silent(True)
                try:
                    commander._tl.cancel_ev = threading.Event()
                    commander._run_and_log(cmd_txt, _ipc_emit)
                finally:
                    if not do_speak:
                        _vm.set_silent(False)
            return {
                "ok": True,
                "reply": final_reply["text"] or commander.last_reply or "Done.",
                "events": events,
            }

        if sys.platform == "win32":
            import win_platform
            win_platform.start_cmd_bus_tcp(_dispatch_req)
            return

        import socket as _sock
        sock_path = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "delilah-cmd.sock")
        try:
            if os.path.exists(sock_path):
                os.unlink(sock_path)
        except OSError:
            pass
        srv = _sock.socket(_sock.AF_UNIX, _sock.SOCK_STREAM)
        try:
            srv.bind(sock_path)
            os.chmod(sock_path, 0o600)
            srv.listen(8)
        except OSError as e:
            print(f"[ipc] cmd socket unavailable: {e}", flush=True)
            return

        def _serve_client(conn):
            try:
                conn.settimeout(5.0)
                raw = b""
                while b"\n" not in raw and len(raw) < 16384:
                    ch = conn.recv(4096)
                    if not ch:
                        break
                    raw += ch
                req = json.loads(raw.decode("utf-8", errors="ignore").strip() or "{}")
                conn.sendall(json.dumps(_dispatch_req(req)).encode("utf-8"))
            except Exception as e:
                try:
                    conn.sendall(json.dumps({"ok": False, "error": str(e)}).encode("utf-8"))
                except Exception:
                    pass
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

        while True:
            try:
                client, _ = srv.accept()
                threading.Thread(target=_serve_client, args=(client,), daemon=True).start()
            except Exception:
                time.sleep(0.2)

    threading.Thread(target=_cmd_socket_server, daemon=True, name="delilah-cmd-ipc").start()
    # Timer countdown: dynamic Flip-Clock pill for any active timer + view switcher
    countdown = {"id": None}
    BUSY = {"listening", "thinking", "searching", "warming", "alarm"}

    def tick_countdown():
        info = active_timer_info(time.time())
        want_ms = 250 if info else 2000
        if cd_timer.interval() != want_ms:
            cd_timer.setInterval(want_ms)
        ov.set_timer_info(info)
        is_focus_tmr = bool(info and not info.get("paused") and "focus" in (info.get("label") or "").lower())
        if is_focus_tmr and countdown["id"] != (info or {}).get("id"):
            sound_mixer.on_timer_active(True)
        elif not info and countdown["id"] is not None:
            sound_mixer.on_timer_active(False)
        if info and ov.state not in BUSY:
            if info["remaining"] <= 10 and not info.get("paused"):
                revert.stop()
                ov.set_status("countdown", f"{info['label']}  ·  {info['remaining']}")
            countdown["id"] = info["id"]
        elif not info and countdown["id"] is not None:
            fired = timer_status(countdown["id"]) == "done"
            countdown["id"] = None
            if ov.state == "countdown" and not fired:   # cancelled meanwhile
                ov.set_status("idle", IDLE_TEXT)          # (a fired timer shows its own "done" message)

    cd_timer = QTimer()
    cd_timer.timeout.connect(tick_countdown)
    cd_timer.start(1000)
    _apply_avatar_mode(getattr(config, "AVATAR_MODE", "both"))
    ov.show()
    import atexit
    import quiet as _quiet_mod
    _quiet_mod.pill_active_fn = lambda: ov.isVisible() and not ov.paused
    atexit.register(_quiet_mod.release_banners)
    app.aboutToQuit.connect(_quiet_mod.release_banners)
    threading.Thread(target=_quiet_mod.sync_banners, daemon=True).start()
    listener.start()

    def _on_sigterm(_signum, _frame):
        try:
            _quiet_mod.release_banners()
        finally:
            os._exit(0)

    signal.signal(signal.SIGINT, _on_sigterm)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _on_sigterm)
    sys.exit(app.exec())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", help="handle this command text and exit (no mic/GUI)")
    ap.add_argument("--standalone", action="store_true", help="bypass live daemon IPC for --text")
    a = ap.parse_args()
    if a.text is not None:
        c = Commander(lambda s, t: print(f"[{s}] {t}", flush=True), headless=True)
        c.handle(strip_wake(a.text))
    else:
        try:                                   # nothing to hear with yet: open setup instead of failing
            import model_packs
            if not model_packs.installed("core"):
                print("[setup] models are not installed yet; opening setup", flush=True)
                subprocess.Popen([sys.executable, str(config.BASE / "hub.py"), "--setup"], start_new_session=True)
                return
        except Exception as e:
            print(f"[setup] check skipped: {e}", flush=True)
        main_gui()


if __name__ == "__main__":
    main()
