"""Delilah automations: "when <trigger>, do <actions>".

Triggers (what starts it)                        Actions (what happens next)
  time          every day / weekdays at 08:30      say       speak a sentence
  interval      every N minutes                    notify    desktop notification
  voice         when you say a phrase              open      an app, a link, a file or folder
  email         new Gmail (category/sender/words)  command   anything you could ask Delilah
  notification  an app notification (WhatsApp…)    webhook   POST the event to a URL
  app_open      you open / switch to an app        wait      pause N seconds
  calendar      N minutes before an event          shell     terminal command (Hub only)
  battery       battery drops below N %
  file          a new file appears in a folder
  web           a website / RSS feed changes
  webhook       an outside app calls a local URL
  startup       Delilah starts (you log in)

Lightweight on purpose: one background thread that only checks the trigger types you use,
plus a tiny HTTP listener on 127.0.0.1 for webhooks. Sentences are understood with rules,
not a language model, so building one by voice is instant.
Delilah never sends messages or posts by herself, and automations can't either.
"""
from __future__ import annotations

import datetime as dt
import fnmatch
import hashlib
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

import config
import store

PORT = int(getattr(config, "AUTOMATION_PORT", 8768))

TRIGGERS = {
    "time": "At a time",
    "interval": "Every few minutes",
    "voice": "When I say…",
    "email": "New email",
    "notification": "App notification",
    "app_open": "When I open an app",
    "calendar": "Before a calendar event",
    "battery": "Low battery",
    "file": "New file in a folder",
    "web": "Website or feed updates",
    "webhook": "Webhook (outside app)",
    "startup": "When Delilah starts",
}
ACTIONS = {
    "say": "Say",
    "notify": "Show a notification",
    "open": "Open",
    "command": "Ask Delilah to…",
    "webhook": "Call a webhook",
    "wait": "Wait",
    "shell": "Run a terminal command",
}
# what "read it to me" means for each trigger
READ_IT = {
    "email": "Email from {from}: {subject}.",
    "notification": "{app}: {sender}. {text}",
    "web": "{title} has something new: {text}",
    "file": "New file in {folder}: {file}.",
    "calendar": "{title} starts in {minutes} minutes.",
    "battery": "Battery is at {percent} percent.",
    "webhook": "{text}",
}
_NEVER_SEND = re.compile(r"\b(send|forward|post|tweet|publish|reply|dm|whatsapp \w+|text (?!me\b)\w+|message (?:him|her|them)|email (?!me\b)\w+)\b", re.I)
DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS automations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    about TEXT DEFAULT '',
    enabled INTEGER DEFAULT 1,
    trigger TEXT NOT NULL,          -- JSON {type, ...}
    cond TEXT DEFAULT '{}',         -- JSON {days: [0-6], start: "HH:MM", end: "HH:MM"}
    actions TEXT NOT NULL,          -- JSON [{type, text}]
    state TEXT DEFAULT '{}',        -- JSON: what the trigger last saw (feeds, folders)
    token TEXT DEFAULT '',
    created REAL NOT NULL,
    updated REAL NOT NULL,
    last_run REAL DEFAULT 0,
    runs INTEGER DEFAULT 0,
    last_result TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS automation_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    auto_id INTEGER,
    name TEXT,
    ts REAL,
    event TEXT,
    ok INTEGER,
    detail TEXT
);
"""
_ready = False
_lock = threading.Lock()


def _ensure():
    global _ready
    if not _ready:
        with _lock, store.db() as con:
            con.executescript(_SCHEMA)
        _ready = True


# ---------------------------------------------------------------------- storage
def _row(r) -> dict:
    d = dict(r)
    for k, default in (("trigger", {}), ("cond", {}), ("actions", []), ("state", {})):
        try:
            d[k] = json.loads(d.get(k) or "null") or default
        except Exception:
            d[k] = default
    return d


def all_automations() -> list[dict]:
    _ensure()
    with store.db() as con:
        return [_row(r) for r in con.execute("SELECT * FROM automations ORDER BY id")]


def get(auto_id: int) -> dict | None:
    _ensure()
    with store.db() as con:
        r = con.execute("SELECT * FROM automations WHERE id=?", (auto_id,)).fetchone()
    return _row(r) if r else None


def save(a: dict) -> int:
    """Insert or update. Returns the id."""
    _ensure()
    problem = validate(a)
    if problem:
        raise ValueError(problem)
    now = time.time()
    trig = dict(a["trigger"])
    token = a.get("token") or (secrets.token_hex(8) if trig.get("type") == "webhook" else "")
    vals = (a.get("name") or describe_trigger(trig)[:40], a.get("about", ""), int(a.get("enabled", 1)),
            json.dumps(trig), json.dumps(a.get("cond") or {}), json.dumps(a["actions"]), token, now)
    with _lock, store.db() as con:
        if a.get("id"):
            con.execute("UPDATE automations SET name=?, about=?, enabled=?, trigger=?, cond=?, actions=?, token=?, "
                        "updated=? WHERE id=?", vals + (a["id"],))
            return int(a["id"])
        cur = con.execute("INSERT INTO automations(name, about, enabled, trigger, cond, actions, token, updated, "
                          "created) VALUES(?,?,?,?,?,?,?,?,?)", vals + (now,))
        return int(cur.lastrowid)


def set_enabled(auto_id: int, on: bool):
    _ensure()
    with _lock, store.db() as con:
        con.execute("UPDATE automations SET enabled=?, updated=? WHERE id=?", (int(on), time.time(), auto_id))


def delete(auto_id: int):
    _ensure()
    with _lock, store.db() as con:
        con.execute("DELETE FROM automations WHERE id=?", (auto_id,))


def recent_runs(limit: int = 30) -> list[dict]:
    _ensure()
    with store.db() as con:
        return [dict(r) for r in con.execute("SELECT * FROM automation_runs ORDER BY id DESC LIMIT ?", (limit,))]


def _version() -> tuple:
    _ensure()
    with store.db() as con:
        r = con.execute("SELECT count(*), coalesce(max(updated), 0) FROM automations").fetchone()
    return (r[0], r[1])


def webhook_url(a: dict) -> str:
    return f"http://127.0.0.1:{PORT}/hook/{a.get('token', '')}"


def find(name: str) -> dict | None:
    """Automation by '#3', exact name, or the closest name."""
    name = name.strip().lower().strip("“”\"'.")
    m = re.match(r"^#?(\d+)$", name)
    autos = all_automations()
    if m:
        return next((a for a in autos if a["id"] == int(m.group(1))), None)
    name = re.sub(r"\b(?:the|my|automation|routine)\b", " ", name).strip()
    name = " ".join(name.split())
    if not name:
        return None
    for a in autos:
        if a["name"].lower() == name:
            return a
    from rapidfuzz import fuzz
    best = max(autos, key=lambda a: fuzz.partial_ratio(name, a["name"].lower()), default=None)
    if best and fuzz.partial_ratio(name, best["name"].lower()) >= 80:
        return best
    return None


# ---------------------------------------------------------------------- understanding sentences
_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "ten": 10, "fifteen": 15, "twenty": 20,
        "thirty": 30, "forty five": 45, "sixty": 60, "half an": 30, "an": 1, "a": 1}
_TIME_RE = r"(?:(\d{1,2})(?::|\.)?(\d{2})?\s*(a\.?m\.?|p\.?m\.?)?|noon|midday|midnight)"


def _num(s: str) -> int | None:
    s = (s or "").strip().lower()
    if s.isdigit():
        return int(s)
    return _NUM.get(s)


def _parse_clock(m) -> str | None:
    whole = m.group(0).lower()
    if "noon" in whole or "midday" in whole:
        return "12:00"
    if "midnight" in whole:
        return "00:00"
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").replace(".", "")
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if h > 23 or mi > 59:
        return None
    return f"{h:02d}:{mi:02d}"


def _days(text: str) -> list[int]:
    low = text.lower()
    if re.search(r"\bweekdays?\b|\bwork ?days?\b|monday to friday|mon(?:day)?\s*-\s*fri(?:day)?", low):
        return [0, 1, 2, 3, 4]
    if re.search(r"\bweekends?\b", low):
        return [5, 6]
    out = []
    for i, d in enumerate(["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]):
        if re.search(rf"\b(?:{d}|{d[:3]})s?\b", low):
            out.append(i)
    return out


def _clean(s: str) -> str:
    return " ".join((s or "").strip(" ,.;:!?\"'“”").split())


_BASE_VERBS = ("say|tell|read|notify|alert|remind|open|launch|start|play|pause|mute|unmute|show|add|set|turn|"
               "summari[sz]e|check|run|wait|call|ping|search|look|lock|take|create|put|give|switch|close|log|note|"
               "save|write|draft|copy|go|send|forward|reply|post|let|announce|speak")
_VERBS = rf"(?:{_BASE_VERBS})(?:s|es)?"
_CUT = rf"(?=\s*(?:,|\bthen\b|$)|\s+{_VERBS}\b)"


def parse_trigger(text: str) -> tuple[dict | None, tuple[int, int]]:
    """(trigger, (start, end) of the words that described it) or (None, (0, 0))."""
    t = text
    low = t.lower()
    m = re.search(r"\bwhen(?:ever)? (?:i|you hear me) (?:say|tell you)\s*[,:]?\s*[\"“']?(.+?)[\"”']?(?=\s*(?:,|\bthen\b|$))", t, re.I)
    if m and "," not in t[m.start():] and " then " not in t[m.end():].lower():
        m2 = re.search(r"\bwhen(?:ever)? (?:i|you hear me) (?:say|tell you)\s*[\"“']?(.+?)[\"”']?" + _CUT, t, re.I)
        if m2 and _clean(m2.group(1)):
            m = m2
    if m:
        return {"type": "voice", "phrase": _clean(m.group(1)).lower()}, m.span()
    m = re.search(r"\bevery (\d+|one|two|five|ten|fifteen|twenty|thirty|half an|an|a)?\s*(min(?:ute)?s?|hours?)\b", low)
    if m:
        n = _num(m.group(1) or "1") or 1
        mins = n * 60 if m.group(2).startswith("hour") else n
        return {"type": "interval", "minutes": max(1, mins)}, m.span()
    m = re.search(r"\b(\d+|five|ten|fifteen|twenty|thirty)\s*min(?:ute)?s? before (?:my |a |an |each |every |any )?"
                  r"(?:meetings?|events?|calls?|appointments?)\b", low) or \
        re.search(r"\bbefore (?:my |a |an |each |every |any )?(?:meetings?|events?|calls?|appointments?)( start)?\b", low)
    if m:
        n = _num(m.group(1)) if m.lastindex and m.group(1) and m.group(1) != " start" else 10
        return {"type": "calendar", "minutes_before": n or 10}, m.span()
    m = re.search(r"\bbattery (?:is |gets |goes |drops |falls )?(?:low|below|under|less than)\s*(\d+)?\s*%?(?:\s*percent)?", low)
    if m:
        return {"type": "battery", "below": int(m.group(1) or 20)}, m.span()
    m = re.search(r"\bwhen(?:ever)? (?:i )?(?:log ?in|sign in|start (?:my|the) (?:computer|laptop|pc)|"
                  r"(?:my |the )?(?:computer|laptop|pc) (?:starts|boots|turns on)|delilah starts)\b", low)
    if m:
        return {"type": "startup"}, m.span()
    m = re.search(r"\bwhen(?:ever)? (?:i )?(?:open|launch|start|switch to)\s+(?!(?:my|the) (?:computer|laptop))(.+?)"
                  + _CUT, t, re.I)
    if m:
        return {"type": "app_open", "app": _clean(m.group(1))}, m.span()
    m = re.search(r"\b(?:new |a )?(?:file|download|photo|screenshot|pdf)s? (?:is |are |gets? )?(?:added|saved|appears?|lands?|downloaded|"
                  r"shows? up|comes?)?\s*(?:to|in|into|on) (?:my |the )?(downloads?|desktop|documents|pictures|music|videos|"
                  r"~?/[\w./-]+)(?: folder)?", low)
    if m:
        folder = m.group(1)
        if not folder.startswith(("/", "~")):
            folder = "~/" + {"download": "Downloads", "downloads": "Downloads"}.get(folder, folder.title())
        pat = "*.pdf" if " pdf" in f" {m.group(0)}" else ("Screenshot*" if "screenshot" in m.group(0) else "")
        return {"type": "file", "folder": folder, "pattern": pat}, m.span()
    m = re.search(r"\b(?:webhook|zapier|ifttt|n8n|make\.com|an? (?:outside|external) (?:app|service|trigger)|"
                  r"a link (?:i|another app) can call)\b", low)
    if m:
        s = re.search(r"\bwhen(?:ever)?\b[^,]*?" + re.escape(m.group(0)) + r"[^,]*", low)
        return {"type": "webhook"}, (s.span() if s else m.span())
    m = re.search(r"\b(?:when(?:ever)?|if) (?:there(?:'s| is) )?(?:a )?(?:new )?(?:post|article|update|change|item)s?\s*"
                  r"(?:on|at|in|from) (https?://\S+|[\w-]+(?:\.[\w-]+)+(?:/\S*)?)|"
                  r"\bwhen(?:ever)? (https?://\S+|[\w-]+(?:\.[\w-]+)+(?:/\S*)?) (?:changes|updates|posts|has (?:a )?new)\b(?:\s+(?:posts?|articles?|items?|updates?|episodes?|videos?))?", t, re.I)
    if m:
        url = (m.group(1) or m.group(2)).rstrip(".,")
        if not url.startswith("http"):
            url = "https://" + url
        return {"type": "web", "url": url}, m.span()
    em = re.search(r"\b(?:when(?:ever)?|if)\b[^,]*?\b(?:e-?mails?|gmail|mail)\b[^,]*", t, re.I)
    if em:
        seg = em.group(0)
        tr = {"type": "email"}
        mc = re.search(r"\b(urgent|important|casual|nonsense|updates?)\b", seg, re.I)
        if mc:
            tr["category"] = {"update": "updates"}.get(mc.group(1).lower(), mc.group(1).lower())
        ms = re.search(r"\bfrom\s+(.+?)(?=\s+(?:about|with|that|which|mentioning|arrives|comes|lands|says|saying)\b|\s+"
                       + _VERBS + r"\b|$)", seg, re.I)
        if ms:
            tr["sender"] = _clean(ms.group(1))
        mw = re.search(r"\b(?:about|mentioning|with the words?|that says|containing|subject)\s+[\"“']?(.+?)[\"”']?"
                       r"(?=\s+(?:arrives?|comes in|lands)\b|\s+" + _VERBS + r"\b|$)", seg, re.I)
        if mw:
            tr["contains"] = _clean(mw.group(1))
        mq = re.search(r"\b(?:saying|that says)\s+[\"“']?(.+?)[\"”']?$", seg, re.I)
        if mq:
            tr["contains"] = _clean(mq.group(1))
        cut = re.search(r"\b" + _VERBS + r"\b", seg[5:mq.start() if mq else len(seg)], re.I)
        end = em.start() + (5 + cut.start() if cut else len(seg))
        return tr, (em.start(), end)
    nm = re.search(r"\b(?:when(?:ever)?|if)\b[^,]*?\b(whatsapp|telegram|slack|discord|signal|teams|messenger|instagram|"
                   r"linkedin|notification|text message|sms)\b[^,]*", t, re.I)
    if nm:
        seg = nm.group(0)
        app = nm.group(1).lower()
        tr = {"type": "notification", "app": "" if app in ("notification", "text message", "sms") else app}
        ms = re.search(r"\bfrom\s+(.+?)(?=\s+(?:about|with|that|on|in|mentioning|says|saying)\b|\s+" + _VERBS + r"\b|$)",
                       seg, re.I)
        if ms and ms.group(1).lower() not in ("whatsapp", "telegram", "slack"):
            tr["sender"] = _clean(ms.group(1))
        mw = re.search(r"\b(?:mentioning|containing|that says|with the words?|about)\s+[\"“']?(.+?)[\"”']?$", seg, re.I)
        if mw:
            tr["contains"] = _clean(mw.group(1))
        mq = re.search(r"\b(?:saying|that says)\s+[\"“']?(.+?)[\"”']?$", seg, re.I)
        if mq:
            tr["contains"] = _clean(mq.group(1))
        cut = re.search(r"\b" + _VERBS + r"\b", seg[5:mq.start() if mq else len(seg)], re.I)
        end = nm.start() + (5 + cut.start() if cut else len(seg))
        return tr, (nm.start(), end)
    # time of day ("every weekday at 9", "at 7:30 am every day", "every morning")
    mt = re.search(r"\bat\s+" + _TIME_RE, low)
    md = re.search(r"\b(?:every|each|on)\s+(?:single\s+)?(day|morning|evening|night|afternoon|weekdays?|weekends?|work ?days?|"
                   r"(?:mon|tues|wednes|thurs|fri|satur|sun)days?(?:\s*(?:,|and)\s*(?:mon|tues|wednes|thurs|fri|satur|sun)days?)*)\b|"
                   r"\bdaily\b|\b(?:in the |this |tomorrow )?(morning|evening|night)s?\b", low)
    if mt or (md and re.search(r"\bevery|each|daily|on\b", md.group(0))):
        at = _parse_clock(mt) if mt else None
        word = (md.group(1) or md.group(2) or "") if md else ""
        if not at:
            at = {"morning": "08:00", "afternoon": "13:00", "evening": "18:00", "night": "21:00"}.get(word, "09:00")
        days = _days(md.group(0)) if md else []
        spans = [x.span() for x in (mt, md) if x]
        return {"type": "time", "at": at, "days": days}, (min(s[0] for s in spans), max(s[1] for s in spans))
    return None, (0, 0)




def parse_actions(text: str, trigger_type: str = "") -> list[dict]:
    t = _clean(re.sub(r"^\s*(?:,|then|and then|after that|i want (?:you )?to|i want it to|please|you should|it should|"
                      r"delilah should|have delilah|make delilah|delilah,?)\s+", "", text.strip(), flags=re.I))
    if not t:
        return []
    parts = re.split(rf"\s*(?:,\s*(?:and\s+)?(?:then\s+)?|;\s*|\s+and then\s+|\s+then\s+|\s+after that,?\s+|"
                     rf"\s+and(?:\s+also)?\s+(?={_VERBS}\b))", t, flags=re.I)
    out = []
    for p in parts:
        a = parse_action(p, trigger_type)
        if a:
            out.append(a)
    return out[:8]


def parse_action(p: str, trigger_type: str = "") -> dict | None:
    p = _clean(re.sub(r"^(?:then|and|also|please|you|delilah,?)\s+", "", p.strip(), flags=re.I))
    p = re.sub(r"^(?:i want (?:you )?to|i'd like (?:you )?to|can you|could you|should)\s+", "", p, flags=re.I)
    p = re.sub(rf"^({_BASE_VERBS})(?:es|s)\b", r"\1", p, flags=re.I)
    p = re.sub(r"^(notifie|replie)s\b", lambda m: m.group(1)[:-2] + "y", p, flags=re.I)
    low = p.lower()
    if not p or low in ("nothing", "that's it", "thats it", "done", "no"):
        return None
    m = re.match(r"^wait (?:for )?(\d+|a|one|two|five|ten|thirty)\s*(seconds?|secs?|minutes?|mins?)$", low)
    if m:
        n = _num(m.group(1)) or 1
        return {"type": "wait", "text": str(n * 60 if m.group(2).startswith("m") else n)}
    if re.match(r"^(?:read|say|tell me) (?:it|that|them|the (?:e-?mail|message|notification|title|post))"
                r"(?: (?:out|aloud|out loud|to me))*$|^read (?:it|that) out$|^tell me(?: about it)?$|^let me know$|^read out$", low):
        return {"type": "say", "text": READ_IT.get(trigger_type, "{text}")}
    m = re.match(r"^(?:say|announce|speak|tell me that|tell me [\"“'])\s*(?:that\s+)?[\"“']?(.+?)[\"”']?$", p, re.I)
    if m:
        return {"type": "say", "text": m.group(1)}
    m = re.match(r"^remind me (?:to |that |about )?(.+)$", p, re.I)
    if m:
        return {"type": "say", "text": f"Reminder: {m.group(1)}."}
    m = re.match(r"^(?:notify me|send me a notification|show (?:me )?a (?:desktop )?notification|alert me|pop up|"
                 r"give me a (?:heads.?up|notification)|ping me)(?:\s+(?:that|saying|with|about)\s+(.+))?$", p, re.I)
    if m:
        return {"type": "notify", "text": m.group(1) or READ_IT.get(trigger_type, "{event}")}
    m = re.match(r"^(?:call|ping|hit|trigger|post (?:it |the event )?to) (?:the |a |my )?webhook(?: at)?\s+(https?://\S+)$", p, re.I) \
        or re.match(r"^(?:send|post) (?:it|the event|the details) to (https?://\S+)$", p, re.I)
    if m:
        return {"type": "webhook", "text": m.group(1)}
    m = re.match(r"^(?:run|execute) (?:the |a )?(?:terminal |shell )?command\s+[\"“'`]?(.+?)[\"”'`]?$", p, re.I)
    if m:
        return {"type": "shell", "text": m.group(1)}
    m = re.match(r"^(?:open|launch|start up|bring up|go to)\s+(.+)$", p, re.I)
    if m and not re.search(r"\b(?:timer|alarm|focus|break)\b", low):
        return {"type": "open", "text": re.sub(r"^(?:the|my)\s+", "", m.group(1), flags=re.I)}
    return {"type": "command", "text": p}


def parse_sentence(text: str) -> dict:
    """{trigger, actions, about} from one sentence like 'every weekday at 9 open Slack and read my email'."""
    t = re.sub(r"^\s*(?:hey |ok |okay )?(?:delilah,?\s*)?(?:i want to |i'd like to |can you |please |let's |help me )?"
               r"(?:(?:create|make|build|set ?up|add|start)\s+)?(?:a |an |new |another )*(?:automation|routine|workflow|rule)\s*"
               r"(?:that|which|to|where|for|so that|:)?\s*", "", text, flags=re.I).strip()
    trig, (s, e) = parse_trigger(t)
    if trig:
        back = re.search(r"\b(?:when(?:ever)?|if|once|as soon as)\s+(?:my |the |a |an |new |i |there(?:'s| is) )*$", t[:s], re.I)
        if back:
            s = back.start()
        e2 = re.match(r"\s*(?:arrives?|comes in|lands|gets? (?:added|saved))\b", t[e:], re.I)
        if e2:
            e += e2.end()
    rest = (t[:s] + " , " + t[e:]) if trig else t
    rest = re.sub(r"^\s*,?\s*(?:,|then|and then)?\s*", "", rest).strip(" ,")
    rest = re.sub(r"\s*,\s*,\s*", ", ", rest)
    acts = parse_actions(rest, trig["type"] if trig else "") if rest else []
    return {"trigger": trig, "actions": acts, "about": t.strip()}


# ---------------------------------------------------------------------- describing
def _ampm(hhmm: str) -> str:
    try:
        h, m = map(int, hhmm.split(":"))
    except Exception:
        return hhmm
    from when import clock
    return clock(dt.datetime(2000, 1, 1, h, m), short=True).replace("AM", "am").replace("PM", "pm")


def describe_days(days: list) -> str:
    days = sorted(set(days or []))
    if not days or days == list(range(7)):
        return "every day"
    if days == [0, 1, 2, 3, 4]:
        return "every weekday"
    if days == [5, 6]:
        return "every weekend"
    full = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    return "every " + ", ".join(full[d] for d in days)


def describe_trigger(tr: dict | None) -> str:
    if not tr:
        return "(no trigger yet)"
    k = tr.get("type")
    if k == "time":
        d = f"{describe_days(tr.get('days'))} at {_ampm(tr.get('at', '09:00'))}"
        return d[:1].upper() + d[1:]
    if k == "interval":
        n = int(tr.get("minutes", 60))
        return f"Every {n // 60} hour{'s' if n >= 120 else ''}" if n % 60 == 0 else f"Every {n} minutes"
    if k == "voice":
        return f"When you say “{tr.get('phrase', '')}”"
    if k == "email":
        bits = "When " + (f"an {tr['category']} email" if tr.get("category") in ("urgent", "important")
                          else f"a new {tr['category']} email" if tr.get("category") else "a new email") + " arrives"
        if tr.get("sender"):
            bits += f" from {tr['sender']}"
        if tr.get("contains"):
            bits += f" mentioning “{tr['contains']}”"
        return bits
    if k == "notification":
        s = f"When a {tr['app'].title() if tr.get('app') else 'app'} notification arrives"
        if tr.get("sender"):
            s += f" from {tr['sender']}"
        if tr.get("contains"):
            s += f" mentioning “{tr['contains']}”"
        return s
    if k == "app_open":
        return f"When you open {tr.get('app', 'an app')}"
    if k == "calendar":
        return f"{tr.get('minutes_before', 10)} minutes before each calendar event"
    if k == "battery":
        return f"When battery drops below {tr.get('below', 20)}%"
    if k == "file":
        return f"When a new {tr.get('pattern') or 'file'} lands in {tr.get('folder', '~/Downloads')}"
    if k == "web":
        host = re.sub(r"^https?://(www\.)?", "", tr.get("url", ""))[:40]
        return f"When {host} updates"
    if k == "webhook":
        return "When an outside app calls its webhook"
    if k == "startup":
        return "When you log in (Delilah starts)"
    return k or "?"


def describe_action(a: dict) -> str:
    k, t = a.get("type"), a.get("text", "")
    return {"say": f"say “{t}”", "notify": f"notify “{t}”", "open": f"open {t}", "command": t[:1].lower() + t[1:],
            "webhook": f"call {re.sub(r'^https?://', '', t)[:40]}", "wait": f"wait {t}s",
            "shell": f"run `{t}`"}.get(k, t)


def describe(a: dict) -> str:
    acts = a.get("actions") or []
    s = describe_trigger(a.get("trigger"))
    c = a.get("cond") or {}
    if c.get("start") and c.get("end"):
        s += f" (only {_ampm(c['start'])}–{_ampm(c['end'])})"
    if c.get("days") and (a.get("trigger") or {}).get("type") != "time":
        s += f" ({describe_days(c['days'])})"
    if not acts:
        return s + " → (nothing yet)"
    return s + " → " + ", then ".join(describe_action(x) for x in acts)


def spoken(a: dict) -> str:
    """describe() as a sentence for Delilah to say."""
    acts = a.get("actions") or []
    trig = describe_trigger(a.get("trigger"))
    trig = trig[:1].lower() + trig[1:]
    def say_it(x):
        if x.get("type") in ("say", "notify") and "{" in x.get("text", ""):
            return "read it out to you" if x["type"] == "say" else "send you a notification about it"
        if x.get("type") == "notify":
            return f"send you a notification saying {x.get('text', '').rstrip('.')}"
        return describe_action(x).replace("“", "").replace("”", "").replace("`", "").rstrip(".")
    things = [say_it(x) for x in acts]
    what = (", ".join(things[:-1]) + ", and then " + things[-1]) if len(things) > 1 else (things[0] if things else "nothing")
    return f"{trig[:1].upper() + trig[1:]}, I'll {what}."


def validate(a: dict) -> str:
    tr = a.get("trigger") or {}
    if tr.get("type") not in TRIGGERS:
        return "Pick what should start it."
    if not a.get("actions"):
        return "Add at least one thing to do."
    for x in a["actions"]:
        if x.get("type") not in ACTIONS:
            return f"Unknown action: {x.get('type')}"
        if x["type"] == "command" and _NEVER_SEND.search(x.get("text", "")):
            return ("Automations can't send or post messages for you. I can draft or remind you instead, "
                    "and you press Send.")
    if tr["type"] == "voice" and not tr.get("phrase"):
        return "Which phrase should start it?"
    if tr["type"] == "web" and not tr.get("url"):
        return "Which website or feed should I watch?"
    if tr["type"] == "app_open" and not tr.get("app"):
        return "Which app?"
    return ""


def fill(template: str, ev: dict) -> str:
    """'{from}: {subject}' with the event's values; unknown names become ''."""
    def rep(m):
        v = ev.get(m.group(1))
        return "" if v is None else str(v)
    out = re.sub(r"\{(\w+)\}", rep, template or "")
    return " ".join(out.split()).replace(" .", ".").strip(" :.,") + ("" if out.strip().endswith(("…", "?", "!")) else "")


