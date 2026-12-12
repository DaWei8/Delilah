"""Delilah's agent: a local LLM that picks tools, asks clarifying questions, or answers.

Protocol (grammar-constrained JSON, so even a small model can't break the format):
    {"action": "call",  "tool": "<name>", "args": {...}, "text": ""}
    {"action": "ask",   "tool": "",       "args": {},    "text": "<question>"}
    {"action": "reply", "tool": "",       "args": {},    "text": "<spoken answer>"}

Providers: V1 ships LocalProvider (llama.cpp, nothing leaves the machine).
V2: add an AnthropicProvider with the same complete_json() signature and select it
with AGENT_PROVIDER = "anthropic" in config.
"""
from __future__ import annotations

import json
import queue
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable

import config


# ---------------------------------------------------------------------- tools
@dataclass
class Tool:
    name: str
    params: str          # short signature shown to the model
    desc: str
    terminal: bool       # True = the action itself is the answer; stop after it
    fn: Callable[..., str]


TOOL_SPECS = [
    # name, params, description, terminal
    ("set_alarm", 'time, label?, repeat?', 'wake alarm; repeat only if recurring', True),
    ("set_timer", 'duration, label?', 'countdown timer', True),
    ("set_reminder", 'when, text', 'timed reminder', True),
    ("add_event", 'title, when, duration?, location?', 'calendar event/meeting', True),
    ("get_schedule", 'day', 'read schedule for a day', True),
    ("find_free_time", 'day?, duration?', 'free slots in the calendar', True),
    ("plan_event", 'title, day?, duration?', 'book something into the first free slot', True),
    ("connect_calendar", '', 'connect/check Google Calendar', True),
    ("cancel", 'kind, what?', 'cancel alarm|timer|reminder|event', True),
    ("get_weather", 'day', 'weather forecast', True),
    ("open_app", 'name', 'launch app', True),
    ("find_file", 'name', 'open local file/folder', True),
    ("read_file", 'query, folder?', 'read local doc (downloads|documents|desktop)', False),
    ("web_search", 'query', 'search online', False),
    ("media", 'action', 'play|pause|next|previous|now_playing', True),
    ("play_music", 'query, platform?', 'play music/video on Spotify or YouTube', True),
    ("system", 'action', 'lock|sleep|vol_up|vol_down|vol_mute', True),
    ("type_text", 'text', 'type into focused app', True),
    ("remember", 'fact', 'save personal fact', True),
    ("recall", 'key', 'recall saved fact', True),
    ("add_todo", 'title, due?, priority?', 'add to-do item; priority=normal|high|urgent (urgent gets repeated reminders)', True),
    ("move_todo", 'what, when_text', 'change when a to-do is due', True),
    ("list_todos", 'when?', 'list to-dos & calendar', True),
    ("complete_todo", 'what', 'mark to-do done', True),
    ("browse_page", 'query_or_url', 'open & read URL in browser', False),
    ("browser_click", 'target', 'click element in browser', False),
    ("browser_type", 'target?, text, submit?', 'type into input in Chrome CDP', False),
    ("browser_scroll", 'direction', 'scroll browser', True),
    ("screen_click", 'target', 'click visible UI target', True),
    ("screen_scroll", 'direction', 'scroll active window', True),
    ("read_screen", '', 'read visible screen text', False),
    ("manage_window", 'action', 'snap_left|snap_right|maximize|restore|minimize|show_desktop|next_workspace|prev_workspace|move_next_workspace|close_window', True),
    ("fill_from_memory", 'field', 'type saved personal field', True),
    ("daily_briefing", '', 'weather + tasks + schedule briefing', True),
    ("search_kb", 'query', 'search knowledge base', False),
    ("add_kb_note", 'title, text', 'save note to KB', True),
    ("save_clipboard_to_kb", 'title?', 'save clipboard to KB', True),
    ("send_whatsapp", 'contact, message', 'draft & confirm WhatsApp message', True),
    ("send_email", 'recipient, subject?, body', 'confirm & send email', True),
    ("send_telegram", 'recipient, message', 'confirm & send Telegram', True),
    ("draft_writing", 'kind, topic?, recipient?', 'draft letter|reply|message to clipboard', False),
    ("check_system", 'focus?', 'CPU/RAM stats (all|cpu|mem)', True),
    ("battery_status", 'about?', 'battery level and time left, health, or what drains it (status|health|drain|mode)', True),
    ("power_mode", 'mode', 'switch power mode: saver|balanced|performance', True),
    ("analyze_disk", '', 'what is using disk space (read-only, never deletes)', True),
    ("read_app_messages", 'app, category?', 'latest messages/emails in gmail|linkedin|instagram|facebook|x|pinterest|whatsapp; category=urgent|important|updates|casual|nonsense for email', False),
    ("sort_mail_sender", 'sender, category', 'always file email from a sender as urgent|important|updates|casual|nonsense', True),
    ("post_to_app", 'app, text?, topic?', 'fill in a social post for the user to publish', True),
    ("read_notifications", '', 'list recent notifications', True),
    ("jot_meeting", 'note', 'jot a bullet into the live or latest meeting notepad', True),
    ("ask_meetings", 'question', 'search & answer questions across past meeting notes/transcripts', True),
    ("prep_meeting", 'topic?', 'pre-call cheat sheet of open tasks, questions & past decisions', True),
    ("work_summary", '', 'summarize today activity', True),
    ("yesterday_summary", '', 'yesterday apps, productivity vs day/week/month & tips', True),
    ("about_self", '', 'introduce yourself', True),
    ("emote", 'kind', 'smile|chuckle|laugh avatar emote', True),
    ("set_avatar_visibility", 'visible', 'show|hide floating avatar', True),
    ("control_hub", 'page, query?, tab?', 'open/filter Hub page', True),
    ("set_theme", 'theme', 'blue|green|black|white|cyan|violet|amber', True),
    ("open_hub", 'page?', 'open Delilah Hub page', True),
]

