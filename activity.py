"""What you actually spent your computer time on.

The work tracker sees the focused app and window title every 15 s. This module turns that into
an *activity* ("Coding", "Watching", "Research & learning", ...) using context:

  * the window title, before it's shortened (browsers put the site in it: "... - YouTube - Brave")
  * what's playing (a video playing in the window you're looking at = watching, even with no typing)
  * whether a meeting is being recorded
  * file types open in an editor (.md is writing, .png is design)

Titles the rules can't place are named later by the local model in small batches, and anything
you re-label in the Hub is remembered (per window, or for a whole app)."""
import re
import sqlite3
import threading
import time

import config

# name -> (colour, icon, group)   group: productive | neutral | leisure
ACTIVITIES = {
    "Coding":              ("#6366f1", "code",     "productive"),
    "Design & creative":   ("#ec4899", "image",    "productive"),
    "Writing & docs":      ("#8b5cf6", "note",     "productive"),
    "Research & learning": ("#0ea5e9", "search",   "productive"),
    "Meetings":            ("#14b8a6", "meeting",  "productive"),
    "Communication":       ("#22c55e", "chat",     "neutral"),
    "Money & shopping":    ("#eab308", "wallet",   "neutral"),
    "News & reading":      ("#64748b", "news",     "neutral"),
    "Delilah":             ("#a78bfa", "spark",    "neutral"),
    "System & files":      ("#94a3b8", "folder",   "neutral"),
    "Watching":            ("#ef4444", "play",     "leisure"),
    "Music":               ("#f97316", "music",    "leisure"),
    "Social media":        ("#f43f5e", "people",   "leisure"),
    "Gaming":              ("#d946ef", "game",     "leisure"),
    "Other":               ("#9ca3af", "overview", "neutral"),
}
GROUPS = {"productive": ("Productive", "#22c55e"), "neutral": ("In between", "#94a3b8"),
          "leisure": ("Leisure", "#ef4444")}

_BROWSERS = ("brave", "chrome", "chromium", "firefox", "zen", "edge", "opera", "vivaldi", "epiphany", "web")
_IDES = ("antigravity", "code", "cursor", "zed", "pycharm", "intellij", "sublime", "vim", "gedit", "kate",
         "terminal", "konsole", "kitty", "alacritty", "wezterm", "tilix", "ptyxis", "builder")

