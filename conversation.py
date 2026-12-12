"""Conversation mode: small talk, opinions, and questions about Delilah herself.

Questions like "how are you doing?" or "what do you think about remote work?" are
meant for Delilah, not for a web search. This module decides when an utterance is
conversation, keeps a multi-turn session going (spoken follow-ups don't need the wake
word while it's live), and grounds "how are you" answers in real numbers from the
history DB: fulfilment rate, how often a request had to be repeated, and idle time.
"""
from __future__ import annotations

import datetime as dt
import re
import threading
import time

import config
import store

# Routes in `history` that aren't requests Delilah was asked to fulfil
_NON_TASK_ROUTES = ("chat", "ignore", "cancel", "ack", "")

# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------
_POLITE = r"(?:(?:hey\s+)?delilah[,\s]+)?(?:(?:can|could|would|will)\s+you\s+|please\s+|i\s+(?:want|need)\s+you\s+to\s+)?"

# Imperatives that mean "do something", not "talk with me"
_COMMAND_RE = re.compile(
    r"^" + _POLITE + r"(?:open|launch|start|close|quit|kill|play|pause|resume|skip|next|previous|"
    r"set|add|remind|create|schedule|book|send|reply|draft|write|type|dictate|turn|switch|mute|unmute|"
    r"lock|sleep|shut\s*down|restart|reboot|search|find|look\s+up|look\s+for|google|browse|go\s+to|"
    r"navigate|show|hide|read|check|take|snooze|dismiss|delete|remove|clear|call|message|text|email|"
    r"summari[sz]e|translate|copy|paste|save|scroll|click|maximi[sz]e|minimi[sz]e|snap|move|install|"
    r"update|download|upload|record|screenshot|capture|enable|disable|increase|decrease|raise|lower|"
    r"stop\s+dictation|start\s+dictation|cancel\s+(?:the|my|that)|explain\s+(?:this|that))\b",
    re.I,
)
# Live data or device state: answered by skills/tools, not by chat
_LIVE_DATA_RE = re.compile(
    r"\b(?:weather|forecast|temperature\s+(?:outside|today|tomorrow)|rain|news|headlines?|"
    r"what\s+time|time\s+is\s+it|the\s+time|what(?:'s|\s+is)\s+the\s+date|today'?s\s+date|what\s+day\s+is|"
    r"calendar|my\s+schedule|meetings?|reminders?|alarms?|timers?|to-?dos?|task\s+list|"
    r"emails?|inbox|whatsapp|telegram|notifications?|unread|messages?\s+from|"
    r"song|music|track|volume|battery|wi-?fi|bluetooth|clipboard|screen|window|tab|"
    r"files?|folders?|downloads?|documents?|website|url|link|price\s+of|stock\s+price|exchange\s+rate|"
    r"score|look\s+(?:it|that|this)\s+up|search\s+(?:for\s+)?(?:it|that))\b",
    re.I,
)
_CALC_RE = re.compile(r"\d\s*(?:[-+*/x×÷^%]|plus|minus|times|divided|percent|squared)\s*\d", re.I)

# Talk aimed at Delilah herself: how she is, what she thinks, small talk
_CHAT_START_RE = re.compile(
    r"^(?:(?:hey\s+)?delilah[,\s]+)?(?:"
    r"(?:hi|hello|hey|good\s+(?:morning|afternoon|evening|night))\b.*\b(?:delilah|there|you)\b|"
    r"good\s+(?:morning|afternoon|evening)\b|"
    r"how(?:'re|\s+are|'s|\s+is|\s+was|\s+have|\s+do|\s+did)\s+(?:you|your|it\s+going|things|life|everything)\b|"
    r"how\s+(?:accurate|well|good|helpful|busy|reliable)\s+(?:have\s+you|are\s+you|you've)\b|"
    r"what(?:'s|\s+is|\s+are)\s+your\b|what(?:'ve|\s+have)\s+you\s+been\b|"
    r"what\s+(?:do|did|would|are)\s+you\s+(?:think|feel|reckon|like|love|hate|want|prefer|believe|doing|up\s+to|thinking)\b|"
    r"(?:are|were|have|do|did|would|could|can|will)\s+you\s+(?:ever\s+)?(?:ok(?:ay)?|alright|good|bored|busy|"
    r"idle|tired|happy|sad|lonely|there|awake|alive|real|conscious|human|like|love|enjoy|hate|feel|think|"
    r"believe|want|wish|dream|remember|miss|get|prefer|been|have\s+(?:a|any)\s+(?:favou?rite|opinion|feelings?))\b|"
    r"why\s+(?:do|did|are|were|would)\s+you\b|"
    r"tell\s+me\s+(?:about\s+(?:yourself|your|you)|something\s+(?:interesting|fun|funny|about\s+you)|a\s+(?:joke|story|fun\s+fact))\b|"
    r"(?:let'?s|i\s+(?:want|wanna|would\s+like|'d\s+like)\s+to|can\s+we|shall\s+we)\s+(?:just\s+)?(?:chat|talk|have\s+a\s+(?:chat|conversation))\b|"
    r"talk\s+to\s+me\b|keep\s+me\s+company\b|i'?m\s+(?:feeling\s+)?(?:so\s+|really\s+|a\s+bit\s+|a\s+little\s+|kind\s+of\s+|pretty\s+|very\s+)?(?:bored|tired|stressed|sad|happy|"
    r"excited|lonely|anxious|nervous|frustrated|exhausted|great|good|fine|okay|down)\b|i\s+feel\b|"
    r"guess\s+what\b|you\s+know\s+what\b|"
    r"(?:your|you'?re)\s+(?:accuracy|performance|fulfil?ment|success\s+rate|stats|status|doing)\b"
    r")",
    re.I,
)
_CHAT_END_RE = re.compile(
    r"^(?:ok(?:ay)?[,\s]+)?(?:that'?s\s+(?:all|it)(?:\s+for\s+now)?|bye|goodbye|good\s*night|talk\s+(?:to\s+you\s+)?later|"
    r"see\s+you(?:\s+later)?|catch\s+you\s+later|i\s+(?:have\s+to|gotta|need\s+to)\s+go|end\s+(?:the\s+)?(?:chat|conversation)|"
    r"stop\s+chatting)\b",
    re.I,
)


