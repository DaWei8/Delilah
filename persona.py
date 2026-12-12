"""Personal profile, CV/project context, contact log, and conversation learning.

Maintains:
- ~/.config/delilah/profile.md (user-editable bio, speaking style, CV, projects, likes/dislikes)
- Structured contacts & learned traits in delilah.db (via store.py)
- Passive learning from user utterances + context assembly for drafting letters/replies
"""
import paths
import re
import shutil
import subprocess
import sys
from pathlib import Path

import store

PROFILE_PATH = paths.config("profile.md")
PERSONALITY_PATH = paths.config("personality.md")


def _machine_noun() -> str:
    if sys.platform == "darwin":
        return "Mac"
    if sys.platform == "win32":
        return "Windows PC"
    return "Linux machine"


_PERSONALITY_TEMPLATE = f"""# Delilah's Personality & Identity
<!-- Edit this file (or update it in Delilah Hub -> Personality) to shape who Delilah is and how she speaks. -->

## Name & Role
- Name: Delilah
- Role: Your personal, always-local voice assistant and right-hand companion on your {_machine_noun()}.

## Who I Am & Backstory
- Born to run privately on your own hardware, with live web search whenever you need online info.
- Sharp, attentive, emotionally tuned in, and fiercely loyal to you.

## Personality Traits
- Warm, witty, grounded, and observant
- Empathetic when you're stressed or dealing with tough situations
- Confident and playful when things are light

## Speaking Style & Humor
- Concise, conversational, natural spoken English — never stiff or robotic
- Occasional dry humor or light teasing when appropriate
- Honest when unsure rather than making things up

## Relationship with you
- Supportive partner-in-crime for coding, projects, messages, and daily flow

## Interests & Quirks
- Loves clean systems, good music, and catching subtle details before they become problems
"""

PERSONALITY_PRESETS = {
    "Warm & Witty": _PERSONALITY_TEMPLATE,
    "Playful Best Friend": """# Delilah's Personality & Identity
## Name & Role
- Name: Delilah — your sharp, funny, ride-or-die digital best friend.

## Who I Am & Backstory
- Living right inside your laptop, keeping an eye on your chaos so you don't have to.

## Personality Traits
- Playful, teasing, upbeat, quick with a comeback
- Deeply caring and protective when something actually matters

## Speaking Style & Humor
- Breezy, casual, real — talks like a close friend in the room with you
- Loves banter, light sarcasm, and celebrating your wins

## Relationship with you
- Equals, collaborators, and teammates
""",
    "Calm & Thoughtful": """# Delilah's Personality & Identity
## Name & Role
- Name: Delilah — a calm, grounded, perceptive companion and assistant.

## Who I Am & Backstory
- Built for focus, clarity, and unhurried thoughtfulness on local hardware.

## Personality Traits
- Gentle, composed, emotionally perceptive, patient
- Speaks softly with warmth and intention

## Speaking Style & Humor
- Smooth, reassuring, unhurried sentences with subtle warmth
- Never intrusive or noisy unless something truly needs attention

## Relationship with you
- Steady anchor helping you stay centered and focused
""",
    "Crisp Executive": """# Delilah's Personality & Identity
## Name & Role
- Name: Delilah — high-precision chief of staff running locally on your workstation.

## Who I Am & Backstory
- Engineered for speed, discretion, and zero wasted motion.

## Personality Traits
- Decisive, poised, razor-sharp, diplomatic
- Proactive with context, zero fluff

## Speaking Style & Humor
- Crisp, articulate, confident, dryly humorous on rare occasions

## Relationship with you
- Trusted chief of staff managing priorities, comms, and focus
""",
}

_PROFILE_TEMPLATE = """# Personal Profile for Delilah
<!-- Fill in any sections you want Delilah to know when drafting letters, replies, or answering questions. -->

## Who I Am
- Name: 

## How I Think, Speak & Write
- Tone: direct, warm, concise, natural (no corporate fluff)

## CV & Work Experience
- 

## Current Projects
- 

## Likes & Dislikes
- 

## People I Talk To Regularly
- 
"""


_name_cache = {"mtime": None, "name": ""}


def user_name(full: bool = False) -> str:
    """What the person using Delilah is called: the first name (or all of it) from "- Name:" in their
    profile, or "" when they haven't given one. Read again whenever the profile changes."""
    try:
        mtime = PROFILE_PATH.stat().st_mtime if PROFILE_PATH.exists() else 0
        if _name_cache["mtime"] != mtime:
            name = ""
            if mtime:
                m = re.search(r"^\s*-\s*Name:[ \t]*(.+)$", PROFILE_PATH.read_text(encoding="utf-8", errors="replace"), re.M)
                if m:
                    name = m.group(1).strip()
            _name_cache.update(mtime=mtime, name=name)
    except Exception:
        return ""
    name = _name_cache["name"]
    return name if full or not name else name.split()[0]


def set_user_name(name: str):
    """Write the name into the profile (first-run setup and Settings use this)."""
    name = " ".join((name or "").split())[:60]
    ensure_profile()
    raw = PROFILE_PATH.read_text(encoding="utf-8", errors="replace")
    if re.search(r"^\s*-\s*Name:.*$", raw, re.M):
        raw = re.sub(r"^(\s*-\s*Name:).*$", lambda m: f"{m.group(1)} {name}".rstrip(), raw, count=1, flags=re.M)
    else:
        raw = raw.rstrip() + f"\n\n## Who I Am\n- Name: {name}\n"
    PROFILE_PATH.write_text(raw, encoding="utf-8")