# (activity, regex on "app | title" lowercased). First match wins, so order matters.
_RULES = [
    ("Meetings", r"\bgoogle meet\b|meet\.google|^meet\b|\| meet\b|\bmeet - |\bzoom (?:meeting|workplace)\b|"
                 r"\bmicrosoft teams\b|\bhuddle\b|\bwebex\b|\bjitsi\b"),
    ("Watching", r"youtube(?! studio| music)|netflix|prime video|disney\+|\bhulu\b|twitch|showmax|crunchyroll|"
                 r"\bvlc\b|\bmpv\b|celluloid|\btotem\b|\bvideos\b \|| ep(?:isode)? ?\d+\b|\bs\d{1,2} ?e\d{1,2}\b|"
                 r"\bseason \d|full movie|\btrailer\b|\bnollywood\b|\bdocumentary\b|\banime\b"),
    ("Music", r"spotify|youtube music|apple music|soundcloud|audiomack|boomplay|rhythmbox|deezer|tidal\b"),
    ("Social media", r"instagram|tiktok|twitter|\bon x\b|/ x\b|\bx\.com|facebook|reddit|linkedin|threads|"
                     r"snapchat|tumblr|\bquora\b"),
    ("Communication", r"whatsapp|telegram|slack|discord|signal|messenger|\bgmail\b|\binbox\b|outlook|"
                      r"thunderbird|evolution|\bmail\b|geary"),
    ("Money & shopping", r"jumia|konga|amazon|aliexpress|temu|\bebay\b|paystack|flutterwave|\bopay\b|\bkuda\b|"
                         r"moniepoint|palmpay|\bbank\b|checkout|\bcart\b|\bplans\b|billing|subscription|"
                         r"invoice|grey\.co|raenest|binance|crypto|google one|google account|family on google"),
    ("Design & creative", r"figma|canva|photoshop|illustrator|\bgimp\b|inkscape|krita|blender|pinterest|dribbble|"
                          r"behance|google flow|\bflow\b|googleflow|midjourney|\bideogram\b|leonardo|\beog\b|"
                          r"image viewer|\bloupe\b|kdenlive|davinci|capcut|\bshotcut\b|"
                          r"\.(?:png|jpe?g|svg|psd|webp|gif|xcf|kra)\b"),
    ("Writing & docs", r"google docs|docs\.google|google sheets|google slides|libreoffice|\bwriter\b|"
                       r"\bword\b|notion|obsidian|\bpdf\b|ilovepdf|document viewer|evince|papers\b|"
                       r"open book or document"),
    ("Coding", r"localhost|127\.0\.0\.1|github|gitlab|huggingface|hugging face|stack ?overflow|stackexchange|vercel|netlify|"
               r"supabase|firebase console|cloud console|pypi|npmjs|codepen|replit"),
    ("Research & learning", r"google search|^\w[\w ]* \| google$|\| google$|chatgpt|\bclaude\b|gemini|perplexity|"
                            r"copilot|wikipedia|coursera|udemy|khan academy|\bmedium\b|stack ?overflow|"
                            r"\bdocs?\b|documentation|tutorial|\bhow to\b|\bwhat is\b|"
                            r"\bwhy\b|\bvs\b|\bguide\b|\bmdn\b|w3schools|geeksforgeeks|\bapi\b"),
    ("News & reading", r"\bnews\b|bbc|cnn|al jazeera|punch|vanguard|premium times|guardian|techcrunch|the verge|"
                       r"techcabal|nairametrics|hacker news|substack|\bblog\b"),
    ("Delilah", r"delilah"),
    ("System & files", r"^files\b|nautilus|settings|\bsoftware\b|update manager|system ?monitor|baobab|"
                       r"extension|xdg desktop portal|localsend|disk usage|gnome|control center|"
                       r"recents and sharing|^python3? \|$"),
    ("Gaming", r"steam|lutris|heroic|\bgame\b|minecraft|roblox|chess\.com|lichess"),
]
_RULES = [(a, re.compile(rx)) for a, rx in _RULES]

_EXT_ACT = [("Writing & docs", re.compile(r"\.(?:md|txt|docx?|rst|tex)\b")),
            ("Design & creative", re.compile(r"\.(?:png|jpe?g|svg|psd|webp|gif)\b"))]


def info(activity: str) -> tuple[str, str, str]:
    return ACTIVITIES.get(activity, ACTIVITIES["Other"])


def group(activity: str) -> str:
    return info(activity)[2]


def is_browser(app: str) -> bool:
    a = (app or "").lower()
    return any(b in a for b in _BROWSERS) or a.endswith(" default")      # installed web apps too


def is_editor(app: str) -> bool:
    a = (app or "").lower()
    return any(b in a for b in _IDES) and not is_browser(a)


_LEARN = re.compile(r"tutorial|how to|\bcourse\b|lecture|explained|crash course|walkthrough|\blearn|"
                    r"\bbuild (?:a|an|your)\b|\bdemo\b|\bguide\b|\bin \d+ minutes\b|beginner|masterclass|"
                    r"automation|\bpython\b|javascript|\breact\b|\bai agent|\bllm\b|\bcoding\b|programming|interview")
