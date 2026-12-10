"""Fast, calibrated decisions for Delilah via Kev (local decision model, Apache-2.0).

Kev answers typed questions (yes/no, multiple choice, rating) with calibrated
probabilities in one forward pass, with no text generation. Delilah uses it where a
quick, well-calibrated judgement beats regex or a generating LLM:

  route()        which tool a request needs, and how sure Kev is  -> act / ask which / fall back
  for_me()       was this (wake-word-less) speech meant for Delilah?
  yes_no()       does a free-form answer mean yes, no, or unclear?
  enough_info()  can this request be done without guessing?
  risky()        could this request destroy data or change the system?

Every function returns None when Kev is unavailable or slow, and callers then keep
their old behaviour, so Kev only ever makes Delilah better, never worse.
The server runs locally (vendor/kev, CPU), and nothing leaves the machine.
"""
from __future__ import annotations

import paths
import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

import config

KEV_DIR = config.BASE / "vendor" / "kev"
_state = {"ok": None, "checked": 0.0, "proc": None}
_lock = threading.Lock()

# Tools Kev chooses between (name -> description shown to Kev). Order matters a little
# (Kev notes option order can sway answers), so the commonest come first.
ROUTES = {
    "alarm": "set a ringing wake-up alarm for a clock time",
    "timer": "start a countdown timer for a duration starting now",
    "reminder": "remind the user to do something at a later time",
    "calendar_event": "add a meeting, appointment, call or block of time to the calendar",
    "schedule_lookup": "check the user's calendar, plans or free time",
    "daily_briefing": "give a morning or daily briefing summarizing weather, tasks and schedule",
    "todo_list": "add, read, or complete a task on the user's to-do list",
    "knowledge_base": "search or save notes in the user's local knowledge base of documents and folders",
    "in_app_browser": "open and read a webpage inside Delilah's built-in browser",
    "screen_control": "click, scroll, or read text visible on the laptop screen",
    "window_control": "snap, maximize, minimize, close a window or switch workspaces",
    "weather": "weather, temperature, rain or forecast",
    "open_app": "open or launch an application, or play music or media",
    "find_file": "find or open a file or folder on the computer",
    "web_lookup": "look up general knowledge, facts or news online",
    "answer_from_screen": "explain or act on the selected text, clipboard or focused window",
    "remember_fact": "save or recall a personal fact the user tells Delilah",
    "media_control": "pause, resume, skip or ask what song is playing",
    "system_control": "volume, mute, lock the screen or sleep",
    "send_message": "send a text, email or chat message to someone",
    "chit_chat": "small talk, greetings or questions about Delilah herself",
}
# Kev route -> agent tool names it maps to (None = the agent answers directly)
ROUTE_TOOLS = {
    "alarm": "set_alarm", "timer": "set_timer", "reminder": "set_reminder",
    "calendar_event": "add_event", "schedule_lookup": "get_schedule", "daily_briefing": "daily_briefing", "weather": "get_weather",
    "todo_list": "list_todos", "knowledge_base": "search_kb", "in_app_browser": "browse_page",
    "screen_control": "read_screen", "window_control": "manage_window",
    "open_app": "open_app", "find_file": "find_file", "web_lookup": "web_search",
    "remember_fact": "remember", "media_control": "media", "system_control": "system",
    "answer_from_screen": None, "chit_chat": None, "send_message": "send_whatsapp",
}
ROUTE_LABELS = {
    "alarm": "an alarm", "timer": "a timer", "reminder": "a reminder", "calendar_event": "a calendar event",
    "schedule_lookup": "to check your schedule", "daily_briefing": "your daily briefing", "weather": "the weather", "open_app": "to open an app",
    "todo_list": "your to-do list", "knowledge_base": "your knowledge base", "in_app_browser": "Delilah's browser",
    "screen_control": "screen control", "window_control": "window management",
    "find_file": "to find a file", "web_lookup": "a web search", "answer_from_screen": "help with what's on your screen",
    "remember_fact": "me to remember that", "media_control": "media controls", "system_control": "a system setting",
    "send_message": "to send a message", "chit_chat": "a chat",
}


@dataclass
class Route:
    choice: str
    confidence: float
    probs: dict
    ms: int

    @property
    def runner_up(self) -> tuple[str, float]:
        rest = sorted(((k, v) for k, v in self.probs.items() if k != self.choice), key=lambda kv: -kv[1])
        return rest[0] if rest else ("", 0.0)


