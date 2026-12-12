"""Command understanding: fast rule-based path + lazy-loaded local LLM fallback."""
from contextlib import contextmanager
import json
import os
import re
import threading
import time

import config

VERBS_OPEN = r"(?:open|launch|start|run|show|fire up|bring up|load)"
VERBS_SEARCH = r"(?:search(?: the web| online| google)?(?: for)?|google|look up)"
VERBS_FILE = r"(?:find|locate|search(?: my)?(?: computer| files| local(?:ly)?)?(?: for)?)"
VERBS_STOP = r"(?:stop(?: listening)?|quit|exit|turn off(?: assistant)?|goodbye|bye)"
VERBS_PAUSE = r"(?:pause(?: listening)?|be quiet)"
VERBS_SYSTEM = r"(?:shut ?down|go to sleep|sleep|suspend|put (?:the |my )?(?:laptop|computer|pc) to sleep|lock(?: the| my)? (?:screen|laptop|computer|pc)|(?:turn )?(?:up|down) (?:the )?volume|volume (?:up|down)|louder|quieter|(?:un)?mute(?: the)? (?:audio|sound|volume|speakers)?)"
DANGEROUS_PAT = re.compile(
    r"\b(?:erase|wipe|format|uninstall|purge|destroy|shred|sudo|root|"
    r"chmod|chown|reboot|power ?off|factory reset|"
    r"delete (?:all |my |the |system )?(?:files?|folders?|directory|directories|everything|disk|partition|system|os)|"
    r"remove (?:all |my |system )?(?:files?|folders?|packages?|everything)|"
    r"reset (?:the |my )?(?:system|laptop|computer|pc)|modify system|edit /?etc|"
    r"apt(?:-get)?|rm\s+-rf|install (?:package|software|program))\b",
    re.IGNORECASE,
)
_CANCEL_UNIT = r"(?:okay\s+|ok\s+|please\s+|hey\s+|delilah\s+)*(?:never\s*mind|cancel(?:\s+that|\s+everything|\s+it)?|stop(?:\s+that|\s+it|\s+talking|\s+now)?|forget\s+it|abort)"
CANCEL_UTTERANCE_RE = re.compile(rf"^{_CANCEL_UNIT}(?:[\s,.;!?]+{_CANCEL_UNIT})*[\s,.;!?]*$", re.IGNORECASE)


def is_cancel_phrase(text: str) -> bool:
    return bool(CANCEL_UTTERANCE_RE.fullmatch((text or "").strip()))
FILE_NOUNS = r"(?:file|files|document|doc|pdf|folder|directory|spreadsheet|sheet|image|photo|picture|video|resume|cv|notes)"
NAMED_FOLDERS = r"(?:downloads|documents|desktop|pictures|photos|videos|music|home)"
FILLER = r"^(?:please |can you |could you |would you |i want to |i wanna |go |and )+"