_SITES = [
    ("Meetings", r"^meet\.google|zoom\.us|teams\.microsoft|teams\.live"),
    ("Communication", r"^mail\.google|outlook\.|web\.whatsapp|web\.telegram|slack\.com|discord\.com|"
                      r"calendar\.google"),
    ("Writing & docs", r"^docs\.google|^drive\.google|^keep\.google|notion\.so|ilovepdf|overleaf"),
    ("Design & creative", r"^labs\.google|figma\.com|canva\.com|pinterest\.|dribbble|behance|midjourney|"
                          r"studio\.youtube|ideogram|krea\.ai|leonardo\.ai|freepik"),
    ("Research & learning", r"^gemini\.google|chatgpt\.com|chat\.openai|claude\.ai|perplexity|"
                            r"wikipedia\.org|coursera|udemy|khanacademy|medium\.com"),
]
_SITES = [(a, re.compile(rx)) for a, rx in _SITES]


def site_classify(url: str, title: str) -> str | None:
    """From the page's address (browser history) — the reliable way to tell YouTube from Google."""
    try:
        import browser_history
        from urllib.parse import parse_qs, urlparse
        if "google." in url and "/url?" in url:                  # a Google redirect: use where it went
            url = (parse_qs(urlparse(url).query).get("q") or [url])[0]
        host = (urlparse(url).hostname or "").removeprefix("www.").removeprefix("m.")
        desc = browser_history.describe(url)
    except Exception:
        return None
    t = (title or "").lower()
    if host.endswith("youtube.com") or host == "youtu.be":
        if host.startswith("studio."):
            return "Design & creative"
        if host.startswith("music."):
            return "Music"
        return "Research & learning" if _LEARN.search(t) else "Watching"
    for act, rx in _SITES:
        if rx.search(host):
            return act
    if desc.endswith(" search"):
        return "Research & learning"
    if host in ("localhost", "127.0.0.1", "0.0.0.0") or host.endswith(".local"):
        return "Coding"
    for act, rx in _RULES:
        if rx.search(f"{host} | {t}"):
            return act
    return None


def rule_classify(app: str, title: str) -> str | None:
    """Best guess from the app and the raw window title, or None if it's anyone's guess."""
    a, t = (app or "").lower(), (title or "").lower()
    if not a and not t:
        return None
    if is_browser(a) and t:
        try:
            import browser_history
            url = browser_history.lookup(title)
        except Exception:
            url = None
        if url:
            act = site_classify(url, title)
            if act:
                return act
    if is_editor(a):
        if "delilah" in a:
            return "Delilah"
        for act, rx in _EXT_ACT:                  # a markdown file or an image open in the editor
            if rx.search(t):
                return act
        return "Coding"
    if a.startswith("delilah") or (a.startswith("python") and "delilah" in t):
        return "Delilah"
    hay = f"{a} | {t}"
    for act, rx in _RULES:
        if rx.search(hay):
            return act
    if a in ("python", "python3") and not t:
        return "System & files"
    return None


def _media_matches(media: dict | None, title: str) -> bool:
    if not media or not title:
        return False
    mt = re.sub(r"\W+", " ", (media.get("title") or "").lower()).strip()
    wt = re.sub(r"\W+", " ", title.lower()).strip()
    return bool(mt) and len(mt) >= 6 and (mt[:28] in wt or wt[:28] in mt)


def classify_sample(app: str, title: str, media: dict | None = None, idle_s: float = 0.0,
                    meeting: bool = False) -> str | None:
    """Activity for one 15 s sample, using what's playing and whether you're at the keyboard."""
    if meeting:
        return "Meetings"
    playing = bool(media and media.get("status") == "Playing")
    if playing and media.get("kind") == "video" and (_media_matches(media, title) or idle_s >= 90):
        return "Watching"
    return rule_classify(app, title)


# ---------------------------------------------------------------- remembered labels
_lock = threading.Lock()


def _db():
    import store
    con = sqlite3.connect(str(store.DB_PATH), timeout=5.0)
    con.row_factory = sqlite3.Row
    return con