_TOOL_SYNONYMS: dict[str, set[str]] = {
    "set_alarm": {"alarm", "wake", "morning", "ring"},
    "set_timer": {"timer", "countdown", "minutes", "seconds"},
    "set_reminder": {"remind", "reminder", "ping", "nudge", "forget"},
    "add_event": {"meeting", "calendar", "event", "appointment", "book", "schedule"},
    "get_schedule": {"calendar", "schedule", "agenda", "busy", "meetings", "plans"},
    "find_free_time": {"free", "slot", "availability", "gap", "calendar"},
    "plan_event": {"plan", "fit", "pencil", "slot", "schedule"},
    "cancel": {"cancel", "delete", "remove", "stop", "clear", "dismiss"},
    "get_weather": {"weather", "rain", "forecast", "temperature", "hot", "cold", "umbrella"},
    "open_app": {"open", "launch", "start", "run", "app"},
    "find_file": {"file", "folder", "pdf", "doc", "document", "downloads", "desktop", "locate"},
    "read_file": {"read", "file", "document", "pdf", "summary", "contents"},
    "web_search": {"search", "google", "web", "lookup", "who", "what", "when", "where", "why", "how", "price", "news", "latest", "current", "online", "internet"},
    "media": {"play", "pause", "skip", "next", "previous", "song", "music", "track"},
    "play_music": {"spotify", "youtube", "song", "music", "video", "play", "listen", "watch"},
    "system": {"lock", "sleep", "suspend", "volume", "mute", "louder", "quieter"},
    "type_text": {"type", "write", "enter", "input", "dictate"},
    "remember": {"remember", "memorize", "save", "store", "fact"},
    "recall": {"recall", "what", "my", "remember", "know"},
    "add_todo": {"todo", "task", "tasks", "add", "urgent", "list"},
    "move_todo": {"move", "reschedule", "postpone", "push", "todo", "task"},
    "list_todos": {"todo", "todos", "tasks", "pending", "due"},
    "complete_todo": {"done", "complete", "finish", "check", "task", "todo"},
    "browse_page": {"browse", "url", "website", "http", "link", "site", "page"},
    "browser_click": {"browser", "click", "link", "button"},
    "browser_type": {"browser", "type", "fill", "input", "chrome"},
    "browser_scroll": {"browser", "scroll"},
    "screen_click": {"click", "screen", "button", "tap"},
    "screen_scroll": {"scroll", "up", "down", "page"},
    "read_screen": {"screen", "looking", "window", "visible", "see", "error", "this"},
    "manage_window": {"window", "snap", "maximize", "minimize", "workspace", "desktop", "close"},
    "fill_from_memory": {"fill", "type", "email", "phone", "address"},
    "daily_briefing": {"briefing", "morning", "day", "overview", "catch"},
    "search_kb": {"kb", "knowledge", "notes", "vault", "docs"},
    "add_kb_note": {"kb", "knowledge", "note", "save"},
    "save_clipboard_to_kb": {"clipboard", "copied", "kb", "knowledge"},
    "send_whatsapp": {"whatsapp", "message", "chat", "text", "send", "reply"},
    "send_email": {"email", "mail", "gmail", "send", "subject"},
    "send_telegram": {"telegram", "send", "message"},
    "draft_writing": {"draft", "write", "compose", "letter", "reply", "response"},
    "check_system": {"cpu", "ram", "memory", "load", "slow", "hot", "usage", "system", "laptop"},
    "battery_status": {"battery", "charge", "charging", "power", "drain", "plugged"},
    "power_mode": {"power", "saver", "balanced", "performance", "eco", "mode", "battery"},
    "analyze_disk": {"disk", "storage", "space", "drive", "ssd", "full"},
    "read_app_messages": {"messages", "inbox", "emails", "gmail", "linkedin", "whatsapp", "instagram", "unread"},
    "sort_mail_sender": {"sort", "spam", "urgent", "file", "emails", "sender"},
    "post_to_app": {"post", "tweet", "publish", "linkedin", "instagram", "facebook"},
    "read_notifications": {"notifications", "alerts", "missed"},
    "jot_meeting": {"jot", "meeting", "notepad", "call", "bullet"},
    "ask_meetings": {"meetings", "calls", "discussed", "agreed", "decided", "objections"},
    "prep_meeting": {"prep", "prepare", "meeting", "call", "cheat"},
    "work_summary": {"work", "activity", "productive", "today", "hours"},
    "yesterday_summary": {"yesterday", "productive", "recap"},
    "about_self": {"who", "delilah", "yourself", "introduce"},
    "emote": {"smile", "laugh", "chuckle"},
    "set_avatar_visibility": {"avatar", "face", "hide", "show"},
    "control_hub": {"hub", "filter", "tab", "page"},
    "set_theme": {"theme", "dark", "light", "color", "blue", "green", "violet", "amber"},
    "open_hub": {"hub", "dashboard", "settings", "planner", "open"},
}