# ---------------------------------------------------------------------- server
def _url(path: str) -> str:
    return f"http://127.0.0.1:{config.KEV_PORT}{path}"


def available(force: bool = False) -> bool:
    if not config.USE_KEV:
        return False
    now = time.time()
    if not force and _state["ok"] is not None and now - _state["checked"] < (30 if _state["ok"] else 10):
        return _state["ok"]
    try:
        with urllib.request.urlopen(_url("/v1/models"), timeout=0.5) as r:
            ok = r.status == 200
    except Exception:
        ok = False
    _state.update(ok=ok, checked=now)
    return ok


def start_server():
    """Start the Kev sidecar in the background (if installed and not running)."""
    if not config.USE_KEV or available(force=True):
        return
    py = KEV_DIR / ".venv" / "bin" / "python"
    if not py.exists():
        print("[kev] not installed (vendor/kev/.venv missing); decisions use the built-in fallbacks", flush=True)
        return
    with _lock:
        if _state["proc"] and _state["proc"].poll() is None:
            return
        env = dict(os.environ, KEV_DTYPE=config.KEV_DTYPE, OMP_NUM_THREADS=str(config.KEV_THREADS),
                   HF_HUB_DISABLE_TELEMETRY="1", TOKENIZERS_PARALLELISM="false")
        log = open(str(paths.cache("kev.log")), "ab")
        _state["proc"] = subprocess.Popen(
            [str(py), "-m", "kev.serve", "--run", config.KEV_MODEL, "--port", str(config.KEV_PORT), "--device", "cpu"],
            cwd=str(KEV_DIR), env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    print(f"[kev] starting {config.KEV_MODEL} on :{config.KEV_PORT}", flush=True)


def stop_server():
    p = _state.get("proc")
    if p and p.poll() is None:
        p.terminate()


def ask(state, questions: dict, timeout: float | None = None) -> dict | None:
    """Raw call: POST /v1/systemone. Returns {qid: answer} or None (unavailable / slow / error)."""
    if not available():
        return None
    body = json.dumps({"state": state, "model": "kev-latest", "questions": questions}).encode()
    req = urllib.request.Request(_url("/v1/systemone"), data=body, headers={"content-type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout or config.KEV_TIMEOUT_SEC) as r:
            d = json.loads(r.read())
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        print(f"[kev] {type(e).__name__}: {e}", flush=True)
        if isinstance(e, urllib.error.URLError) and not isinstance(getattr(e, "reason", None), TimeoutError):
            _state.update(ok=False, checked=time.time())
        return None
    ans = d.get("answers", d)
    ans["_ms"] = int((time.time() - t0) * 1000)
    return ans


# ---------------------------------------------------------------------- decisions
def _state_for(request: str, ctx: dict | None = None) -> dict:
    s = {"user_said": request}
    if ctx:
        if ctx.get("window"):
            s["focused_window"] = f"{ctx['window'].get('app', '')} - {ctx['window'].get('title', '')}"
        if ctx.get("selection"):
            s["selected_text"] = ctx["selection"][:300]
        elif ctx.get("clipboard"):
            s["clipboard"] = ctx["clipboard"][:300]
    return s


def route(request: str, ctx: dict | None = None) -> Route | None:
    a = ask(_state_for(request, ctx), {"route": {
        "type": "choice",
        "instructions": "A user spoke this request to Delilah, their laptop voice assistant. "
                        "Which single capability does the request need?",
        "criteria": ROUTES}})
    if not a or "route" not in a:
        return None
    r = a["route"]
    return Route(r["choice"], float(r.get("confidence", 0)), r.get("probabilities", {}), a["_ms"])


def for_me(transcript: str, last_reply: str = "") -> float | None:
    """P(speech heard without the wake word is a request to Delilah)."""
    if "for_me" not in config.KEV_DECISIONS:
        return None
    state = {"delilah_just_said": last_reply[:200], "then_microphone_heard": transcript}
    a = ask(state, {"for_me": {
        "type": "noul",
        "instructions": "Delilah, a voice assistant, just replied and kept listening for a follow-up. "
                        "Is what the microphone heard a request or reply directed at Delilah "
                        "(not background TV, music lyrics, or the user talking to another person)?"}})
    return a["for_me"]["noul"] if a and "for_me" in a else None


def yes_no(question: str, answer: str) -> float | None:
    """P(the user's free-form answer means yes)."""
    a = ask({"delilah_asked": question, "user_answered": answer}, {"yes": {
        "type": "noul",
        "instructions": "Does the user's answer mean yes (agree / go ahead)?",
        "criteria": {"true": "yes, go ahead", "false": "no, stop, not now, or something else"}}})
    return a["yes"]["noul"] if a and "yes" in a else None


def enough_info(request: str, tool: str) -> float | None:
    """P(the request has every detail needed to do `tool` without guessing)."""
    a = ask({"user_said": request, "action": tool}, {"enough": {
        "type": "noul",
        "instructions": "Does the request contain every detail needed to do this action without guessing "
                        "(for example a time for an alarm, a title and time for a calendar event, "
                        "a person for a message)?"}})
    return a["enough"]["noul"] if a and "enough" in a else None


def risky(request: str) -> float | None:
    """P(the request could delete data, change system settings or be hard to undo)."""
    a = ask({"user_said": request}, {"risky": {
        "type": "noul",
        "instructions": "Could doing this request delete or overwrite the user's data, change system settings, "
                        "install or remove software, or otherwise be hard to undo?"}})
    return a["risky"]["noul"] if a and "risky" in a else None


CONFUSABLE = {"alarm", "reminder", "calendar_event", "timer"}


def decide_many(request: str, ctx: dict | None = None) -> dict | None:
    """route + enough_info + risky in ONE forward pass (Kev packs questions over a shared state)."""
    if "route" not in config.KEV_DECISIONS:
        return None
    a = ask(_state_for(request, ctx), {
        "route": {"type": "choice",
                  "instructions": "A user spoke this request to Delilah, their laptop voice assistant. "
                                  "Which single capability does the request need?",
                  "criteria": ROUTES},
        "enough": {"type": "noul",
                   "instructions": "Does the request contain every detail needed to carry it out without guessing "
                                   "(for example a time for an alarm, a title and time for a calendar event, "
                                   "a person for a message)?"},
        "risky": {"type": "noul",
                  "instructions": "Could doing this request delete or overwrite the user's data, change system "
                                  "settings, install or remove software, or otherwise be hard to undo?"}})
    if not a or "route" not in a:
        return None
    r = a["route"]
    return {"route": Route(r["choice"], float(r.get("confidence", 0)), r.get("probabilities", {}), a["_ms"]),
            "enough": a.get("enough", {}).get("noul"), "risky": a.get("risky", {}).get("noul"), "ms": a["_ms"]}


# ---------------------------------------------------------------------- helpers with fallbacks
import re as _re

_YES = _re.compile(r"\b(?:yes|yeah|yep|yup|sure|ok(?:ay)?|please|do it|go ahead|go for it|of course|absolutely|definitely)\b", _re.I)
_NO = _re.compile(r"\b(?:no|nope|nah|don'?t|stop|cancel|never ?mind|not now|leave it|wait)\b", _re.I)


def is_yes(question: str, answer: str) -> bool:
    """Interpret a free-form answer to a yes/no question. Clear keywords decide; Kev judges the unclear ones."""
    if not answer.strip():
        return False
    y, n = bool(_YES.search(answer)), bool(_NO.search(answer))
    if y != n:
        return y
    p = yes_no(question, answer) if "yes_no" in config.KEV_DECISIONS else None
    if p is not None:
        return p >= 0.5
    return bool(_YES.search(answer)) and not _NO.search(answer)


def pick(question: str, answer: str, options: dict[str, str]) -> str | None:
    """Map a free-form answer onto one of `options` ({key: description}). None if unclear."""
    if not answer.strip():
        return None
    a = ask({"delilah_asked": question, "user_answered": answer}, {"pick": {
        "type": "choice", "instructions": "Which option did the user pick?",
        "criteria": {**options, "neither": "none of these, or unclear"}}})
    if a and "pick" in a:
        c = a["pick"]
        return c["choice"] if c["choice"] != "neither" and c.get("confidence", 0) >= 0.3 else None
    from rapidfuzz import fuzz
    best = max(options, key=lambda k: fuzz.partial_ratio(answer.lower(), f"{k} {options[k]}".lower()))
    return best if fuzz.partial_ratio(answer.lower(), f"{best} {options[best]}".lower()) >= 70 else None