# Questions about how Delilah herself is doing: answer with the real numbers
_STATUS_Q_RE = re.compile(
    r"\b(?:how(?:'re|\s+are|\s+have)\s+you(?:\s+been)?(?:\s+(?:doing|feeling|holding\s+up))?\b|"
    r"how'?s\s+(?:it\s+going|everything|your\s+day|life)|how\s+was\s+your\s+day|"
    r"what(?:'ve|\s+have)\s+you\s+been\s+(?:up\s+to|doing)|"
    r"accura|fulfil|success\s+rate|performance|stats\b|struggl|mistakes?|"
    r"bored|idle|busy|something\s+to\s+do|anything\s+to\s+do)",
    re.I,
)
_ROUTE_LABELS = {
    "agent": "multi-step tasks that need my reasoning",
    "skill": "built-in skills like alarms, reminders and the calendar",
    "rule": "quick commands like opening apps",
    "router": "quick commands", "cache": "repeated commands",
    "calc": "calculations", "kb": "questions about your notes",
    "triage_search": "quick web lookups",
}


def is_status_question(text: str) -> bool:
    return bool(_STATUS_Q_RE.search(text or ""))


def strip_notes(tokens):
    """Drop any [ ... ] context notes from a streamed reply before it's spoken or shown: the small model
    sometimes copies hidden context notes into its answer. Preserves recognized leading [emotion] tags
    so the voice engine can pick up mood before stripping them from display."""
    try:
        import emotion_voice
        _emo_keys = emotion_voice.EMOTION_ALIASES
    except Exception:
        _emo_keys = {}
    depth = 0
    buf: list[str] = []
    seen_text = False
    for tok in tokens:
        out: list[str] = []
        for ch in tok:
            if ch == "[":
                if depth == 0:
                    buf = []
                depth += 1
            elif ch == "]" and depth:
                depth -= 1
                if depth == 0:
                    inner = "".join(buf).strip().lower()
                    if not seen_text and inner in _emo_keys:
                        out.append(f"[{inner}]")
                    buf = []
            elif depth:
                buf.append(ch)
            else:
                if not ch.isspace():
                    seen_text = True
                out.append(ch)
        piece = "".join(out)
        if piece:
            yield piece


def opening_note() -> str:
    """Time and status attached to the first line of a conversation."""
    _n = dt.datetime.now()
    now = f"{_n.strftime('%A %d %B')}, {__import__('when').clock(_n)}"
    return f"[It is {now}. {render_status(self_status())}]"


# Per-turn nudges: a small local model follows these far better than system-prompt rules
STATUS_INSTR = ("[In your answer, say your fulfilment and accuracy percentages and whether "
                "you've been idle or busy; if idle, offer to take on a task.]")
GOODBYE_NOTE = "[The user is wrapping up the conversation: say a brief, warm goodbye in one sentence.]"


def turn_kind(text: str, live: bool) -> str:
    """'goodbye', 'status' or '' for this line of the conversation."""
    if live and ends_conversation(text):
        return "goodbye"
    return "status" if is_status_question(text) else ""


def looks_like_command(text: str) -> bool:
    """True if `text` asks Delilah to do something or fetch live data (not chat)."""
    s = (text or "").strip()
    return bool(_COMMAND_RE.match(s) or _LIVE_DATA_RE.search(s) or _CALC_RE.search(s))