import paths

CORE_SYSTEM_PROMPT = "You are Delilah, a concise " + paths.os_label() + """ voice assistant (Lagos, Nigeria).
You HAVE live internet access via web_search(query), get_weather(day), and news_briefing(edition). NEVER claim you cannot access the internet or lack real-time info — always call web_search for live facts, current events, prices, or online lookups.
Output ONLY ONE compact single-line JSON object:
{"action":"call","tool":"<tool_name>","args":{...},"text":""}
{"action":"ask","tool":"","args":{},"text":"<short question>"}
{"action":"reply","tool":"","args":{},"text":"<1-2 spoken sentences, plain English, no markdown>"}
Rules: Ground this/that/it in Context. Prefer sensible defaults over asking. Never invent times/files/events. Refuse destructive/sudo commands."""


def _build_system(tools: dict[str, Tool]) -> str:
    lines = [f"- {t.name}({t.params}): {t.desc}" for t in tools.values()]
    return CORE_SYSTEM_PROMPT + "\n\nTools:\n" + "\n".join(lines)


def _build_static_system() -> str:
    prompt = CORE_SYSTEM_PROMPT
    try:
        import persona
        ptxt = persona.read_personality_text(160)
        if ptxt:
            prompt += f"\nPersonality: {ptxt}"
    except Exception:
        pass
    return prompt


