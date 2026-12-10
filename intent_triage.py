"""Sub-1-second speech triage & intent router for Delilah (<15 ms).

Distinguishes instantly between:
  1. Ambient room chatter / self-talk / fillers -> ignore silently (0 ms LLM)
  2. Polite closings ("thanks", "good job") -> instant brief acknowledgement
  3. Questions & bare topic phrases ("What is synchronous programming?",
     "Synchronous programming.") -> instant web_search via SearXNG/ddgs (<1 s)
  4. Complex / deictic / multi-step requests -> full agent
"""
from __future__ import annotations

import re

# Polite closings -> instant brief ack without LLM
_THANKS_RE = re.compile(
    r"^(?:thanks?(?:\s+you)?(?:\s+very\s+much)?(?:\s+delilah)?|thank\s+you(?:\s+delilah)?|"
    r"appreciate\s+it|good\s+job|well\s+done|nice\s+one)[.!?,\s]*$",
    re.I,
)

# Ambient room speech / fillers / self-talk -> ignore silently
_AMBIENT_EXACT_RE = re.compile(
    r"^(?:all\s+done|i'?m\s+done|done\s+now|i'?ll\s+be\s+back(?:\s+with\s+you)?|"
    r"be\s+right\s+back|brb|alright\s*,?\s*back\s+on|back\s+on|i'?m\s+back|"
    r"i'?m\s+coming|one\s+sec(?:ond)?|hold\s+on|wait\s+a\s+(?:sec|second|minute)|"
    r"never\s*mind|forget\s+it|nothing|no+\s+(?:no+\s*)+|everyone\b.*|"
    r"uh\s*huh|yeah|yep|yup|nope|ok(?:ay)?|alright|fine|sure|cool|nice|wow|"
    r"hmm+|uh+|um+|oh+|ah+|sorry|excuse\s+me|pardon(?:\s+me)?|hello\??)[.!?,\s]*$",
    re.I,
)

# Conversational first/third-person chatter with no question mark and no tool verb
_CHATTER_START_RE = re.compile(
    r"^(?:i'?ll\s+be|i'?m\s+(?:just|going|coming|leaving|back|here|not)|"
    r"we'?re\s+(?:just|going|back|good)|you\s+guys|everyone\s*,|"
    r"he'?s\s+|she'?s\s+|they'?re\s+)",
    re.I,
)

_ACTION_OR_Q_RE = re.compile(
    r"\b(?:what|who|where|when|why|how|which|tell|explain|define|search|find|open|launch|"
    r"close|play|pause|stop|skip|next|previous|set|add|remind|wake|timer|alarm|"
    r"schedule|calendar|check|read|write|draft|send|reply|click|scroll|type|remember|"
    r"recall|summarize|summarise|translate|weather|forecast|news|time|date|volume|"
    r"mute|lock|sleep|snap|maximize|minimize|help|fix|show|hide|turn)\b",
    re.I,
)

_DEICTIC_RE = re.compile(
    r"\b(?:this|that|these|those|it|here|selected|highlighted|clipboard|screen|window|above|below)\b",
    re.I,
)

_EXPLICIT_Q_RE = re.compile(
    r"^(?:what(?:'s|\s+is|\s+are|\s+was|\s+were)|who(?:'s|\s+is|\s+are|\s+was)|"
    r"where(?:'s|\s+is|\s+are)|when(?:'s|\s+is|\s+was)|why(?:'s|\s+is|\s+are|\s+do|\s+does)|"
    r"how\s+(?:do|does|did|is|are|to|long|much|many|tall|old|far)|"
    r"explain|define|meaning\s+of|tell\s+me\s+about|search(?:\s+for)?|look\s+up|google)\b",
    re.I,
)

_PERSONAL_RE = re.compile(r"\b(?:my|our|me|i)\b", re.I)


def triage_ambient(cmd: str) -> str | None:
    """Return 'ignore', 'ack', or None if `cmd` looks like a real request (<1 ms)."""
    s = (cmd or "").strip()
    if not s:
        return "ignore"
    if _THANKS_RE.match(s):
        return "ack"
    if _AMBIENT_EXACT_RE.match(s):
        return "ignore"
    # Repeated word stutter from STT (e.g. "no, no, no, no, no")
    words = re.findall(r"[a-z']+", s.lower())
    if len(words) >= 3 and len(set(words)) <= 2 and words[-1] in ("no", "yes", "yeah", "ok", "okay", "um", "uh"):
        return "ignore"
    # Conversational chatter with no question/action verb
    if _CHATTER_START_RE.match(s) and "?" not in s and not _ACTION_OR_Q_RE.search(s):
        return "ignore"
    return None