def rule_parse(text: str):
    """Return {"action","target"} or None if rules can't tell (falls back to LLM)."""
    raw = text.strip().lower()
    if DANGEROUS_PAT.search(raw):
        return {"action": "refuse", "target": ""}
    t = re.sub(FILLER, "", raw)
    t = re.sub(r"\b(?:please|for me|now)\b", "", t).strip()
    t = re.sub(r"[?.!,]+$", "", t).strip()
    if not t:
        return None
    if is_cancel_phrase(raw) or is_cancel_phrase(t):
        return {"action": "cancel", "target": ""}
    if t == "nothing":
        return {"action": "none", "target": ""}

    # 0a) Assistant identity / small-talk / live internet status check
    if re.search(
        r"\b(?:can you|could you|do you|are you)\b.*\b(?:access(?: to)? (?:the )?internet|internet(?: access| connection)?|connected to (?:the )?internet|online)\b"
        r"|^(?:access(?: to)? (?:the )?internet|(?:check|test) (?:my |the |your )?(?:internet|network|connection))$",
        raw,
    ) or re.fullmatch(
        r"(?:access(?: to)? (?:the )?internet|(?:check|test) (?:my |the |your )?(?:internet|network|connection))",
        t,
    ):
        import net_env
        online, ms = net_env.check_online(force=True)
        if online:
            via = f" ({ms} ms)" if ms else ""
            return {
                "action": "say",
                "target": f"Yes, I'm online and connected to the internet{via}. Ask me to search for anything, check the news, or get the weather.",
            }
        return {
            "action": "say",
            "target": "I can't reach the internet right now. Check your Wi-Fi or proxy connection and ask me again.",
        }
    if re.fullmatch(r"(?:what(?:'s| is)? your name|who are you|introduce yourself)", t):
        return {"action": "say", "target": "I'm Delilah, your local voice assistant."}
    if re.fullmatch(r"(?:what can you do|help|commands)", t):
        return {
            "action": "say",
            "target": (
                "Here's what I can do:\n"
                "• Set alarms, timers, and reminders\n"
                "• Manage your calendar and schedule\n"
                "• Check the weather\n"
                "• Open apps and files\n"
                "• Control music playback\n"
                "• Explain what you copied\n"
                "• Remember things and look things up"
            ),
        }

    # 0) Safe reversible laptop controls (sleep, lock, volume)
    if re.fullmatch(r"(?:shut ?down|(?:go )?to sleep|sleep|suspend|put (?:the |my )?(?:laptop|computer|pc) to sleep)", t):
        return {"action": "system", "target": "sleep"}
    if re.fullmatch(r"lock(?: the| my)? (?:screen|laptop|computer|pc)", t):
        return {"action": "system", "target": "lock"}
    if re.fullmatch(r"(?:volume up|turn up(?: the)? volume|increase(?: the)? volume|louder)", t):
        return {"action": "system", "target": "vol_up"}
    if re.fullmatch(r"(?:volume down|turn down(?: the)? volume|decrease(?: the)? volume|lower(?: the)? volume|quieter)", t):
        return {"action": "system", "target": "vol_down"}
    if re.fullmatch(r"(?:un)?mute(?: the)? (?:audio|sound|volume|speakers)", t):
        return {"action": "system", "target": "vol_mute"}

    # 0b) Media control via D-Bus MPRIS
    if re.fullmatch(r"(?:pause|stop)(?: the)? (?:music|song|track|video|media|playback)", t):
        return {"action": "media", "target": "pause"}
    if re.fullmatch(r"(?:play|resume|unpause)(?: the)? (?:music|song|track|video|media|playback)", t):
        return {"action": "media", "target": "play"}
    if re.fullmatch(r"(?:next|skip)(?: the| this)? (?:song|track|video)", t):
        return {"action": "media", "target": "next"}
    if re.fullmatch(r"(?:previous|last|back)(?: the)? (?:song|track|video)", t):
        return {"action": "media", "target": "previous"}
    if re.search(r"\b(?:what(?:'s| is)?(?: the)? song|what(?:'s| is) playing|current (?:song|track))\b", t):
        return {"action": "media", "target": "now_playing"}

    # 0c) Clipboard awareness
    if re.search(r"\b(?:read|say)(?: my| the)? clipboard\b|\bwhat did i copy\b", t):
        return {"action": "clipboard", "target": "read"}
    if re.search(r"\b(?:summari[sz]e|summary of)(?: my| the| this| that)? (?:clipboard|copied text)\b|\bsummari[sz]e what i (?:just )?copied\b", t):
        return {"action": "clipboard", "target": "summarize"}
    if re.search(r"\bexplain(?: my| the| this| that)? (?:clipboard|copied text)\b|\bexplain what i (?:just )?copied\b|\bexplain this error\b", t):
        return {"action": "clipboard", "target": "explain"}

    # 0d) Continuous dictation mode & single-shot voice typing
    if re.fullmatch(r"(?:open|launch|show|go to) (?:the |that |this |last |latest )?link(?: in (?:the )?browser)?", t):
        return {"action": "open_notif_link", "target": ""}
    if re.fullmatch(r"(?:open|launch|show) (?:the )?(?:book |e-?book )?reader", t):
        return {"action": "hub", "target": "reader"}
    if re.fullmatch(r"(?:start |enable |turn on |begin )?(?:dictation|dictate)(?: mode)?|start typing", t):
        return {"action": "dictate_mode", "target": "on"}
    if re.fullmatch(r"(?:stop|end|exit|finish|disable) (?:dictation|dictate|typing|the station|the equation)(?: mode)?", t):
        return {"action": "dictate_mode", "target": "off"}
    m = re.match(r"^(?:type|dictate|write out)(?: this)?:?\s+(.+)", raw)
    if m:
        return {"action": "dictate", "target": m.group(1).strip()}

    # 0e) Inside-file notes/document search ("what did my notes say about ...")
    m = re.match(r"^(?:what did|search)(?: my)? (?:notes|files|documents|docs) (?:say )?(?:about|for) (.+)", t)
    if m:
        return {"action": "search_content", "target": m.group(1).strip()}

    if re.fullmatch(VERBS_STOP, t):
        return {"action": "quit", "target": ""}
    if re.fullmatch(VERBS_PAUSE, t) or t == "mute":
        return {"action": "pause", "target": ""}

    # 1) Explicit local folder ("open downloads", "open my documents folder")
    m = re.fullmatch(rf"(?:{VERBS_OPEN}|find|go to) (?:the |my )?({NAMED_FOLDERS})(?: folder| directory)?", t)
    if m:
        return {"action": "find_file", "target": m.group(1)}

    # 2) Explicit local file search ("find my resume pdf", "search my files for budget", "locate file invoice")
    m = re.match(rf"(?:find|locate|open) (?:the |my )?{FILE_NOUNS} (?:called |named )?(.+)", t)
    if m:
        return {"action": "find_file", "target": m.group(1).strip()}
    m = re.match(rf"(?:find|locate|open|search for) (?:the |my )?(.+?) {FILE_NOUNS}(?: on my (?:computer|laptop|pc))?$", t)
    if m:
        return {"action": "find_file", "target": m.group(1).strip()}
    m = re.match(r"search (?:my computer|my files|locally) for (.+)", t)
    if m:
        return {"action": "find_file", "target": m.group(1).strip()}

    # 3) Explicit web search ("google ...", "search online for ...", "search for ...", "look up ...")
    m = re.match(rf"{VERBS_SEARCH} (.+)", t)
    if m:
        return {"action": "search", "target": m.group(1).strip()}

    # 4) Open app ("open firefox", "open a browser", "launch vs code")
    m = re.match(rf"{VERBS_OPEN} (?:a |an |the |my |up )?(.+?)(?: app| application| program)?$", t)
    if m:
        return {"action": "open", "target": m.group(1).strip()}

    # 5) General factual questions ("who won...", "how tall...", "what is...") -> browser search
    if re.match(r"^(?:who|what|where|when|why|how)\b", t) and not re.search(rf"\b(?:{FILE_NOUNS}|computer|laptop|pc|folder)\b", t):
        if len(t.split()) < 3:
            return {"action": "none", "target": ""}
        return {"action": "search", "target": t}

    return None