def _schema(tool_names):
    return {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["call", "ask", "reply"]},
            "tool": {"type": "string", "enum": [""] + list(tool_names)},
            "args": {"type": "object", "additionalProperties": {"type": "string"}},
            "text": {"type": "string"},
        },
        "required": ["action", "tool", "args", "text"],
    }


_STOP = {"a", "an", "the", "my", "to", "for", "with", "on", "at", "in", "of", "and", "me", "i", "it", "is"}
TIME_ARGS = {"time", "when", "duration"}
TEXT_ARGS = {"title", "label", "text", "name", "fact"}


def _ground(args: dict, said: str) -> dict:
    """Drop argument values the model made up: times must come from what the user said,
    and titles/labels must share at least one real word with it. The skill then asks."""
    from when import extract_when, parse_duration
    low = said.lower()
    words = set(re.findall(r"[a-z0-9']+", low)) - _STOP
    out = {}
    for k, v in args.items():
        if k in TIME_ARGS:
            if k == "duration" and not parse_duration(low):
                continue
            if k != "duration" and not extract_when(said)[0] and not parse_duration(low):
                continue
        if k in TEXT_ARGS:
            vw = set(re.findall(r"[a-z0-9']+", v.lower())) - _STOP
            if vw and len(vw & words) / len(vw) <= 0.5:  # mostly invented
                continue
        out[k] = v
    return out


# ---------------------------------------------------------------------- providers
class Provider:
    name = "base"

    def complete_json(self, system: str, messages: list[dict], schema: dict, max_tokens: int = 200,
                      cancel_ev=None, on_reply_stream=None) -> str:
        raise NotImplementedError