# ---------------------------------------------------------------------- engine
class Engine:
    """Watches the triggers in use and runs actions. Call fire(kind, data) for pushed events."""

    def __init__(self, run_command, say, notify, open_target=None, on_run=None):
        self.run_command = run_command        # run_command(text): as if you said it
        self.say = say                        # say(text)
        self.notify = notify                  # notify(title, body)
        self.open_target = open_target or (lambda t: run_command(f"open {t}"))
        self.on_run = on_run or (lambda a, ok, detail: None)
        self._autos: list[dict] = []
        self._ver = None
        self._stop = threading.Event()
        self._fired: dict = {}                # per automation: last time-key / edge state
        self._last_app = ""
        self._last_check: dict = {}
        self._issued: dict = {}               # command text -> time (so voice triggers don't loop)
        self._server = None

    # --- lifecycle
    def start(self):
        _ensure()
        threading.Thread(target=self._loop, daemon=True, name="automations").start()
        threading.Thread(target=self._serve, daemon=True, name="automations-hook").start()

    def stop(self):
        self._stop.set()
        if self._server:
            self._server.shutdown()

    def _reload(self, force=False):
        v = _version()
        if force or v != self._ver:
            self._ver = v
            self._autos = [a for a in all_automations() if a["enabled"]]

    def _of(self, kind: str) -> list[dict]:
        return [a for a in self._autos if a["trigger"].get("type") == kind]

    # --- running
    def _allowed(self, a: dict) -> bool:
        c = a.get("cond") or {}
        now = dt.datetime.now()
        if c.get("days") and now.weekday() not in c["days"]:
            return False
        if c.get("start") and c.get("end"):
            cur = now.strftime("%H:%M")
            s, e = c["start"], c["end"]
            if not ((s <= cur <= e) if s <= e else (cur >= s or cur <= e)):
                return False
        return True

    def run(self, a: dict, ev: dict | None = None, manual: bool = False):
        ev = dict(ev or {})
        now = dt.datetime.now()
        ev.setdefault("time", __import__("when").clock(now))
        ev.setdefault("date", f"{now:%A} {now.day} {now:%B}")
        ev.setdefault("name", a["name"])
        ev.setdefault("event", ev.get("text") or ev.get("title") or a["name"])
        last = self._fired.get(("cool", a["id"]), 0)
        if not manual and time.time() - last < 20:
            return
        self._fired[("cool", a["id"])] = time.time()
        threading.Thread(target=self._run_actions, args=(a, ev), daemon=True).start()

    def _run_actions(self, a: dict, ev: dict):
        ok, notes = True, []
        for x in a["actions"]:
            k, txt = x.get("type"), fill(x.get("text", ""), ev)
            try:
                if k == "say":
                    self.say(txt or a["name"])
                elif k == "notify":
                    self.notify(a["name"], txt or a["name"])
                elif k == "open":
                    if re.match(r"^(https?://|www\.)", txt) or txt.startswith(("/", "~")):
                        import subprocess
                        url = txt if not txt.startswith("www.") else "https://" + txt
                        subprocess.Popen(["xdg-open", os.path.expanduser(url)], start_new_session=True,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    else:
                        self.open_target(txt)
                elif k == "command":
                    if _NEVER_SEND.search(txt):
                        raise RuntimeError("automations can't send or post messages")
                    self._issued[txt.lower()] = time.time()
                    self.run_command(txt)
                elif k == "wait":
                    self._stop.wait(min(600, float(txt or 0)))
                elif k == "webhook":
                    import urllib.request
                    body = json.dumps({"automation": a["name"], "event": ev}, default=str).encode()
                    req = urllib.request.Request(txt, data=body, headers={"Content-Type": "application/json",
                                                                          "User-Agent": "Delilah-Automations"})
                    urllib.request.urlopen(req, timeout=10).read(200)
                elif k == "shell":
                    import subprocess
                    r = subprocess.run(["bash", "-lc", txt], capture_output=True, text=True, timeout=120)
                    if r.returncode:
                        raise RuntimeError((r.stderr or r.stdout).strip()[:150] or f"exit {r.returncode}")
                notes.append(f"✓ {describe_action(x)}")
            except Exception as e:
                ok = False
                notes.append(f"✕ {describe_action(x)}: {e}")
        detail = " · ".join(notes)
        evs = ev.get("event") or ""
        _ensure()
        with _lock, store.db() as con:
            con.execute("UPDATE automations SET last_run=?, runs=runs+1, last_result=? WHERE id=?",
                        (time.time(), ("ok" if ok else "error: ") + ("" if ok else detail[:200]), a["id"]))
            con.execute("INSERT INTO automation_runs(auto_id, name, ts, event, ok, detail) VALUES(?,?,?,?,?,?)",
                        (a["id"], a["name"], time.time(), str(evs)[:200], int(ok), detail[:500]))
            con.execute("DELETE FROM automation_runs WHERE id < (SELECT max(id) - 300 FROM automation_runs)")
        print(f"[automation] {a['name']}: {detail}", flush=True)
        self.on_run(a, ok, detail)

    # --- pushed events
    def fire(self, kind: str, data: dict):
        """email / notification / voice events from the rest of Delilah."""
        try:
            self._reload()
        except Exception:
            return []
        hits = []
        for a in self._of(kind):
            if self._matches(a["trigger"], data) and self._allowed(a):
                hits.append(a)
                self.run(a, data)
        return hits

    def match_voice(self, text: str) -> dict | None:
        low = " ".join(re.sub(r"[^\w\s']", " ", text.lower()).split())
        if time.time() - self._issued.get(low, 0) < 10:
            return None                                   # a command an automation just issued
        try:
            self._reload()
        except Exception:
            return None
        for a in self._of("voice"):
            ph = " ".join(re.sub(r"[^\w\s']", " ", a["trigger"].get("phrase", "").lower()).split())
            if ph and (low == ph or low.strip(" .!") == ph or (len(ph) > 8 and ph in low and len(low) < len(ph) + 12)):
                return a
        return None

    @staticmethod
    def _matches(tr: dict, d: dict) -> bool:
        def has(field, *keys):
            want = (tr.get(field) or "").lower().strip()
            return not want or any(want in str(d.get(k) or "").lower() for k in keys)
        k = tr.get("type")
        if k == "email":
            if tr.get("category") and d.get("category") != tr["category"]:
                return False
            return has("sender", "from", "from_addr") and has("contains", "subject", "text")
        if k == "notification":
            return has("app", "app") and has("sender", "sender") and has("contains", "text", "sender")
        return True

    # --- polled triggers
    def _due(self, key: str, every: float) -> bool:
        now = time.time()
        if now - self._last_check.get(key, 0) >= every:
            self._last_check[key] = now
            return True
        return False

    def _loop(self):
        started = time.time()
        startup_done = False
        while not self._stop.wait(2.0):
            try:
                self._reload()
                if not self._autos:
                    continue
                if not startup_done and time.time() - started > 15:
                    startup_done = True
                    for a in self._of("startup"):
                        if self._allowed(a):
                            self.run(a, {"text": "Delilah started"})
                if self._due("time", 10):
                    self._check_time()
                if self._due("interval", 15):
                    self._check_interval()
                if self._of("app_open") and self._due("app", 3):
                    self._check_app()
                if self._of("calendar") and self._due("calendar", 30):
                    self._check_calendar()
                if self._of("battery") and self._due("battery", 60):
                    self._check_battery()
                if self._of("file") and self._due("file", 8):
                    self._check_files()
                if self._of("web") and self._due("web", 60):
                    self._check_web()
            except Exception as e:
                print(f"[automation] loop: {e}", flush=True)

    def _check_time(self):
        now = dt.datetime.now()
        hm = now.strftime("%H:%M")
        for a in self._of("time"):
            tr = a["trigger"]
            if tr.get("at") != hm or (tr.get("days") and now.weekday() not in tr["days"]):
                continue
            key = (a["id"], now.strftime("%Y-%m-%d %H:%M"))
            if self._fired.get(("time", a["id"])) != key and self._allowed(a):
                self._fired[("time", a["id"])] = key
                self.run(a, {"text": f"It's {__import__('when').clock(now)}"})

    def _check_interval(self):
        for a in self._of("interval"):
            mins = max(1, int(a["trigger"].get("minutes", 60)))
            base = max(a.get("last_run") or 0, self._fired.get(("int", a["id"]), 0))
            if not base:
                self._fired[("int", a["id"])] = time.time()     # first run one interval after start
                continue
            if time.time() - base >= mins * 60 and self._allowed(a):
                self._fired[("int", a["id"])] = time.time()
                self.run(a, {"text": f"Every {mins} minutes"})

    def _check_app(self):
        import context
        w = context.focused_window() or {}
        name = f"{w.get('app', '')} {w.get('title', '')}".lower()
        cur = (w.get("app") or "").lower()
        if cur == self._last_app:
            return
        self._last_app = cur
        for a in self._of("app_open"):
            want = a["trigger"].get("app", "").lower()
            if want and want in name and self._allowed(a):
                self.run(a, {"app": w.get("app", ""), "title": w.get("title", ""), "text": w.get("title", "")})

    def _check_calendar(self):
        import gcal
        now = time.time()
        autos = self._of("calendar")
        horizon = max(int(a["trigger"].get("minutes_before", 10)) for a in autos) + 2
        evs = [e for e in gcal.list_events(now, now + horizon * 60) if not e.get("all_day")]
        for a in autos:
            mb = int(a["trigger"].get("minutes_before", 10))
            want = (a["trigger"].get("contains") or "").lower()
            for e in evs:
                left = (e["start"] - now) / 60.0
                key = ("cal", a["id"], e.get("uid"), int(e["start"]))
                if mb - 1.0 < left <= mb + 0.5 and key not in self._fired and (not want or want in e["title"].lower()):
                    self._fired[key] = 1
                    if self._allowed(a):
                        self.run(a, {"title": e["title"], "text": e["title"], "minutes": mb,
                                     "location": e.get("location", "")})

    def _check_battery(self):
        import context
        b = context.battery()
        if not b:
            return
        pct, disch = b.get("percent", 100), b.get("status") == "discharging"
        for a in self._of("battery"):
            below = int(a["trigger"].get("below", 20))
            low = disch and pct < below
            was = self._fired.get(("bat", a["id"]), False)
            self._fired[("bat", a["id"])] = low
            if low and not was and self._allowed(a):
                self.run(a, {"percent": pct, "text": f"Battery at {pct}%"})

    def _check_files(self):
        for a in self._of("file"):
            folder = Path(os.path.expanduser(a["trigger"].get("folder") or "~/Downloads"))
            pat = a["trigger"].get("pattern") or "*"
            try:
                names = {p.name for p in folder.iterdir() if not p.name.startswith(".")
                         and not p.name.endswith((".part", ".crdownload", ".tmp"))}
            except Exception:
                continue
            key = ("files", a["id"], str(folder))
            seen = self._fired.get(key)
            self._fired[key] = names
            if seen is None:
                continue
            for n in sorted(names - seen):
                if fnmatch.fnmatch(n.lower(), pat.lower()) and self._allowed(a):
                    self.run(a, {"file": n, "folder": folder.name, "path": str(folder / n), "text": n}, manual=True)

    def _check_web(self):
        for a in self._of("web"):
            every = max(5, int(a["trigger"].get("every_min", 15))) * 60
            if not self._due(f"web{a['id']}", every):
                continue
            threading.Thread(target=self._poll_web, args=(a,), daemon=True).start()

    def _poll_web(self, a: dict):
        import html as _html
        import urllib.request
        url = a["trigger"].get("url", "")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Delilah automations)"})
            raw = urllib.request.urlopen(req, timeout=12).read(800_000).decode("utf-8", "replace")
        except Exception as e:
            print(f"[automation] {a['name']}: couldn't fetch {url}: {e}", flush=True)
            return
        items = re.findall(r"(?is)<(?:item|entry)\b.*?</(?:item|entry)>", raw)
        if items:
            first = items[0]
            tm = re.search(r"(?is)<title[^>]*>(.*?)</title>", first)
            lm = re.search(r"(?is)<link[^>]*?(?:href=\"([^\"]+)\"[^>]*/?>|>(.*?)</link>)", first)
            title = _html.unescape(re.sub(r"<!\[CDATA\[|\]\]>|<[^>]+>", "", tm.group(1) if tm else "")).strip()
            link = (lm.group(1) or lm.group(2) or "").strip() if lm else url
            sig = hashlib.sha1((title + link).encode()).hexdigest()
            ev = {"title": title or "New post", "url": link, "text": title}
        else:
            body = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
            body = " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", body)).split())
            sig = hashlib.sha1(body.encode()).hexdigest()
            ev = {"title": re.sub(r"^https?://(www\.)?", "", url)[:40], "url": url, "text": "the page changed"}
        prev = (a.get("state") or {}).get("sig")
        with _lock, store.db() as con:
            con.execute("UPDATE automations SET state=? WHERE id=?", (json.dumps({"sig": sig}), a["id"]))
        a["state"] = {"sig": sig}
        if prev and prev != sig and self._allowed(a):
            self.run(a, ev)

    # --- webhooks: http://127.0.0.1:PORT/hook/<token>
    def _serve(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        eng = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _handle(self):
                m = re.match(r"^/hook/([0-9a-f]{16})/?(?:\?(.*))?$", self.path)
                if not m:
                    self.send_response(404)
                    self.end_headers()
                    return
                eng._reload()
                a = next((x for x in eng._of("webhook") if x.get("token") == m.group(1)), None)
                if a is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                n = min(int(self.headers.get("Content-Length") or 0), 100_000)
                raw = self.rfile.read(n).decode("utf-8", "replace") if n else ""
                ev = {"text": raw[:2000]}
                try:
                    j = json.loads(raw) if raw else {}
                    if isinstance(j, dict):
                        ev.update({k: v for k, v in j.items() if isinstance(v, (str, int, float))})
                        ev["text"] = str(j.get("text") or j.get("message") or j.get("title") or raw)[:2000]
                except Exception:
                    pass
                if m.group(2):
                    from urllib.parse import parse_qsl
                    ev.update(dict(parse_qsl(m.group(2))))
                    ev["text"] = ev.get("text") or ev.get("message", "")
                ev["payload"] = raw[:2000]
                if eng._allowed(a):
                    eng.run(a, ev, manual=True)
                body = json.dumps({"ok": True, "automation": a["name"]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = _handle

        try:
            self._server = ThreadingHTTPServer(("127.0.0.1", PORT), H)
            self._server.serve_forever()
        except Exception as e:
            print(f"[automation] webhook listener off: {e}", flush=True)