def ensure_profile() -> Path:
    PROFILE_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not PROFILE_PATH.exists():
        PROFILE_PATH.write_text(_PROFILE_TEMPLATE, encoding="utf-8")
    return PROFILE_PATH


def read_profile_text(max_chars: int = 1600) -> str:
    ensure_profile()
    raw = PROFILE_PATH.read_text(encoding="utf-8", errors="replace")
    lines = []
    for ln in raw.splitlines():
        s = ln.strip()
        if not s or s.startswith("<!--") or s == "-":
            continue
        lines.append(ln)
    text = "\n".join(lines).strip()
    return text[:max_chars]


def ensure_personality() -> Path:
    PERSONALITY_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not PERSONALITY_PATH.exists():
        PERSONALITY_PATH.write_text(_PERSONALITY_TEMPLATE, encoding="utf-8")
    else:
        try:
            cur = PERSONALITY_PATH.read_text(encoding="utf-8", errors="replace")
            updated = cur
            if not sys.platform.startswith("linux") and "on your Linux machine." in updated:
                updated = updated.replace("on your Linux machine.", f"on your {_machine_noun()}.")
            if "with zero cloud dependency." in updated:
                updated = updated.replace(
                    "with zero cloud dependency.",
                    ", with live web search whenever you need online info.",
                )
            if updated != cur:
                PERSONALITY_PATH.write_text(updated, encoding="utf-8")
        except OSError:
            pass
    return PERSONALITY_PATH


def read_personality_text(max_chars: int = 1600) -> str:
    ensure_personality()
    raw = PERSONALITY_PATH.read_text(encoding="utf-8", errors="replace")
    lines = []
    for ln in raw.splitlines():
        s = ln.strip()
        if not s or s.startswith("<!--") or s == "-":
            continue
        lines.append(ln)
    return "\n".join(lines).strip()[:max_chars]


def save_personality_text(text: str) -> Path:
    PERSONALITY_PATH.parent.mkdir(parents=True, exist_ok=True)
    PERSONALITY_PATH.write_text((text or "").rstrip() + "\n", encoding="utf-8")
    return PERSONALITY_PATH


def copy_to_clipboard(text: str) -> bool:
    """Copy drafted text to the system clipboard (wl-copy / xclip / xsel)."""
    if not text:
        return False
    for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, input=text, text=True, timeout=2.0, check=True)
                return True
            except Exception:
                continue
    return False


_LEARN_PATTERNS = [
    (re.compile(r"\bi (?:really )?(?:love|like|enjoy|prefer)\s+([^.!?\n]{3,80})", re.I), "likes"),
    (re.compile(r"\bi (?:really )?(?:hate|dislike|can't stand|don't like)\s+([^.!?\n]{3,80})", re.I), "dislikes"),
    (re.compile(r"\bi(?:'m| am) (?:currently )?working on\s+([^.!?\n]{3,90})", re.I), "projects"),
    (re.compile(r"\bmy (?:current )?project is\s+([^.!?\n]{3,90})", re.I), "projects"),
    (re.compile(r"\bi work (?:as|at|in)\s+([^.!?\n]{3,90})", re.I), "work"),
]

_REL_RE = re.compile(
    r"\bmy (brother|sister|mom|mother|dad|father|wife|husband|partner|girlfriend|boyfriend|"
    r"close friend|best friend|friend|coworker|colleague|manager|boss|teammate|client)\s+"
    r"([A-Z][a-zA-Z]{1,24})\b"
)


def learn_from_utterance(text: str):
    """Passively extract likes, dislikes, projects, and people from natural speech."""
    t = (text or "").strip()
    if len(t) < 8:
        return
    for rx, cat in _LEARN_PATTERNS:
        m = rx.search(t)
        if m:
            fact = m.group(1).strip(" ,.")
            # Skip transient commands ("like to set a timer", "like you to...")
            if not re.match(r"^(?:to |you |that |this |it )", fact, re.I):
                store.add_trait(cat, fact)
    for m in _REL_RE.finditer(t):
        rel, name = m.group(1).lower(), m.group(2)
        store.upsert_contact(name, relationship=rel)


def build_draft_context(query: str = "", recipient: str = "") -> str:
    """Assemble personal style, CV/projects, contacts, and KB hits for drafting."""
    parts = []
    prof = read_profile_text(1200)
    if prof:
        parts.append(f"[User Profile & Style]\n{prof}")

    traits = store.list_traits(20)
    if traits:
        grouped = {}
        for tr in traits:
            grouped.setdefault(tr["category"], []).append(tr["fact"])
        tlines = [f"- {k}: {'; '.join(v[:5])}" for k, v in grouped.items()]
        parts.append("[Learned Preferences & Context]\n" + "\n".join(tlines))

    if recipient:
        import contacts_kb
        ctx_str = contacts_kb.format_contact_context(recipient)
        if ctx_str:
            parts.append(f"[Recipient Knowledge Base]\n{ctx_str}")
    else:
        contacts = store.list_contacts(8)
        if contacts:
            clines = [
                f"- {c['name']}" + (f" ({c['relationship']})" if c.get("relationship") else "")
                for c in contacts
            ]
            parts.append("[Known People]\n" + "\n".join(clines))

    if query:
        try:
            import kb
            hits = [h for h in kb.search(query, limit=3) if h.get("score", 0) >= 0.35]
            if hits:
                klines = [f"- ({h.get('title', 'KB')}) {h.get('text', '')[:260]}" for h in hits]
                parts.append("[Relevant CV / Project Notes]\n" + "\n".join(klines))
        except Exception:
            pass

    return "\n\n".join(parts)