class LocalProvider(Provider):
    """llama.cpp via the shared Brain instance (zero-GBNF native speed + streaming reply parser)."""
    name = "local"

    def __init__(self, brain):
        self.brain = brain

    @staticmethod
    def _normalize_json(raw: str) -> str:
        from brain import _extract_json_dict
        obj = _extract_json_dict(raw)
        if isinstance(obj, dict):
            if "steps" in obj:
                return json.dumps(obj, ensure_ascii=False)
            act = str(obj.get("action") or ("call" if obj.get("tool") else "reply"))
            return json.dumps({
                "action": act,
                "tool": str(obj.get("tool") or ""),
                "args": obj.get("args") if isinstance(obj.get("args"), dict) else {},
                "text": str(obj.get("text") or ""),
            }, ensure_ascii=False)
        cleaned = (raw or "").strip()
        if cleaned and not cleaned.startswith("{"):
            return json.dumps({"action": "reply", "tool": "", "args": {}, "text": cleaned}, ensure_ascii=False)
        return raw

    def complete_json(self, system, messages, schema, max_tokens=160, cancel_ev=None, on_reply_stream=None):
        with self.brain._acquire_lock(cancel_ev):
            self.brain._ensure()
            sys_msg = system + ("\n/no_think" if self.brain.is_qwen3 else "")
            if on_reply_stream is None:
                out = self.brain.llm.create_chat_completion(
                    messages=[{"role": "system", "content": sys_msg}] + messages,
                    temperature=0.0, top_p=0.9, max_tokens=max_tokens,
                    stop=["\n\n"],
                )
                self.brain.last_used = time.time()
                return self._normalize_json(out["choices"][0]["message"]["content"])

            stream = self.brain.llm.create_chat_completion(
                messages=[{"role": "system", "content": sys_msg}] + messages,
                temperature=0.0, top_p=0.9, max_tokens=max_tokens,
                stop=["\n\n"],
                stream=True,
            )
            buf = ""
            reply_q: queue.Queue[str | None] | None = None
            stream_th: threading.Thread | None = None
            started_stream = False
            closed_text = False
            escaped = False

            def _feed_text(chunk_chars: str):
                nonlocal closed_text, escaped
                if closed_text or reply_q is None:
                    return
                out_chars = []
                for ch in chunk_chars:
                    if escaped:
                        escaped = False
                        out_chars.append({"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\", "/": "/"}.get(ch, ch))
                    elif ch == "\\":
                        escaped = True
                    elif ch == '"':
                        closed_text = True
                        break
                    else:
                        out_chars.append(ch)
                if out_chars:
                    reply_q.put("".join(out_chars))
                if closed_text:
                    reply_q.put(None)

            try:
                for chunk in stream:
                    if cancel_ev is not None and cancel_ev.is_set():
                        from tasks import TaskCancelled
                        raise TaskCancelled()
                    delta = ((chunk.get("choices") or [{}])[0].get("delta") or {}).get("content", "")
                    if not delta:
                        continue
                    buf += delta
                    if not started_stream:
                        if re.search(r'"action"\s*:\s*"reply"', buf):
                            m_txt = re.search(r'"text"\s*:\s*"', buf)
                            if m_txt:
                                started_stream = True
                                reply_q = queue.Queue()

                                def _q_iter():
                                    while True:
                                        item = reply_q.get()
                                        if item is None:
                                            break
                                        yield item

                                stream_th = threading.Thread(
                                    # a reply to your phone stays silent on the laptop (voice.carry_silence)
                                    target=__import__("voice").carry_silence(lambda: on_reply_stream(_q_iter())),
                                    daemon=True,
                                )
                                stream_th.start()
                                _feed_text(buf[m_txt.end():])
                    else:
                        _feed_text(delta)
            finally:
                if reply_q is not None and not closed_text:
                    reply_q.put(None)
                if stream_th is not None:
                    stream_th.join(timeout=20.0)
            self.brain.last_used = time.time()
            return self._normalize_json(buf)


class HybridProvider(Provider):
    """Uses optional free Cloud Boost (Gemini Flash / Groq) when configured, with instant local fallback."""
    name = "hybrid"

    def __init__(self, brain):
        self.local = LocalProvider(brain)

    def complete_json(self, system, messages, schema, max_tokens=220, cancel_ev=None, on_reply_stream=None):
        import cloud_llm
        if cloud_llm.active_provider():
            out = cloud_llm.complete_json(system, messages, max_tokens=max_tokens)
            if out:
                return out
        return self.local.complete_json(
            system, messages, schema, max_tokens=max_tokens,
            cancel_ev=cancel_ev, on_reply_stream=on_reply_stream,
        )


def get_provider(brain) -> Provider:
    if (getattr(config, "AGENT_PROVIDER", "hybrid") or "hybrid").strip().lower() == "local":
        return LocalProvider(brain)
    return HybridProvider(brain)


# ---------------------------------------------------------------------- agent loop
class Agent:
    def __init__(self, brain, executors: dict[str, Callable[..., str]], ask=None, status=None):
        """executors: tool name -> fn(**args) returning a result string."""
        self.brain = brain
        self.provider = get_provider(brain)
        self.ask = ask
        self.status = status or (lambda s, t: None)
        self.tools = {}
        self._tool_kw: dict[str, set[str]] = {}
        for name, params, desc, terminal in TOOL_SPECS:
            if name in executors:
                self.tools[name] = Tool(name, params, desc, terminal, executors[name])
                kws = set(re.findall(r"[a-z0-9]+", f"{name.replace('_', ' ')} {params} {desc}".lower())) - _STOP
                kws |= _TOOL_SYNONYMS.get(name, set())
                self._tool_kw[name] = kws
        self.system = _build_system(self.tools)
        self.static_system = _build_static_system()
        self.schema = _schema(self.tools)

    def _shortlist_tools_block(self, request: str, ctx_text: str = "", hint: tuple | None = None, k: int = 7) -> str:
        """Return compact tool list for the user turn so `static_system` hits LlamaRAMCache at 0 ms."""
        q_words = set(re.findall(r"[a-z0-9]+", request.lower())) - _STOP
        c_words = set(re.findall(r"[a-z0-9]+", (ctx_text or "")[:300].lower())) - _STOP
        scored = []
        for name, kws in self._tool_kw.items():
            sc = 3.0 * len(q_words & kws) + 0.4 * len(c_words & kws)
            for qw in q_words:
                if len(qw) >= 4 and any(kw.startswith(qw[:4]) for kw in kws):
                    sc += 0.8
            scored.append((sc, name))
        scored.sort(key=lambda x: -x[0])
        picked: list[str] = []
        if hint and hint[0] == "call" and hint[1] in self.tools:
            picked.append(hint[1])
        for sc, name in scored:
            if name not in picked and (sc > 0 or len(picked) < 4):
                picked.append(name)
            if len(picked) >= k:
                break
        for must in ("web_search", "open_app"):
            if must in self.tools and must not in picked:
                picked.append(must)
        return "\n".join(f"- {n}({self.tools[n].params}): {self.tools[n].desc}" for n in picked)

    def warm(self):
        """Load LLM weights in RAM (~1.1s) on wake without blocking Brain.lock with a full prefill."""
        try:
            import cloud_llm
            if cloud_llm.active_provider():
                return
            if self.brain:
                self.brain.warm_load()
        except Exception:
            pass

    def _hinted_schema(self, hint):
        """Narrow the first step to Kev's decision: one tool (LLM only fills args) or a direct reply."""
        action, tool = hint
        sch = json.loads(json.dumps(self.schema))
        sch["properties"]["action"]["enum"] = [action]
        sch["properties"]["tool"]["enum"] = [tool or ""]
        return sch

    @staticmethod
    def _compress_messages(system: str, messages: list[dict]) -> list[dict]:
        """Keep conversation within LLM_CONTEXT_TOKENS by compressing older middle turns."""
        budget_chars = max(2400, int(getattr(config, "LLM_CONTEXT_TOKENS", 6144) * 2.8) - len(system))
        total = sum(len(m.get("content", "")) for m in messages)
        if total <= budget_chars or len(messages) <= 3:
            return messages
        head = [messages[0]]
        tail = messages[-2:]
        middle = messages[1:-2]
        if middle:
            notes = []
            for m in middle:
                c = " ".join(m.get("content", "").split())
                if len(c) > 120:
                    c = c[:117] + "…"
                notes.append(f"- {m['role']}: {c}")
            summary = {"role": "user", "content": "[Earlier steps compressed]\n" + "\n".join(notes[-6:])}
            out = head + [summary] + tail
        else:
            out = head + tail
        # If still over budget (e.g. huge initial context), trim head Context block
        over = sum(len(m.get("content", "")) for m in out) - budget_chars
        if over > 0 and len(out[0]["content"]) > over + 300:
            out[0] = {"role": "user", "content": out[0]["content"][over:]}
        return out

    def run(self, request: str, ctx_text: str, hint: tuple | None = None,
            emit=None, summarize_fn=None, cancel_ev=None, reply_stream_fn=None) -> tuple[str, list[dict]]:
        """Returns (final spoken text, list of tool calls made).
        hint = ("call", tool) or ("reply", None) from Kev's routing: constrains the first step."""
        if hint and hint[0] == "call" and hint[1] not in self.tools:
            hint = None
        from brain import DANGEROUS_PAT
        if DANGEROUS_PAT.search(request):
            return config.REFUSE_PROMPT, []

        # Dynamic Multi-App Planner with verification & retry for compound workflows
        import planner
        if planner.is_multi_step_request(request):
            runner = planner.DynamicPlanRunner(
                self.provider,
                self.tools,
                emit=(emit or self.status),
                summarize_fn=summarize_fn,
                cancel_ev=cancel_ev,
            )
            planned = runner.run(request, ctx_text)
            if planned is not None:
                return planned

        from brain import split_clauses
        multi = len(split_clauses(request)) > 1
        tools_block = self._shortlist_tools_block(request, ctx_text, hint=hint, k=(9 if multi else 6))
        ctx_part = f"Context:\n{ctx_text}\n\n" if (ctx_text or "").strip() else ""
        messages = [{"role": "user", "content": f"Tools:\n{tools_block}\n\n{ctx_part}Request: {request}"}]
        calls, questions = [], 0
        for step in range(config.AGENT_MAX_STEPS + config.AGENT_MAX_QUESTIONS):
            if cancel_ev is not None and cancel_ev.is_set():
                from tasks import TaskCancelled
                raise TaskCancelled()
            schema = self._hinted_schema(hint) if hint and step == 0 else self.schema
            fit_msgs = self._compress_messages(self.static_system, messages)
            raw = self.provider.complete_json(
                self.static_system, fit_msgs, schema, cancel_ev=cancel_ev, on_reply_stream=reply_stream_fn,
            )
            try:
                d = json.loads(raw)
            except Exception:
                return "Sorry, I got confused there. Could you say that again?", calls
            action, tool, args, text = d.get("action"), d.get("tool", ""), d.get("args") or {}, (d.get("text") or "").strip()
            messages.append({"role": "assistant", "content": json.dumps(d, ensure_ascii=False)})

            if action == "reply" or (action == "call" and tool not in self.tools):
                return text or "Okay.", calls

            if action == "ask" and calls:
                return text or "Okay.", calls  # after a lookup, answer; don't fish for more
            if action == "ask":
                if not self.ask or questions >= config.AGENT_MAX_QUESTIONS:
                    return text or "I need a bit more detail.", calls
                questions += 1
                ans = (self.ask(text) or "").strip()
                if not ans or re.match(r"^(?:never ?mind|cancel|forget it|stop)\b", ans, re.I):
                    return "Okay, never mind.", calls
                messages.append({"role": "user", "content": f"Answer: {ans}"})
                continue

            # call
            t = self.tools[tool]
            if tool == "set_alarm" and not re.search(
                r"\b(?:alarm|wake|morning|tomorrow|tonight|am|pm|o'?clock)\b|\d{1,2}:\d{2}", request, re.I
            ):
                return "I'm not sure what you'd like me to do there. Could you say that another way?", calls
            if tool == "set_reminder" and not re.search(
                r"\b(?:remind|reminder|nudge|ping|forget|later|tomorrow|tonight|am|pm|o'?clock|at\s+\d|in\s+\d)\b",
                request, re.I,
            ):
                return "I'm not sure what you meant — could you clarify what you'd like me to do?", calls
            if len(calls) >= config.AGENT_MAX_STEPS:
                return text or "I've done what I can.", calls
            self.status("thinking", f"{tool.replace('_', ' ').capitalize()}…")
            args = {k: str(v) for k, v in args.items() if k in t.params.replace("?", "").replace(" ", "").split(",")}
            if "repeat" in args and not re.search(r"\b(?:every|daily|each|weekdays?|weekends?)\b", request, re.I):
                args.pop("repeat")  # small models like to invent repeats
            args = _ground(args, request + " " + " ".join(m["content"] for m in messages if m["content"].startswith("Answer:")))
            t_call = time.time()
            try:
                result = t.fn(**args)
            except TypeError as e:
                result = f"error: bad arguments ({e})"
            except Exception as e:
                result = f"error: {e}"
            calls.append({"tool": tool, "args": args, "result": result, "ms": int((time.time() - t_call) * 1000)})
            if cancel_ev is not None and cancel_ev.is_set():
                from tasks import TaskCancelled
                raise TaskCancelled()
            if t.terminal and not multi and not result.startswith("error"):
                return result, calls
            res_txt = result if len(result) <= 1500 else (result[:1497] + "…")
            messages.append({"role": "user", "content": f"Result of {tool}: {res_txt}\n"
                                                        "Reply to the user now, or call another tool if the request needs more."})
        return "Okay.", calls