def ensure_schema():
    with _db() as con:
        # the work log too, so a brand-new install can show its (empty) pages before the tracker first runs
        con.execute("""CREATE TABLE IF NOT EXISTS work_log (
            day TEXT NOT NULL, app TEXT NOT NULL, label TEXT NOT NULL, seconds REAL NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL, PRIMARY KEY (day, app, label))""")
        con.execute("""CREATE TABLE IF NOT EXISTS work_labels (
            label TEXT PRIMARY KEY, app TEXT, activity TEXT NOT NULL, source TEXT NOT NULL, ts REAL)""")
        con.execute("""CREATE TABLE IF NOT EXISTS work_app_rules (
            app TEXT PRIMARY KEY, activity TEXT NOT NULL, ts REAL)""")
        con.execute("""CREATE TABLE IF NOT EXISTS work_pending (
            label TEXT PRIMARY KEY, app TEXT, title TEXT, ts REAL, tries INTEGER DEFAULT 0)""")
        con.execute("""CREATE TABLE IF NOT EXISTS work_hourly (
            day TEXT NOT NULL, hour INTEGER NOT NULL, label TEXT NOT NULL, app TEXT,
            activity TEXT NOT NULL, seconds REAL NOT NULL DEFAULT 0,
            PRIMARY KEY (day, hour, label))""")
        cols = {r[1] for r in con.execute("PRAGMA table_info(work_log)")}
        if cols and "activity" not in cols:
            con.execute("ALTER TABLE work_log ADD COLUMN activity TEXT")


def resolve(app: str, label: str, title: str, media=None, idle_s=0.0, meeting=False) -> tuple[str, bool]:
    """(activity, needs_model). Your own choices win, then context, then remembered guesses."""
    with _db() as con:
        u = con.execute("SELECT activity, source FROM work_labels WHERE label=?", (label,)).fetchone()
        if u and u["source"] == "user":
            return u["activity"], False
        ar = con.execute("SELECT activity FROM work_app_rules WHERE app=?", (app,)).fetchone()
    live = classify_sample(app, title, media, idle_s, meeting)
    if live:
        return live, False
    if ar:
        return ar["activity"], False
    if u:
        return u["activity"], False
    return "Other", True


def queue_for_model(label: str, app: str, title: str):
    with _db() as con:
        con.execute("INSERT OR IGNORE INTO work_pending (label, app, title, ts) VALUES (?,?,?,?)",
                    (label, app, title, time.time()))


def set_label(label: str, activity: str, app: str = "", whole_app: bool = False):
    """You re-labelled something: remember it, and fix the history to match."""
    if activity not in ACTIVITIES:
        return
    now = time.time()
    with _db() as con:
        if whole_app and app:
            con.execute("INSERT INTO work_app_rules (app, activity, ts) VALUES (?,?,?) "
                        "ON CONFLICT(app) DO UPDATE SET activity=excluded.activity, ts=excluded.ts",
                        (app, activity, now))
            con.execute("UPDATE work_log SET activity=? WHERE app=? AND label NOT IN "
                        "(SELECT label FROM work_labels WHERE source='user')", (activity, app))
            con.execute("UPDATE work_hourly SET activity=? WHERE app=? AND label NOT IN "
                        "(SELECT label FROM work_labels WHERE source='user')", (activity, app))
        con.execute("INSERT INTO work_labels (label, app, activity, source, ts) VALUES (?,?,?,?,?) "
                    "ON CONFLICT(label) DO UPDATE SET activity=excluded.activity, source='user', ts=excluded.ts",
                    (label, app, activity, "user", now))
        con.execute("UPDATE work_log SET activity=? WHERE label=?", (activity, label))
        con.execute("UPDATE work_hourly SET activity=? WHERE label=?", (activity, label))
        con.execute("DELETE FROM work_pending WHERE label=?", (label,))