_CONV_START_RE = re.compile(
    r"^(?:can|could|would|will|should|please|so|well|hey|delilah|let'?s|i\s+want|i\s+need|i'?d\s+like)\b",
    re.I,
)
_DANGLING_END_RE = re.compile(
    r"(?:\.{2,}|[-—:]|\b(?:to|for|with|and|or|the|a|an|of|in|on|at|from|about|into|that|which|because))$",
    re.I,
)


_WIDGET_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\b(?:open|show|view)\s+(?:my\s+)?(?:clipboard|clips|clipboard\s+history|copied\s+items)\b", re.I), "clip_open"),
    (re.compile(r"\b(?:open|show|view)\s+(?:my\s+)?(?:drop\s+shelf|shelf|stashed\s+files)\b", re.I), "shelf_open"),
    (re.compile(r"\b(?:play|start|turn\s+on)\s+(?:brown\s+noise|focus\s+noise|white\s+noise)\b", re.I), "sound_brown"),
    (re.compile(r"\b(?:play|start|turn\s+on)\s+(?:warm\s+)?rain(?:\s+sounds?|\s+noise)?\b", re.I), "sound_rain"),
    (re.compile(r"\b(?:play|start|turn\s+on)\s+(?:deep\s+)?drone(?:\s+sound)?\b", re.I), "sound_drone"),
    (re.compile(r"\b(?:stop|pause|turn\s+off|mute)\s+(?:the\s+)?(?:brown\s+noise|rain\s+sounds?|drone|focus\s+sound|background\s+noise)\b", re.I), "sound_stop"),
    (re.compile(r"\b(?:ocr|extract\s+text\s+from|snap\s+and\s+read)\s+(?:my\s+|the\s+)?screen\b", re.I), "lens_ocr"),
    (re.compile(r"\b(?:switch\s+to\s+|enable\s+|set\s+)?power\s*[-\s]?saver(?:\s+mode)?\b", re.I), "power_saver"),
    (re.compile(r"\b(?:switch\s+to\s+|enable\s+|set\s+)?balanced\s+power(?:\s+mode)?\b", re.I), "power_balanced"),
    (re.compile(r"\b(?:switch\s+to\s+|enable\s+|set\s+)?performance\s+(?:power\s+)?mode\b", re.I), "power_perf"),
    (re.compile(r"\b(?:dollar\s+to\s+naira|usd\s+to\s+ngn|exchange\s+rate\s+today|how\s+much\s+is\s+(?:a\s+|one\s+)?dollar)\b", re.I), "fx_rate"),
    (re.compile(r"\b(?:resume|continue\s+reading|play)\s+(?:my\s+)?book\b", re.I), "book_play"),
    (re.compile(r"\b(?:pause|stop\s+reading)\s+(?:my\s+)?book\b", re.I), "book_pause"),
]


def fast_widget_intent(cmd: str) -> str | None:
    """Zero-LLM (<0.3 ms) direct intent match for smart widgets, soundscapes, FX, power & reader."""
    s = (cmd or "").strip()
    if not s:
        return None
    for pat, key in _WIDGET_PATTERNS:
        if pat.search(s):
            return key
    return None


def fast_route_intent(cmd: str) -> tuple[str, str]:
    """Classify a non-skill command in <5 ms: ('web_search'|'agent', query)."""
    s = (cmd or "").strip()
    low = s.lower()

    # Never hijack deictic/screen/personal/compound/truncated/conversational requests away from agent
    if (
        _DEICTIC_RE.search(low)
        or " and then " in low
        or _PERSONAL_RE.search(low)
        or _CONV_START_RE.match(s)
        or _DANGLING_END_RE.search(s)
    ):
        return ("agent", s)

    # Clear factual question or explicit search/explain/define
    if _EXPLICIT_Q_RE.match(s):
        q = re.sub(r"^(?:search(?:\s+for)?|look\s+up|google)\s+", "", s, flags=re.I).strip(" ?.!")
        return ("web_search", q or s)

    # Strict bare topic / noun phrase (2-4 words, no action verb, not dangling) -> e.g. "Synchronous programming."
    words = re.findall(r"[a-zA-Z0-9'-]+", s)
    if 2 <= len(words) <= 4 and not _ACTION_OR_Q_RE.search(low):
        topic = " ".join(words)
        return ("web_search", f"what is {topic}")

    return ("agent", s)