_FOLDER_SET = {"downloads", "documents", "desktop", "pictures", "photos", "videos", "music", "home"}
_SINGLE_AND_APPS = {"passwords and keys"}
_ALL_START_VERBS = (
    rf"(?:{VERBS_OPEN}|{VERBS_SEARCH}|{VERBS_FILE}|{VERBS_STOP}|{VERBS_PAUSE}|{VERBS_SYSTEM}"
    r"|type|dictate|write out|remind|timer|send|message|email|call|play|pause|next|skip|read|summari[sz]e|explain)"
)


def split_clauses(text: str) -> list[str]:
    """Split multi-instruction sentences on periods, commas/and before verbs, and 'then'."""
    parts = re.split(
        rf"\s*(?:[.;!]+\s+|,?\s*\b(?:and then|then|also|and also)\b\s*"
        rf"|,\s*(?=(?:please\s+|can you\s+|could you\s+)?{_ALL_START_VERBS}\b)"
        rf"|\s+\band\s+(?=(?:please\s+|can you\s+)?{_ALL_START_VERBS}\b))\s*",
        text.strip(),
        flags=re.IGNORECASE,
    )
    return [p.strip(" ,.") for p in parts if p.strip(" ,.")]


def _parse_clause_steps(clause: str):
    """Expand shared-verb multi-app lists ('open Spotify and calendar') or parse single clause."""
    m = re.match(rf"^(?:{FILLER})?{VERBS_OPEN}\s+(.+)$", clause.strip(), flags=re.IGNORECASE)
    if m:
        body = re.sub(r"\b(?:please|for me|now)\b", "", m.group(1)).strip(" ?.!,")
        if body.lower() not in _SINGLE_AND_APPS and ("," in body or re.search(r"\band\b", body, re.I)):
            raw_items = re.split(r"\s*(?:,\s*(?:and\s+)?|\s+and\s+)\s*", body, flags=re.IGNORECASE)
            items = []
            for it in raw_items:
                it = re.sub(r"^(?:a|an|the|my|up)\s+", "", it.strip(), flags=re.I)
                it = re.sub(r"\s+(?:app|application|program|folder|directory)$", "", it, flags=re.I).strip()
                if it:
                    items.append(it)
            other_verbs = rf"^(?:{VERBS_SEARCH}|{VERBS_STOP}|{VERBS_PAUSE}|{VERBS_SYSTEM})\b"
            if len(items) >= 2 and not any(re.match(other_verbs, it, re.I) for it in items[1:]):
                steps = []
                for it in items:
                    action = "find_file" if it.lower() in _FOLDER_SET else "open"
                    steps.append({"action": action, "target": it})
                return steps
    r = rule_parse(clause)
    return [r] if r else None