def starts_conversation(text: str) -> bool:
    s = (text or "").strip()
    return bool(_CHAT_START_RE.match(s)) and not looks_like_command(s)


def ends_conversation(text: str) -> bool:
    return bool(_CHAT_END_RE.match((text or "").strip()))


# ---------------------------------------------------------------------------
# Self-status: real numbers for "how are you doing?"
# ---------------------------------------------------------------------------
def _fmt_dur(sec: float) -> str:
    sec = max(0, int(sec))
    if sec < 90:
        return "about a minute"
    if sec < 3600:
        return f"{round(sec / 60)} minutes"
    if sec < 2 * 86400:
        h, m = divmod(round(sec / 60), 60)
        return f"{h} hour{'s' if h != 1 else ''}" + (f" {m} minutes" if m and h < 6 else "")
    return f"{round(sec / 86400)} days"


def _is_redo(cmd: str, nxt: str) -> bool:
    try:
        from rapidfuzz import fuzz
        return fuzz.ratio(cmd.lower(), nxt.lower()) >= 75
    except Exception:
        return cmd.strip().lower() == nxt.strip().lower()


def self_status(days: int = 7) -> dict:
    """Fulfilment and accuracy over the last `days`, plus idle time and open to-dos."""
    now = time.time()
    out: dict = {"days": days}
    try:
        with store.db() as con:
            rows = [dict(r) for r in con.execute(
                "SELECT ts, command, route, ok FROM history WHERE ts >= ? ORDER BY ts",
                (now - days * 86400,))]
            last = con.execute(
                "SELECT ts FROM history WHERE route NOT IN ('chat','ignore','cancel') ORDER BY ts DESC LIMIT 1"
            ).fetchone()
    except Exception:
        rows, last = [], None
    tasks = [r for r in rows if (r.get("route") or "") not in _NON_TASK_ROUTES]
    total = len(tasks)
    ok = sum(1 for r in tasks if r.get("ok"))
    # A request repeated almost word-for-word within 90 s means the first attempt missed
    redos = sum(
        1 for a, b in zip(tasks, tasks[1:])
        if b["ts"] - a["ts"] <= 90 and _is_redo(a["command"], b["command"])
    )
    out.update(total=total, fulfilled=ok, errors=total - ok, redos=redos)
    if total:
        out["fulfilment_pct"] = round(100 * ok / total)
        out["accuracy_pct"] = round(100 * max(0, ok - redos) / total)
    today0 = dt.datetime.combine(dt.date.today(), dt.time()).timestamp()
    out["today"] = sum(1 for r in tasks if r["ts"] >= today0)
    by_route: dict[str, list[int]] = {}
    for r in tasks:
        by_route.setdefault(r["route"], [0, 0])
        by_route[r["route"]][0] += 1
        by_route[r["route"]][1] += 1 if r.get("ok") else 0
    weak = [(rt, n, k) for rt, (n, k) in by_route.items() if n >= 5]
    if weak:
        rt, n, k = min(weak, key=lambda x: x[2] / x[1])
        if k / n < 0.8:
            out["weakest"] = f"{_ROUTE_LABELS.get(rt, rt + ' requests')} ({round(100 * k / n)}% of {n} done)"
    out["idle_sec"] = (now - float(last[0])) if last else None
    try:
        out["todos"] = [t["title"] for t in store.list_todos(include_done=False)
                        if len(str(t.get("title", "")).split()) >= 2][:3]
    except Exception:
        out["todos"] = []
    return out


def render_status(s: dict) -> str:
    """Compact first-person facts (few tokens: prompt processing is slow on a CPU)."""
    parts = []
    if s.get("total"):
        parts.append(
            f"This week you fulfilled {s['fulfilment_pct']}% of {s['total']} requests "
            f"and your estimated accuracy is {s['accuracy_pct']}% ({s['today']} requests today)."
        )
        if s.get("weakest"):
            parts.append(f"You're weakest at {s['weakest']}.")
    else:
        parts.append("There are no requests logged this week, so no accuracy numbers yet.")
    idle = s.get("idle_sec")
    if idle is not None and idle >= 1800:
        parts.append(f"You've been idle for {_fmt_dur(idle)} and would welcome something to do.")
    elif idle is not None:
        parts.append(f"Your last task was {_fmt_dur(idle)} ago, so you've been kept busy.")
    if s.get("todos"):
        parts.append("Open to-dos you could offer to help with: " + "; ".join(s["todos"]) + ".")
    return " ".join(parts)


_SENT_END_RE = re.compile(r"[.!?][\"')\]]*\s")