def backfill():
    """Older rows from before activities existed: label them with the rules, queue the rest."""
    with _db() as con:
        rows = con.execute("SELECT DISTINCT app, label FROM work_log WHERE activity IS NULL").fetchall()
    for r in rows:
        app, label = r["app"], r["label"]
        title = label[len(app) + 2:] if label.startswith(app + ": ") else label
        act, need = resolve(app, label, title)
        with _db() as con:
            con.execute("UPDATE work_log SET activity=? WHERE app=? AND label=? AND activity IS NULL",
                        (act, app, label))
        if need:
            queue_for_model(label, app, title)
        else:
            with _db() as con:
                con.execute("DELETE FROM work_pending WHERE label=?", (label,))


# ---------------------------------------------------------------- local model, in small batches
_HINTS = ("Coding = programming, terminals, code editors, AI coding agents. "
          "Research & learning = web searches, questions, tutorials, AI chat, reading docs. "
          "Watching = videos, movies, shows, episodes, vlogs, reality TV, YouTube-style titles. "
          "Design & creative = images, art, illustration, video/AI image tools. "
          "Writing & docs = documents, notes, PDFs. Social media = feeds and posts. "
          "Communication = chats and email. Money & shopping = banks, payments, stores.")


_EXAMPLES = [("[Brave Browser] Avengers Endgame full movie HD", "Watching"),
             ("[Brave Browser] cheap flights to lagos", "Research & learning"),
             ("[Brave Browser] Pull request #12 · acme/api", "Coding"),
             ("[Brave Browser] Sign in", "Other"),
             ("[Brave Browser] Untitled design - Logo", "Design & creative")]
_grammar = None


def _ask_model(brain, app: str, title: str) -> str | None:
    """One window -> one category; the answer is forced to be a category name."""
    global _grammar
    if _grammar is None:
        from llama_cpp import LlamaGrammar
        _grammar = LlamaGrammar.from_string("root ::= " + " | ".join(f'"{n}"' for n in ACTIVITIES), verbose=False)
    msgs = [{"role": "system", "content": "Classify what the person was doing in this computer window. "
             "Categories: " + ", ".join(ACTIVITIES) + ". " + _HINTS + " If unsure, answer Other."}]
    for q, ans in _EXAMPLES:
        msgs += [{"role": "user", "content": q}, {"role": "assistant", "content": ans}]
    msgs.append({"role": "user", "content": f"[{app}] {title}"[:160]})
    with brain._acquire_lock(None, timeout=2):         # one at a time, so you're never kept waiting
        brain._ensure(silent=True)
        out = brain.llm.create_chat_completion(messages=msgs, temperature=0.0, max_tokens=8, grammar=_grammar)
        brain.last_used = time.time()
    ans = (out["choices"][0]["message"]["content"] or "").strip()
    return ans if ans in ACTIVITIES else None