def parse_hybrid_plan(text: str, llm_plan_fn=None):
    """Parse multi-clause text, optionally resolving non-rule clauses via llm_plan_fn."""
    clauses = split_clauses(text)
    if not clauses:
        return None
    if len(clauses) == 1:
        return _parse_clause_steps(clauses[0])

    steps = []
    for c in clauses:
        sub = _parse_clause_steps(c)
        if sub:
            steps.extend(s for s in sub if s["action"] != "none")
        elif llm_plan_fn is not None:
            llm_steps = llm_plan_fn(c) or []
            steps.extend(s for s in llm_steps if s.get("action") and s["action"] != "none")
        else:
            return None
    return steps or [{"action": "none", "target": ""}]


def rule_parse_plan(text: str):
    """Parse single or compound commands into a list of steps, or None."""
    return parse_hybrid_plan(text, llm_plan_fn=None)



def _who() -> str:
    """The person Delilah is talking to, for a prompt: their first name, or "the user"."""
    try:
        import persona
        return persona.user_name() or "the user"
    except Exception:
        return "the user"


def _extract_json_dict(raw: str) -> dict | None:
    """Fast zero-GBNF JSON object extractor tolerant of code fences or trailing prose."""
    if not raw:
        return None
    s = raw.strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.I).strip()
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    i = s.find("{")
    if i < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for j in range(i, len(s)):
        ch = s[j]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    frag = s[i:j + 1]
                    try:
                        obj = json.loads(frag)
                        if isinstance(obj, dict):
                            return obj
                    except Exception:
                        break
    if not s.endswith("}"):
        for tail in ('"}', '"}]}', "}"):
            try:
                obj = json.loads(s[i:] + tail)
                if isinstance(obj, dict):
                    return obj
            except Exception:
                pass
    return None