def cap_sentences(tok_iter, n: int):
    """Pass tokens through until `n` sentences are complete, then stop the LLM early."""
    text = ""
    for tok in tok_iter:
        before = len(text)
        text += tok
        ends = list(_SENT_END_RE.finditer(text))
        if len(ends) >= n:
            cut = ends[n - 1].end()
            if cut > before:
                yield text[before:cut]
            return
        yield tok


# ---------------------------------------------------------------------------
# Session
# ---------------------------------------------------------------------------
def _user_name() -> str:
    try:
        import persona
        m = re.search(r"^\s*-\s*Name:\s*(.+)$", persona.read_profile_text(1600), re.M)
        if m and m.group(1).strip():
            return m.group(1).strip()
    except Exception:
        pass
    return "the user"


def _system_prompt() -> str:
    try:
        import persona
        personality = persona.read_personality_text(1200)
        profile = persona.read_profile_text(800)
    except Exception:
        personality = profile = ""
    name = _user_name()
    import paths
    os_name = paths.os_label()
    # Static on purpose: time and live stats go in per-turn notes, so this exact prefix is
    # reused from the LLM's prompt cache across turns and across conversations.
    return (
        f"You are Delilah, {name}'s personal voice assistant, running locally on their {os_name} computer. "
        f"You DO have internet access for web searches, live news, weather, and email whenever {name} asks. "
        f"Never claim you cannot access the internet. "
        f"You are having a relaxed spoken conversation with {name}.\n\n"
        f"Your personality:\n{personality}\n\n"
        f"About {name}:\n{profile}\n\n"
        "Some messages end with hidden context in square brackets: the current time and your real "
        "status. It is for you only: use those exact numbers when asked how you are, how you've been "
        "doing, how accurate you are, or whether you're bored, and never invent other numbers. Never "
        "repeat, quote or mention that context, and never write square brackets.\n\n"
        "How to talk:\n"
        "- Reply in 1 to 3 short spoken sentences of plain English. No lists, markdown or emoji.\n"
        "- When a reply has a clear emotional tone, you may start it with one tag: [jovial], [curious], "
        "[stern], [calm], or [urgent] (omit for neutral replies).\n"
        "- Talk like a thoughtful friend: react to what was said, give a real opinion when asked, "
        "and often end with a short question to keep the conversation going.\n"
        "- Remember what was said earlier in this conversation and build on it.\n"
        "- When asked how you are, answer from your status: mention fulfilment or accuracy, and if you've "
        "been idle a while, say so and offer to take something on (an open to-do if there is one).\n"
        "- If a question needs live data or a fact you're unsure of, say so briefly and offer to look it up.\n"
        f"- If {name} asks you to do something, say you're on it only if they repeat it as a command."
    )


class ChatSession:
    """Multi-turn conversation that stays live until `CHAT_SESSION_IDLE_SEC` of silence."""

    def __init__(self):
        self._lock = threading.Lock()
        self.turns: list[dict] = []
        self.last = 0.0
        self.system = ""
        self.status_at = 0.0   # when the stats were last put in the conversation

    def active(self) -> bool:
        return bool(self.turns) and time.time() - self.last < config.CHAT_SESSION_IDLE_SEC

    def reset(self):
        with self._lock:
            self.turns.clear()
            self.system = ""
            self.last = 0.0

    def begin_turn(self, text: str, kind: str = "") -> tuple[str, list[dict]]:
        """Record the user's line; return (system prompt, messages) for the LLM.

        `kind` ('status' / 'goodbye', from turn_kind) adds a bracketed note to this line. Notes
        stay in the history, so each turn replays exactly what the LLM saw before and its
        cached prompt prefix stays valid."""
        with self._lock:
            notes = []
            if not self.active():
                self.turns.clear()
                self.system = _system_prompt()
                notes.append(opening_note())
                self.status_at = time.time()
            elif kind == "status" and time.time() - self.status_at > 180:   # numbers went stale
                notes.append(f"[{render_status(self_status())}]")
                self.status_at = time.time()
            if kind == "status":
                notes.append(STATUS_INSTR)
            elif kind == "goodbye":
                notes.append(GOODBYE_NOTE)
            content = "\n\n".join([text.strip()] + notes)
            self.turns.append({"role": "user", "content": content})
            self.last = time.time()
            budget, kept = config.CHAT_HISTORY_CHARS, []
            for t in reversed(self.turns):
                budget -= len(t["content"])
                if budget < 0 and kept:
                    break
                kept.append(t)
            kept.reverse()
            while kept and kept[0]["role"] != "user":
                kept.pop(0)
            self.turns = kept
            return self.system, [dict(t) for t in kept]

    def end_turn(self, reply: str):
        with self._lock:
            if reply.strip():
                self.turns.append({"role": "assistant", "content": reply.strip()})
            elif self.turns and self.turns[-1]["role"] == "user":
                self.turns.pop()   # unanswered: drop so roles keep alternating
            self.last = time.time()