def model_batch(brain, limit: int = 8) -> int:
    """Name up to `limit` unknown windows with the local model. Returns how many were named."""
    if brain is None:
        return 0
    with _db() as con:
        rows = con.execute("SELECT label, app, title FROM work_pending WHERE tries < 3 "
                           "ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
    named = 0
    for r in rows:
        try:
            act = _ask_model(brain, r["app"], r["title"] or r["label"])
        except Exception as e:
            print(f"[activity] model: {e}", flush=True)
            break
        with _db() as con:
            if not act:
                con.execute("UPDATE work_pending SET tries=tries+1 WHERE label=?", (r["label"],))
                continue
            con.execute("INSERT INTO work_labels (label, app, activity, source, ts) VALUES (?,?,?,?,?) "
                        "ON CONFLICT(label) DO UPDATE SET activity=excluded.activity, ts=excluded.ts "
                        "WHERE work_labels.source != 'user'", (r["label"], r["app"], act, "model", time.time()))
            con.execute("UPDATE work_log SET activity=? WHERE label=? AND (activity IS NULL OR activity='Other')",
                        (act, r["label"]))
            con.execute("UPDATE work_hourly SET activity=? WHERE label=? AND activity='Other'", (act, r["label"]))
            con.execute("DELETE FROM work_pending WHERE label=?", (r["label"],))
        named += 1
    return named


# ---------------------------------------------------------------- reading it back
def breakdown(day_from: str, day_to: str | None = None) -> list[tuple[str, float]]:
    """[(activity, seconds)] largest first, for one day or a range (inclusive)."""
    day_to = day_to or day_from
    with _db() as con:
        rows = con.execute("SELECT COALESCE(activity,'Other') a, SUM(seconds) s FROM work_log "
                           "WHERE day BETWEEN ? AND ? GROUP BY a ORDER BY s DESC", (day_from, day_to)).fetchall()
    return [(r["a"], float(r["s"])) for r in rows if r["s"]]


def groups(rows: list[tuple[str, float]]) -> dict[str, float]:
    out = {g: 0.0 for g in GROUPS}
    for a, s in rows:
        out[group(a)] += s
    return out


def hourly(day: str) -> dict[int, list[tuple[str, float]]]:
    with _db() as con:
        rows = con.execute("SELECT hour, activity, SUM(seconds) s FROM work_hourly WHERE day=? "
                           "GROUP BY hour, activity", (day,)).fetchall()
    out: dict[int, list[tuple[str, float]]] = {}
    for r in rows:
        out.setdefault(int(r["hour"]), []).append((r["activity"], float(r["s"])))
    for h in out:
        out[h].sort(key=lambda x: -x[1])
    return out


def top_items(day_from: str, activity: str, day_to: str | None = None, limit: int = 3) -> list[tuple[str, float]]:
    day_to = day_to or day_from
    with _db() as con:
        rows = con.execute("SELECT label, SUM(seconds) s FROM work_log WHERE day BETWEEN ? AND ? "
                           "AND COALESCE(activity,'Other')=? GROUP BY label ORDER BY s DESC LIMIT ?",
                           (day_from, day_to, activity, limit)).fetchall()
    return [(r["label"], float(r["s"])) for r in rows]


def match_activity(text: str) -> str | None:
    """'watching' / 'youtube' / 'coding' / 'social media' -> an activity name."""
    t = (text or "").lower()
    words = {
        "Watching": r"watch|video|movie|film|show|series|youtube|netflix|tv",
        "Coding": r"cod(?:e|ing)|program|develop|terminal|ide\b",
        "Research & learning": r"research|search|googl|learn|stud|read(?:ing)? docs|chatgpt|ai chat",
        "Social media": r"social|instagram|tiktok|twitter|facebook|reddit|linkedin",
        "Communication": r"chat|whatsapp|messag|email|mail|telegram|slack",
        "Design & creative": r"design|creative|art|draw|image|figma|canva|flow",
        "Writing & docs": r"writ|doc|notes?\b|pdf",
        "Meetings": r"meeting|call",
        "Music": r"music|spotify|song",
        "Money & shopping": r"shop|bank|money|pay",
        "News & reading": r"news|blog|article",
        "Gaming": r"gam(?:e|ing)",
        "Delilah": r"delilah|hub",
        "System & files": r"file|setting|system",
    }
    for act, rx in words.items():
        if re.search(rx, t):
            return act
    return None


def pretty_app(app: str) -> str:
    """'Brave Ajinkohnf… Default' / 'Com__App Default' / 'Webapp Googleflow3183' -> something readable."""
    a = (app or "").strip()
    m = re.match(r"^webapp\s+([a-z]+?)\d*$", a, re.I)
    if m:
        return m.group(1).title()
    if a.endswith(" Default"):
        core = a[:-8]
        core = core.split("__", 1)[1] if "__" in core else core
        core = core.replace("_", " ").strip()
        core = re.sub(r"^(?:Fx )?Tools ", "", core)
        if not core or core.lower() in ("app",) or re.search(r"[a-z]{20,}|\d{6,}", core, re.I):
            return "Web app"
        return ("Google " + core) if a.lower().startswith("google__") else core
    return a


def days_for(word: str) -> tuple[str, str, str]:
    """'today' / 'yesterday' / 'this week' / 'last week' / 'this month' -> (first day, last day, spoken label)."""
    import datetime as dt
    d = dt.date.today()
    w = (word or "").lower()
    if "yesterday" in w:
        y = d - dt.timedelta(days=1)
        return y.isoformat(), y.isoformat(), "yesterday"
    if "last week" in w:
        a = d - dt.timedelta(days=d.weekday() + 7)
        return a.isoformat(), (a + dt.timedelta(days=6)).isoformat(), "last week"
    if "week" in w or "7 days" in w or "seven days" in w:
        return (d - dt.timedelta(days=d.weekday())).isoformat(), d.isoformat(), "this week"
    if "month" in w:
        return d.replace(day=1).isoformat(), d.isoformat(), "this month"
    return d.isoformat(), d.isoformat(), "today"


def spoken_dur(sec: float) -> str:
    m = max(1, int(round(sec / 60.0)))
    if m < 60:
        return f"{m} minute" + ("s" if m != 1 else "")
    h, rem = divmod(m, 60)
    hs = f"{h} hour" + ("s" if h != 1 else "")
    return hs if not rem else f"{hs} and {rem} minute" + ("s" if rem != 1 else "")


def _what(label: str) -> str:
    app, sep, rest = label.partition(": ")
    t = rest if sep else label
    return re.sub(r"\s*\([^)]*\)$", "", t).strip(" …")


_SAY = {"Coding": "coding", "Watching": "watching videos", "Research & learning": "on research and learning",
        "Design & creative": "on design and creative work", "Writing & docs": "writing and on documents",
        "Meetings": "in meetings", "Communication": "on chats and email", "Money & shopping": "on money and shopping",
        "News & reading": "on news and reading", "Delilah": "in Delilah", "System & files": "on files and settings",
        "Music": "on music", "Social media": "on social media", "Gaming": "gaming", "Other": "on other things"}


def time_report(when: str = "today", target: str = "") -> str:
    """Spoken answer: where the time went, or how long on one activity."""
    d0, d1, label = days_for(when)
    rows = breakdown(d0, d1)
    total = sum(s for _, s in rows)
    if total < 120:
        return f"I haven't tracked much computer time {label} yet."
    if target:
        a = match_activity(target)
        if not a:
            return f"I'm not sure which activity '{target}' is. Try coding, watching, research or social media."
        s = dict(rows).get(a, 0.0)
        if s < 60:
            return f"Hardly any time {_SAY[a]} {label}."
        items = [_what(lbl) for lbl, sec in top_items(d0, a, d1, 2) if sec >= 120]
        extra = f", mostly {' and '.join(items)}" if items else ""
        return (f"{spoken_dur(s)} {_SAY[a]} {label}{extra}. "
                f"That's {round(100 * s / total)} percent of your {spoken_dur(total)} at the computer.")
    g = groups(rows)
    top = [f"{spoken_dur(s)} {_SAY[a]}" for a, s in rows if a != "Other" and s >= 300][:4]
    msg = f"You spent {spoken_dur(total)} at the computer {label}"
    if top:
        msg += ": " + ", ".join(top[:-1]) + (" and " if len(top) > 1 else "") + top[-1]
    msg += f". About {round(100 * g['productive'] / total)} percent was productive"
    if g["leisure"] >= 600:
        msg += f", and {spoken_dur(g['leisure'])} was leisure"
        w = dict(rows).get("Watching", 0.0)
        if w >= 600:
            items = [_what(lbl) for lbl, sec in top_items(d0, "Watching", d1, 1)]
            msg += f", mostly watching {items[0]}" if items else ""
    return msg + "."