class Brain:
    """Loads the GGUF model on first use, unloads it after idle to save RAM."""

    def __init__(self, status_cb):
        self.status = status_cb
        self.llm = None
        self.lock = threading.Lock()
        self.last_used = 0.0
        threading.Thread(target=self._reaper, daemon=True).start()

    def _reaper(self):
        import mem_governor
        while True:
            time.sleep(12)
            ttl = mem_governor.idle_ttl(float(config.LLM_IDLE_UNLOAD_SEC))
            with self.lock:
                if self.llm and time.time() - self.last_used > ttl:
                    self.llm = None
                    mem_governor.trim_heap()

    @property
    def is_qwen3(self) -> bool:
        return "qwen3" in config.LLM_MODEL.name.lower()

    def _ensure(self, silent: bool = False):
        if self.llm is None:
            if not silent:
                self.status("warming", "Getting ready…")
            from llama_cpp import Llama
            nth = max(1, int(config.LLM_THREADS))
            self.llm = Llama(model_path=str(config.LLM_MODEL), n_ctx=config.LLM_CONTEXT_TOKENS,
                             n_batch=512, n_ubatch=512, n_threads=nth,
                             n_threads_batch=nth,
                             use_mmap=True, use_mlock=False,
                             flash_attn=True, verbose=False)
            try:
                from llama_cpp import LlamaRAMCache
                self.llm.set_cache(LlamaRAMCache(capacity_bytes=48 * 1024 * 1024))
            except Exception:
                pass

    def warm_load(self):
        """Load GGUF weights into RAM without overwriting overlay UI state."""
        if self.llm is not None or self.lock.locked():
            return
        if not self.lock.acquire(timeout=0.5):
            return
        try:
            self._ensure(silent=True)
            self.last_used = time.time()
        finally:
            self.lock.release()

    @contextmanager
    def _acquire_lock(self, cancel_ev=None, timeout: float = 55.0):
        from tasks import TaskCancelled
        deadline = time.monotonic() + timeout
        while True:
            if cancel_ev is not None and cancel_ev.is_set():
                raise TaskCancelled()
            if self.lock.acquire(timeout=0.2):
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("LLM busy")
        try:
            yield
        finally:
            self.lock.release()

    def _shortlist_apps(self, text: str, app_names, limit: int = 35):
        """Send only top relevant + common apps; score per token so multi-app prompts hit all targets."""
        from rapidfuzz import fuzz, utils
        common = {
            "Firefox", "Google Chrome", "Visual Studio Code", "Terminal", "Files",
            "Settings", "Calculator", "Spotify", "Telegram", "VLC media player",
            "Text Editor", "LibreOffice Writer", "LibreOffice Calc", "GIMP", "Calendar",
        }
        q = utils.default_process(text)
        tokens = [w for w in q.split() if len(w) >= 3]

        def _score(name: str) -> float:
            np_ = utils.default_process(name)
            s = fuzz.partial_ratio(q, np_)
            for tok in tokens:
                s = max(s, fuzz.ratio(tok, np_), fuzz.partial_ratio(tok, np_))
            return s

        ranked = sorted(app_names, key=_score, reverse=True)
        picked = []
        for n in list(ranked[:25]) + [a for a in app_names if a in common]:
            if n not in picked:
                picked.append(n)
            if len(picked) >= limit:
                break
        return picked

    def plan(self, text: str, app_names, cancel_ev=None):
        """Return a step-by-step list of actions: [{"action": ..., "target": ...}, ...] (~15x faster, zero GBNF stall)."""
        shortlist = self._shortlist_apps(text, app_names, limit=12)
        with self._acquire_lock(cancel_ev):
            self._ensure()
            self.status("thinking", "Planning…")
            sys_prompt = (
                "Output ONLY JSON: {\"steps\":[{\"action\":\"<open|find_file|search|system|refuse|quit|pause>\",\"target\":\"<val>\"}]}\n"
                "Apps: " + ", ".join(shortlist) + "\n"
                "system targets: sleep, lock, vol_up, vol_down, vol_mute. Destructive/sudo -> refuse."
            )
            out = self.llm.create_chat_completion(
                messages=[{"role": "system", "content": sys_prompt + ("\n/no_think" if self.is_qwen3 else "")},
                          {"role": "user", "content": text}],
                temperature=0.0, max_tokens=110, stop=["\n\n"],
            )
            self.last_used = time.time()
        r = _extract_json_dict(out["choices"][0]["message"]["content"])
        if isinstance(r, dict):
            steps = r.get("steps")
            if isinstance(steps, list):
                return [
                    {"action": str(s.get("action", "none")), "target": str(s.get("target", ""))}
                    for s in steps if isinstance(s, dict) and s.get("action")
                ][:6]
            if "action" in r:
                return [{"action": str(r.get("action", "none")), "target": str(r.get("target", ""))}]
        return []

    @staticmethod
    def _summarize_spec(mode: str) -> tuple[str, str, float, int]:
        if mode == "browser_answer":
            instr = (
                "Answer the user's question in 1 to 2 short, natural spoken sentences using ONLY the provided "
                "search page content. Ignore navigation menus. Do not invent albums, movies, or unrelated facts. "
                "Plain spoken English, no markdown or bullet points."
            )
            return instr, "Reading page…", 0.1, 110
        if mode == "explain":
            return (
                "Briefly explain what this is, what it means, or why it matters in 2 short plain spoken sentences. "
                "Do not just repeat the input text verbatim."
            ), "Explaining…", 0.25, 130
        if mode == "draft":
            instr = (
                "You are drafting a message, reply, or letter on the user's behalf. "
                "Match their tone, preferences, and context. Output ONLY the ready-to-send text."
            )
            return instr, "Drafting…", 0.45, 240
        if mode == "inbox":
            instr = (
                "This is the visible text of the user's inbox or notifications page. In short spoken sentences, say "
                "who the latest 3 to 5 conversations or notifications are from and the gist of each, newest first. "
                "Ignore menus, buttons, ads and suggestions. If no messages are visible, say so. No markdown."
            )
            return instr, "Reading your messages…", 0.1, 170
        if mode == "chat":
            instr = (
                f"You are Delilah speaking directly to {_who()} in first person. "
                "Be warm, natural, expressive, and conversational in plain spoken English (no markdown or bullets). "
                "Optionally start with one mood tag — [jovial], [curious], [stern], [calm], or [urgent] — "
                "when the moment calls for it (omit for neutral replies)."
            )
            return instr, "Thinking…", 0.55, 180
        return "Summarize this in 1 to 2 short spoken sentences.", "Summarizing…", 0.1, 110

    def summarize(self, text: str, mode: str = "summarize", cancel_ev=None, silent: bool = False) -> str:
        """Concise 1-2 sentence spoken summary/explanation (Cloud Boost if configured, else local Qwen)."""
        instr, label, temp, max_toks = self._summarize_spec(mode)
        if not silent:
            self.status("thinking", label)
        try:
            import cloud_llm
            ans = cloud_llm.summarize(text[:3000], instr, max_tokens=max_toks)
            if ans:
                return ans
        except Exception:
            pass
        with self._acquire_lock(cancel_ev):
            self._ensure(silent=silent)
            if not silent:
                self.status("thinking", label)
            out = self.llm.create_chat_completion(
                messages=[{"role": "system", "content": instr + ("\n/no_think" if self.is_qwen3 else "")},
                          {"role": "user", "content": text[:2400]}],
                temperature=temp,
                max_tokens=max_toks,
            )
            self.last_used = time.time()
        return out["choices"][0]["message"]["content"].strip()

    def classify_urgency(self, app: str, sender: str, body: str, contact_ctx: str = "", cancel_ev=None) -> bool:
        """Fast silent YES/NO check for implicit urgency, distress, or someone needing help."""
        instr = (
            "You triage incoming notifications. Reply with ONLY 'YES' or 'NO'.\n"
            "Reply YES if the message implies urgency, time-sensitivity, someone needing help, "
            "distress, an emergency, someone waiting on the user, a missed call, a deadline/payment/invoice "
            "issue, or a direct request expecting a quick reply — even without explicit keywords like 'urgent'.\n"
            "Reply NO for casual chat, jokes, memes, marketing, spam, or routine FYI updates."
        )
        user_msg = (
            f"App: {app}\nSender: {sender}\n"
            + (f"Contact info: {contact_ctx[:240]}\n" if contact_ctx else "")
            + f"Message: {body[:500]}"
        )
        try:
            import cloud_llm
            ans = cloud_llm.summarize(user_msg, instr, max_tokens=8)
            if ans:
                return ans.strip().upper().startswith("YES")
        except Exception:
            pass
        try:
            with self._acquire_lock(cancel_ev):
                self._ensure(silent=True)
                out = self.llm.create_chat_completion(
                    messages=[
                        {"role": "system", "content": instr + ("\n/no_think" if self.is_qwen3 else "")},
                        {"role": "user", "content": user_msg},
                    ],
                    temperature=0.0,
                    max_tokens=4,
                )
                self.last_used = time.time()
            ans = (out["choices"][0]["message"]["content"] or "").strip().upper()
            return ans.startswith("YES")
        except Exception:
            return False

    def chat_stream(self, system: str, messages: list[dict], cancel_ev=None):
        """Yield a multi-turn conversational reply live (Cloud Boost if configured, else local)."""
        self.status("thinking", "Thinking…")
        try:
            import cloud_llm
            ans = cloud_llm.chat_text(system, messages, max_tokens=config.CHAT_MAX_TOKENS)
            if ans:
                yield ans
                return
        except Exception:
            pass
        with self._acquire_lock(cancel_ev):
            self._ensure()
            self.status("thinking", "Thinking…")
            stream = self.llm.create_chat_completion(
                messages=[{"role": "system", "content": system + ("\n/no_think" if self.is_qwen3 else "")}]
                + messages,
                temperature=0.7,
                top_p=0.9,
                repeat_penalty=1.1,
                max_tokens=config.CHAT_MAX_TOKENS,
                stream=True,
            )
            # try/finally: the caller may stop early (sentence cap); without this, last_used stays
            # stale and the idle reaper unloads the model, losing its cached conversation prefix.
            import cpu_governor
            cpu_governor.reset_throttle_window()
            try:
                for chunk in stream:
                    if cancel_ev is not None and cancel_ev.is_set():
                        break
                    cpu_governor.throttle()
                    delta = ((chunk.get("choices") or [{}])[0].get("delta") or {}).get("content", "")
                    if delta:
                        yield delta
            finally:
                self.last_used = time.time()

    def summarize_stream(self, text: str, mode: str = "summarize", cancel_ev=None):
        """Yield LLM text tokens live (Cloud SSE first if configured, seamless fallback to local Qwen)."""
        instr, label, temp, max_toks = self._summarize_spec(mode)
        self.status("thinking", label)
        yielded = False
        try:
            import cloud_llm
            for tok in cloud_llm.summarize_stream(text[:3000], instr, max_tokens=max_toks):
                if cancel_ev is not None and cancel_ev.is_set():
                    return
                if tok:
                    yielded = True
                    yield tok
            if yielded:
                return
        except Exception:
            if yielded:
                return
        with self._acquire_lock(cancel_ev):
            self._ensure()
            self.status("thinking", label)
            stream = self.llm.create_chat_completion(
                messages=[{"role": "system", "content": instr + ("\n/no_think" if self.is_qwen3 else "")},
                          {"role": "user", "content": text[:2400]}],
                temperature=temp,
                max_tokens=max_toks,
                stream=True,
            )
            import cpu_governor
            cpu_governor.reset_throttle_window()
            for chunk in stream:
                if cancel_ev is not None and cancel_ev.is_set():
                    break
                cpu_governor.throttle()
                delta = ((chunk.get("choices") or [{}])[0].get("delta") or {}).get("content", "")
                if delta:
                    yield delta
            self.last_used = time.time()
