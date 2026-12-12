"""Delilah's news desk: three editions a day (morning, noon, evening + a recap of the day).

Sources are free and keyless, so there are no quotas to run out of:
  * Google News RSS: per-country editions, topic sections and searches. Each story lists how many
    outlets carry it, which is a good measure of how big the story is.
  * Outlets' own RSS feeds (Nigerian papers, BBC, Al Jazeera, NYT, Sky, ESPN): these come with a
    first paragraph Delilah can read out.

Stories from every feed are merged when they're about the same thing, then ranked: your country
first, then the world, by how many outlets carry them, how fresh they are and the topics you picked.
"""
import datetime as dt
import email.utils
import hashlib
import html
import json
import math
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import config
import store

# ---------------------------------------------------------------------- topics & countries
TOPICS = ["top", "politics", "business", "tech", "sports", "entertainment", "celebrity", "health", "science",
          "world"]
TOPIC_LABELS = {"top": "Top stories", "politics": "Politics", "business": "Business & finance", "tech": "Tech",
                "sports": "Sports", "entertainment": "Entertainment", "celebrity": "Drama & celebrity",
                "health": "Health", "science": "Science", "world": "World"}
TOPIC_COLORS = {"top": "#a5b4fc", "politics": "#f2637e", "business": "#f2b84b", "tech": "#38bdf8",
                "sports": "#34d399", "entertainment": "#c084fc", "celebrity": "#f472b6", "health": "#2dd4bf",
                "science": "#818cf8", "world": "#94a3b8"}
DEFAULT_TOPICS = ["politics", "business", "tech", "sports", "entertainment"]
EDITIONS = ["morning", "noon", "evening"]
EDITION_LABELS = {"morning": "Morning news", "noon": "Noon news", "evening": "Evening news"}

COUNTRIES = {
    "NG": {"name": "Nigeria", "hl": "en-NG", "words": r"nigeria\w*|lagos|abuja|kano|tinubu|naira|nnpc|inec|cbn|efcc|"
                                                      r"dangote|super eagles|nollywood|bbnaija|afrobeats?|ogun|rivers state|"
                                                      r"kaduna|enugu|ibadan|port harcourt|apc|pdp|senate president"},
    "GH": {"name": "Ghana", "hl": "en-GH", "words": r"ghana\w*|accra|kumasi|cedi|black stars|mahama"},
    "KE": {"name": "Kenya", "hl": "en-KE", "words": r"kenya\w*|nairobi|mombasa|shilling|ruto"},
    "ZA": {"name": "South Africa", "hl": "en-ZA", "words": r"south africa\w*|johannesburg|cape town|pretoria|rand|"
                                                           r"ramaphosa|bafana|springboks"},
    "US": {"name": "the US", "hl": "en-US", "words": r"\bu\.?s\.?\b|america\w*|washington|congress|white house"},
    "GB": {"name": "the UK", "hl": "en-GB", "words": r"\bu\.?k\.?\b|brit\w*|london|westminster|downing street"},
    "CA": {"name": "Canada", "hl": "en-CA", "words": r"canad\w*|ottawa|toronto|vancouver|carney"},
    "IN": {"name": "India", "hl": "en-IN", "words": r"india\w*|delhi|mumbai|rupee|modi"},
}

# Outlets' own feeds: (url, topic or "" to sort by keywords, region "local"/"global"). Local lists per country.
LOCAL_FEEDS = {
    "NG": [
        ("https://punchng.com/feed/", "", "Punch"),
        ("https://www.vanguardngr.com/feed/", "", "Vanguard"),
        ("https://www.premiumtimesng.com/feed", "", "Premium Times"),
        ("https://www.channelstv.com/feed/", "", "Channels TV"),
        ("https://dailypost.ng/feed/", "", "Daily Post"),
        ("https://www.legit.ng/rss/all.rss", "", "Legit"),
        ("https://nairametrics.com/feed/", "business", "Nairametrics"),
        ("https://businessday.ng/feed/", "business", "BusinessDay"),
        ("https://techcabal.com/feed/", "tech", "TechCabal"),
        ("https://www.bellanaija.com/feed/", "celebrity", "BellaNaija"),
    ],
}
GLOBAL_FEEDS = {
    "top": [("https://feeds.bbci.co.uk/news/world/rss.xml", "world", "BBC"),
            ("https://www.aljazeera.com/xml/rss/all.xml", "world", "Al Jazeera")],
    "world": [("https://rss.nytimes.com/services/xml/rss/nyt/World.xml", "world", "New York Times"),
              ("https://feeds.skynews.com/feeds/rss/world.xml", "world", "Sky News")],
    "business": [("https://feeds.bbci.co.uk/news/business/rss.xml", "business", "BBC")],
    "tech": [("https://feeds.bbci.co.uk/news/technology/rss.xml", "tech", "BBC")],
    "sports": [("https://feeds.bbci.co.uk/sport/rss.xml", "sports", "BBC Sport"),
               ("https://www.espn.com/espn/rss/news", "sports", "ESPN")],
    "entertainment": [("https://feeds.bbci.co.uk/news/entertainment_and_arts/rss.xml", "entertainment", "BBC")],
    "health": [("https://feeds.bbci.co.uk/news/health/rss.xml", "health", "BBC")],
    "science": [("https://feeds.bbci.co.uk/news/science_and_environment/rss.xml", "science", "BBC")],
}
_GN_SECTION = {"business": "BUSINESS", "tech": "TECHNOLOGY", "sports": "SPORTS", "entertainment": "ENTERTAINMENT",
               "health": "HEALTH", "science": "SCIENCE", "world": "WORLD"}
_GN_SEARCH = {"politics": "politics", "celebrity": "celebrity OR gossip OR drama OR breakup OR feud"}

_TOPIC_WORDS = [
    ("sports", r"\b(?:football|soccer|premier league|champions league|laliga|afcon|super eagles|falcons|"
               r"striker|goal(?:keeper)?s?|coach|match|fifa|caf|nba|nfl|tennis|boxing|olympics?|athlet\w+|"
               r"arsenal|chelsea|liverpool|man(?:chester)? (?:united|city)|barcelona|real madrid|transfer)\b"),
    ("tech", r"\b(?:tech\w*|startup|fintech|ai\b|artificial intelligence|app\b|software|google|apple|meta|"
             r"openai|microsoft|cyber\w*|internet|telecoms?|mtn|airtel|5g|crypto\w*|bitcoin|blockchain|gadget)"),
    ("business", r"\b(?:naira|dollar|economy|economic|inflation|cbn|interest rate|stock\w*|shares?|market|"
                 r"oil price|crude|nnpc|bank\w*|revenue|profit|tax\w*|budget|investors?|ngx|forex|fuel price|"
                 r"petrol|dangote|gdp|imf|world bank|bonds?|earnings)\b"),
    ("politics", r"\b(?:president|tinubu|governor|senat\w+|house of reps|lawmakers?|minister|apc|pdp|lp\b|"
                 r"labour party|inec|election\w*|campaign|party|politic\w*|obasanjo|atiku|obi\b|assembly|"
                 r"impeach\w*|policy|parliament|prime minister)\b"),
    ("celebrity", r"\b(?:bbnaija|celebrit\w+|actress|actor|singer|rapper|marriage|wedding|divorce|breakup|"
                  r"dating|baby mama|feud|drags?|slams?|reacts?|viral|influencer|instagram post)\b"),
    ("entertainment", r"\b(?:nollywood|movie|film|album|music|concert|grammy|afrobeats?|netflix|show|"
                      r"festival|award\w*|box office|series)\b"),
    ("health", r"\b(?:health|hospital|disease|outbreak|cholera|lassa|covid|malaria|vaccine|doctors?|nurses?|"
               r"ncdc|who\b|patients?|medical)\b"),
    ("science", r"\b(?:scien\w+|research\w*|space|nasa|climate|study finds|discovery|planet)\b"),
]
_TOPIC_RES = [(t, re.compile(p, re.I)) for t, p in _TOPIC_WORDS]
_STOP = set("a an the of to in on for and or but with at by from as is are was were be been it its this that "
            "after over into about says said say new amid against will would can could how why what who "
            "s nigeria nigerian".split())

# a story from a local outlet that names somewhere else is world news, not home news
_FOREIGN = re.compile(
    r"\b(?:gambia|ghana|senegal|morocco|egypt|kenya|ethiopia|sudan|somalia|cameroon|niger republic|chad|mali|"
    r"burkina|benin republic|togo|ivory coast|c[oô]te d.ivoire|south africa|zimbabwe|uganda|tanzania|rwanda|congo|"
    r"libya|tunisia|algeria|angola|liberia|sierra leone|u\.?s\.?a?\b|united states|america|trump|biden|"
    r"washington|white house|uk\b|britain|british|england|london|starmer|france|french|macron|germany|"
    r"german|italy|spain|portugal|russia\w*|putin|ukrain\w*|zelensky|china|chinese|beijing|xi jinping|japan|"
    r"korea|india|pakistan|iran|iraq|israel\w*|gaza|palestin\w*|hamas|lebanon|syria|saudi|qatar|dubai|uae|"
    r"turkey|canada|mexico|brazil|argentina|venezuela|australia|eu\b|european|nato|united nations|"
    r"premier league|laliga|serie a|bundesliga|champions league|nba|nfl|arsenal|chelsea|liverpool|"
    r"tottenham|spurs|man(?:chester)? (?:united|city)|barcelona|real madrid|psg|bayern|juventus)\b", re.I)

# hard news people need to hear about rises above the routine
_SERIOUS = re.compile(r"\b(?:killed|kills?|dead|deaths?|death toll|died|dies|attacks?|bomb\w*|explosion|blast|"
                      r"flood\w*|crash\w*|collapse[sd]?|kidnap\w*|abduct\w*|gunmen|bandits|terroris\w+|"
                      r"strike|protest\w*|emergency|outbreak|earthquake|fire guts|war|ceasefire|coup|"
                      r"resign\w*|sacked|arrested|price hike|fuel price|subsidy)\b", re.I)

_lock = threading.Lock()


# ---------------------------------------------------------------------- settings
def settings() -> dict:
    """Your news preferences (country, topics, times, switches)."""
    def g(k, d):
        try:
            return store.get_setting(k, "") or d
        except Exception:
            return d
    topics = [t for t in g("news_topics", ",".join(DEFAULT_TOPICS)).split(",") if t in TOPICS]
    country = g("news_country", getattr(config, "NEWS_COUNTRY", "NG")).upper()
    times = {"morning": g("news_time_morning", "07:00"), "noon": g("news_time_noon", "12:00"),
             "evening": g("news_time_evening", "18:00")}
    return {"topics": topics, "country": country if country in COUNTRIES else "NG", "times": times,
            "enabled": g("news_enabled", "1") == "1", "first_use": g("news_first_use", "1") == "1",
            "earliest": g("news_earliest", "05:30")}


def _country() -> str:
    return settings()["country"]


def save_settings(**kw):
    for k, v in kw.items():
        if k == "topics":
            v = ",".join(t for t in v if t in TOPICS)
        elif isinstance(v, bool):
            v = "1" if v else "0"
        elif k in EDITIONS:
            k = f"time_{k}"
        store.set_setting(f"news_{k}", str(v))


# ---------------------------------------------------------------------- storage
def _ensure():
    with store.db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS news_items(
            id TEXT PRIMARY KEY, title TEXT, source TEXT, url TEXT, ts REAL, descr TEXT, topic TEXT,
            region TEXT, outlets INTEGER DEFAULT 1, feed TEXT, fetched REAL)""")
        con.execute("CREATE INDEX IF NOT EXISTS news_items_ts ON news_items(ts)")
        con.execute("""CREATE TABLE IF NOT EXISTS news_editions(
            id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, day TEXT, created REAL, data TEXT,
            delivered REAL DEFAULT 0, UNIQUE(kind, day))""")


# ---------------------------------------------------------------------- fetching
def _gn(path: str, country: str, query: str = "") -> str:
    hl = COUNTRIES[country]["hl"]
    q = f"&gl={country}&ceid={country}:{hl.split('-')[0]}&hl={hl}"
    if query:
        return f"https://news.google.com/rss/search?q={urllib.parse.quote_plus(query + ' when:1d')}{q}"
    return f"https://news.google.com/rss{path}?{q[1:]}"


def feed_plan(country: str, topics: list[str]) -> list[tuple[str, str, str, str]]:
    """[(url, topic, region, source name)] to fetch for these choices."""
    plan = [(_gn("", country), "top", "", ""), (_gn("/headlines/section/topic/NATION", country), "", "local", "")]
    for t in topics:
        if t in _GN_SECTION:
            plan.append((_gn(f"/headlines/section/topic/{_GN_SECTION[t]}", country), t, "", ""))
        if t in _GN_SEARCH:
            plan.append((_gn("", country, f"{COUNTRIES[country]['name'].replace('the ', '')} {_GN_SEARCH[t]}"),
                         t, "local", ""))
            plan.append((_gn("", "US", _GN_SEARCH[t]), t, "global", ""))
    plan.append((_gn("/headlines/section/topic/WORLD", "US"), "world", "global", ""))
    for url, t, name in LOCAL_FEEDS.get(country, []):
        if not t or t in topics or t == "business":
            plan.append((url, t, "local", name))
    for t in ["top"] + topics:
        for url, tt, name in GLOBAL_FEEDS.get(t, []):
            plan.append((url, tt, "global", name))
    seen, out = set(), []
    for p in plan:
        if p[0] not in seen:
            seen.add(p[0])
            out.append(p)
    return out


def _get(url: str, timeout: float = 10.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Delilah/1.0",
                                               "Accept": "application/rss+xml, application/xml, text/xml"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(3_000_000)


def _clean(s: str) -> str:
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    s = re.sub(r"\b(?:Read More|Continue reading|The post .+? appeared first on .+?)[:.].*$", "", s, flags=re.I)
    s = re.sub(r"https?://\S+", "", s)
    return " ".join(s.split())


def _parse(raw: bytes, feed_url: str, topic: str, region: str, source: str) -> list[dict]:
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raw = re.sub(rb"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)", b"&amp;", raw)
        root = ET.fromstring(raw)
    google = "news.google.com" in feed_url
    out = []
    for it in root.iter("item"):
        title = _clean(it.findtext("title") or "")
        link = (it.findtext("link") or "").strip()
        if not title or not link:
            continue
        src = source
        srcel = it.find("source")
        if google:
            if srcel is not None and srcel.text:
                src = srcel.text.strip()
            if src and title.endswith(" - " + src):
                title = title[: -len(src) - 3].strip()
            elif " - " in title:
                title, src = title.rsplit(" - ", 1)
        try:
            ts = email.utils.parsedate_to_datetime(it.findtext("pubDate") or "").timestamp()
        except Exception:
            ts = time.time()
        desc_raw = it.findtext("description") or ""
        outlets = max(1, desc_raw.count("&lt;li") + desc_raw.count("<li")) if google else 1
        desc = "" if google else _clean(desc_raw)[:400]
        if desc and _norm(desc)[:40] == _norm(title)[:40]:
            desc = ""
        out.append({"title": title, "source": src or "News", "url": link, "ts": ts, "descr": desc,
                    "topic": topic, "region": region, "outlets": outlets, "feed": feed_url})
    return out


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", (s or "").lower())


def _topic_of(title: str, descr: str = "") -> str:
    """The topic with the most matching words (the headline counts double)."""
    best, best_n = "", 0
    for t, rx in _TOPIC_RES:
        n = 2 * len(rx.findall(title)) + len(rx.findall(descr[:300]))
        if n > best_n:
            best, best_n = t, n
    return best


def _region_of(text: str, country: str, local_feed: bool) -> str:
    if re.search(rf"\b(?:{COUNTRIES[country]['words']})\b", text, re.I):
        return "local"
    if local_feed and not _FOREIGN.search(text):
        return "local"
    return "global"


def _classify(item: dict, country: str) -> dict:
    if not item["topic"] or item["topic"] == "top":
        item["topic"] = _topic_of(item["title"], item.get("descr", "")) or item["topic"] or "top"
    item["region"] = _region_of(f"{item['title']} {item.get('descr', '')[:200]}", country,
                                item["region"] == "local")
    if item["region"] == "global" and item["topic"] == "top":
        item["topic"] = "world"
    return item


def refresh(force: bool = False, max_age: float = 20 * 60) -> int:
    """Fetch every feed for your choices (in parallel) and store new items. Returns how many were stored."""
    _ensure()
    s = settings()
    last = float(store.get_setting("news_last_fetch", "0") or 0)
    if not force and time.time() - last < max_age:
        return 0
    plan = feed_plan(s["country"], s["topics"])

    def one(p):
        url, topic, region, name = p
        try:
            return _parse(_get(url), url, topic, region, name)
        except Exception as e:
            print(f"[news] {url[:70]}: {e}", flush=True)
            return []

    with ThreadPoolExecutor(max_workers=10) as ex:
        batches = list(ex.map(one, plan))
    now, n = time.time(), 0
    cutoff = now - 36 * 3600
    with _lock, store.db() as con:
        for items in batches:
            for it in items:
                if it["ts"] < cutoff or it["ts"] > now + 3600:
                    continue
                _classify(it, s["country"])
                iid = hashlib.sha1((it["source"] + "|" + _norm(it["title"])).encode()).hexdigest()[:16]
                cur = con.execute(
                    "INSERT INTO news_items(id,title,source,url,ts,descr,topic,region,outlets,feed,fetched) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                    "outlets=max(news_items.outlets, excluded.outlets), fetched=excluded.fetched, "
                    "descr=CASE WHEN news_items.descr='' THEN excluded.descr ELSE news_items.descr END",
                    (iid, it["title"], it["source"], it["url"], it["ts"], it["descr"], it["topic"], it["region"],
                     it["outlets"], it["feed"], now))
                n += cur.rowcount
        con.execute("DELETE FROM news_items WHERE ts < ?", (now - 3 * 86400,))
        con.execute("DELETE FROM news_editions WHERE created < ?", (now - 14 * 86400,))
    store.set_setting("news_last_fetch", str(now))
    return n


# ---------------------------------------------------------------------- stories (merged items)
def _tokens(title: str) -> set:
    return {w for w in _norm(title).split() if len(w) > 2 and w not in _STOP}


_SOURCE_WEIGHT = {"bbc": 1.0, "reuters": 1.0, "premium times": 0.9, "channels tv": 0.9, "punch": 0.8,
                  "al jazeera": 0.9, "new york times": 0.9, "thecable": 0.8, "nairametrics": 0.8,
                  "businessday": 0.8, "techcabal": 0.9, "vanguard": 0.7}


def stories(since: float, until: float | None = None, topics: list[str] | None = None) -> list[dict]:
    """Merge the items in [since, until] into stories, ranked. Each story:
    {key, title, source, sources, url, ts, descr, topic, region, outlets, score}."""
    _ensure()
    until = until or time.time() + 60
    with store.db() as con:
        rows = [dict(r) for r in con.execute(
            "SELECT * FROM news_items WHERE ts BETWEEN ? AND ? ORDER BY outlets DESC, ts DESC", (since, until))]
    groups: list[dict] = []
    for r in rows:
        tk = _tokens(r["title"])
        if not tk:
            continue
        best, best_sim = None, 0.0
        for g in groups:
            inter = len(tk & g["tokens"])
            if not inter:
                continue
            sim = inter / max(1, min(len(tk), len(g["tokens"])))
            jac = inter / len(tk | g["tokens"])
            if (jac >= 0.42 or (inter >= 3 and sim >= 0.6)) and sim > best_sim:
                best, best_sim = g, sim
        if best is None:
            groups.append({"tokens": set(tk), "items": [r]})
        else:
            best["items"].append(r)
            best["tokens"] |= tk if len(best["tokens"]) < 14 else set()
    want = set(topics) if topics else None
    now = time.time()
    out = []
    for g in groups:
        its = g["items"]
        sources = list(dict.fromkeys(i["source"] for i in its))
        outlets = max(max(i["outlets"] for i in its), len(sources))
        lead = max(its, key=lambda i: (_SOURCE_WEIGHT.get(i["source"].lower(), 0.5) + (0.3 if i["descr"] else 0),
                                       -len(i["title"])))
        topic = Counter(i["topic"] for i in its if i["topic"] not in ("top",)).most_common(1)
        topic = topic[0][0] if topic else "top"
        titles = " ".join(i["title"] for i in its)
        if re.search(rf"\b(?:{COUNTRIES[_country()]['words']})\b", titles, re.I):
            region = "local"
        elif _FOREIGN.search(titles):
            region = "global"
        else:
            region = "local" if any(i["region"] == "local" for i in its) else "global"
        if region == "global" and topic == "top":
            topic = "world"
        descr = next((i["descr"] for i in sorted(its, key=lambda i: -len(i["descr"] or "")) if i["descr"]), "")
        ts = max(i["ts"] for i in its)
        age_h = max(0.0, (now - ts) / 3600)
        score = (math.log2(1 + outlets) * 1.6 + len(sources) * 0.5
                 + max(_SOURCE_WEIGHT.get(s.lower(), 0.5) for s in sources)
                 + 1.2 * math.exp(-age_h / 8)
                 + (0.8 if want is not None and topic in want else 0)
                 + (1.0 if _SERIOUS.search(lead["title"]) else 0)
                 - (1.0 if re.search(r"\b(?:opinion|op-ed|column|by [A-Z][a-z]+ [A-Z][a-z]+,?$)|–\s*By\b",
                                     lead["title"]) else 0))
        out.append({"key": hashlib.sha1(" ".join(sorted(g["tokens"])).encode()).hexdigest()[:12],
                    "tokens": sorted(g["tokens"]), "title": lead["title"], "source": lead["source"],
                    "sources": sources[:8], "url": lead["url"], "ts": ts, "descr": descr, "topic": topic,
                    "region": region, "outlets": outlets, "score": round(score, 3)})
    out.sort(key=lambda s: -s["score"])
    return out


def _same(a: dict, keys: list[list[str]]) -> bool:
    ta = set(a["tokens"])
    for tk in keys:
        tb = set(tk)
        inter = len(ta & tb)
        if inter and (inter / len(ta | tb) >= 0.42 or (inter >= 3 and inter / max(1, min(len(ta), len(tb))) >= 0.6)):
            return True
    return False


# ---------------------------------------------------------------------- editions
def _day_start(now: dt.datetime) -> float:
    return dt.datetime.combine(now.date(), dt.time(0, 0)).timestamp()


def _windows(kind: str, now: dt.datetime) -> tuple[float, float]:
    t = now.timestamp()
    if kind == "morning":
        return t - 14 * 3600, t
    if kind == "noon":
        return t - 7 * 3600, t
    return t - 8 * 3600, t


def _pick(cands: list[dict], topics: list[str], n_local: int, n_global: int, seen: list) -> tuple[list, list]:
    """Your country first, then the world; one or two stories from each topic you picked."""
    local = [s for s in cands if s["region"] == "local" and not _same(s, seen)]
    glob = [s for s in cands if s["region"] == "global" and not _same(s, seen)]

    def fill(pool, n, per_topic):
        chosen = pool[:max(2, n // 3)]                         # the biggest stories, whatever the topic
        floor = 0.6 * pool[0]["score"] if pool else 0
        for t in topics:
            for s in [s for s in pool if s["topic"] == t and s not in chosen and s["score"] >= floor][:per_topic]:
                chosen.append(s)
        for s in pool:
            if len(chosen) >= n:
                break
            if s not in chosen:
                chosen.append(s)
        allowed = set(topics) | {"top", "world"}
        chosen = [s for s in chosen if s["topic"] in allowed or s is pool[0]][:n]
        return sorted(chosen, key=lambda s: -s["score"])

    return fill(local, n_local, 1), fill(glob, n_global, 1)


def build(kind: str, now: dt.datetime | None = None, brain=None, save: bool = True) -> dict:
    """Make (and store) today's edition of this kind."""
    now = now or dt.datetime.now()
    s = settings()
    try:
        refresh()
    except Exception as e:
        print(f"[news] refresh failed: {e}", flush=True)
    since, until = _windows(kind, now)
    cands = stories(since, until, s["topics"])
    day = now.date().isoformat()
    seen = []
    with store.db() as con:
        for r in con.execute("SELECT data FROM news_editions WHERE day=? AND kind!=?", (day, kind)):
            try:
                d = json.loads(r[0])
                seen += [x["tokens"] for x in d.get("local", []) + d.get("global", [])]
            except Exception:
                pass
    n_loc, n_glob = {"morning": (6, 4), "noon": (4, 3), "evening": (5, 3)}[kind]
    local, glob = _pick(cands, s["topics"], n_loc, n_glob, seen)
    if len(local) + len(glob) < 4:                               # a quiet spell: allow repeats
        local, glob = _pick(cands, s["topics"], n_loc, n_glob, [])
    ed = {"kind": kind, "day": day, "created": time.time(), "country": COUNTRIES[s["country"]]["name"],
          "local": local, "global": glob, "recap": "", "recap_points": []}
    if kind == "evening":
        day_st = stories(_day_start(now) - 3 * 3600, now.timestamp(), s["topics"])
        ed["recap_points"] = _recap_points(day_st, s["topics"])
        ed["recap"] = _recap(ed["recap_points"], ed["country"], brain)
    if save:
        _ensure()
        with store.db() as con:
            con.execute("INSERT INTO news_editions(kind, day, created, data) VALUES(?,?,?,?) "
                        "ON CONFLICT(kind, day) DO UPDATE SET created=excluded.created, data=excluded.data",
                        (kind, day, ed["created"], json.dumps(ed)))
    return ed


def _recap_points(day_st: list[dict], topics: list[str]) -> list[dict]:
    """The day's biggest stories per section, for the evening recap."""
    pts = []
    for region in ("local", "global"):
        pool = [s for s in day_st if s["region"] == region]
        by_topic: dict[str, list] = {}
        for st in pool:
            by_topic.setdefault(st["topic"], []).append(st)
        order = sorted(by_topic, key=lambda t: -by_topic[t][0]["score"])
        order = [t for t in order if t in topics or t in ("top", "world")][:5]
        for t in order:
            for st in by_topic[t][:2 if region == "local" else 1]:
                pts.append(dict(score=st["score"], **{"region": region, "topic": t, "title": st["title"], "descr": st["descr"][:220],
                            "outlets": st["outlets"], "source": st["source"]}))
    order = {"local": 0, "global": 1}
    return sorted(pts, key=lambda p: (order[p["region"]], -p["score"]))


def _recap(points: list[dict], country: str, brain=None) -> str:
    """A detailed but listenable summary of the day. AI writes it when available; rules otherwise."""
    if not points:
        return ""
    lines = "\n".join(f"- [{'%s' % country if p['region'] == 'local' else 'World'} / {TOPIC_LABELS[p['topic']]}] "
                      f"{p['title']}" + (f" — {p['descr']}" if p['descr'] else "") for p in points)
    instr = (f"You are a radio news editor. Write the end-of-day recap for a listener in {country}: "
             f"{country} first, then the world. 6 to 9 sentences, plain spoken English, no lists, no markdown, "
             "no greetings. The headlines are in order of importance: cover them in that order and never "
             "leave out deaths, attacks or disasters. Join related stories, say why the biggest ones "
             "matter, and only use facts from the headlines given.")
    raw = ""
    try:
        import cloud_llm
        raw = cloud_llm.summarize(lines, instr, max_tokens=420) or ""
    except Exception:
        raw = ""
    if not raw and brain is not None and getattr(config, "NEWS_AI_RECAP", True):
        try:
            with brain._acquire_lock(None, timeout=20):
                brain._ensure(silent=True)
                out = brain.llm.create_chat_completion(
                    messages=[{"role": "system", "content": instr + ("\n/no_think" if brain.is_qwen3 else "")},
                              {"role": "user", "content": lines[:2500]}],
                    temperature=0.3, max_tokens=360)
                brain.last_used = time.time()
            raw = out["choices"][0]["message"]["content"] or ""
        except Exception as e:
            print(f"[news] AI recap failed: {e}", flush=True)
            raw = ""
    raw = re.sub(r"(?m)^\s*[-*#]+\s*", "", raw or "").strip()
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.S).strip()
    if len(raw) > 120:
        return " ".join(raw.split())
    # rules: one or two sentences per section
    out, last = [], None
    for p in points:
        where = country if p["region"] == "local" else "Around the world"
        lead = f"{where}, in {TOPIC_LABELS[p['topic']].lower()}: " if (p["region"], p["topic"]) != last else "Also, "
        last = (p["region"], p["topic"])
        out.append(lead + p["title"].rstrip(".") + ".")
    return " ".join(out)


def edition(kind: str, day: str | None = None) -> dict | None:
    _ensure()
    day = day or dt.date.today().isoformat()
    with store.db() as con:
        r = con.execute("SELECT data, delivered FROM news_editions WHERE kind=? AND day=?", (kind, day)).fetchone()
    if not r:
        return None
    d = json.loads(r[0])
    d["delivered"] = r[1]
    return d


def mark_delivered(kind: str, day: str | None = None):
    _ensure()
    with store.db() as con:
        con.execute("UPDATE news_editions SET delivered=? WHERE kind=? AND day=?",
                    (time.time(), kind, day or dt.date.today().isoformat()))


def current_kind(now: dt.datetime | None = None) -> str:
    h = (now or dt.datetime.now()).hour
    return "morning" if h < 12 else ("noon" if h < 17 else "evening")


# ---------------------------------------------------------------------- reading it out
def _speakable(title: str) -> str:
    t = re.sub(r"\s*[|•]\s*.*$", "", title)                      # "Headline | Section" → "Headline"
    t = re.sub(r"^(?:BREAKING(?: NEWS)?|JUST IN|UPDATE|LIVE|VIDEO|PHOTOS?|EXCLUSIVE|WATCH|OPINION)\s*[:!-]\s*", "", t, flags=re.I)
    t = t.strip().rstrip(".")
    return t if t[-1:] in "?!" else t + "."


def _first_sentence(descr: str, title: str, max_words: int = 32) -> str:
    if not descr:
        return ""
    s = re.split(r"(?<=[.!?])\s+", descr.strip())[0]
    if len(set(_norm(s).split()) - set(_norm(title).split())) < 4:
        return ""
    w = s.split()
    return " ".join(w[:max_words]) + ("…" if len(w) > max_words else "")


def script(ed: dict, topic: str | None = None) -> list[tuple[str, dict | None]]:
    """[(spoken line, story or None)] for an edition; topic narrows it to one section."""
    kind, country = ed["kind"], ed["country"]
    hello = {"morning": "Good morning. Here's your morning news", "noon": "Here's the news at noon",
             "evening": "Here's the evening news"}[kind]
    local, glob = ed["local"], ed["global"]
    if topic:
        local = [s for s in local if s["topic"] == topic]
        glob = [s for s in glob if s["topic"] == topic]
    segs: list[tuple[str, dict | None]] = []
    if not local and not glob:
        return [(f"No new {TOPIC_LABELS.get(topic, '').lower()} stories since the last update.", None)]
    segs.append((f"{hello}{', ' + TOPIC_LABELS[topic].lower().replace('&', 'and') if topic else ''}. {country} first.", None)
                 if local else (f"{hello}. Nothing major from {country}, so the world.", None))
    last_t = None
    for s in local:
        lead = "" if s["topic"] == last_t or s["topic"] == "top" or topic else \
            f"{TOPIC_LABELS[s['topic']].replace('&', 'and')}. "
        last_t = s["topic"]
        line = lead + _speakable(s["title"])
        extra = _first_sentence(s["descr"], s["title"])
        if extra:
            line += " " + extra
        if len(s["sources"]) >= 4:
            line += " It's all over the news."
        segs.append((line, s))
    if glob:
        segs.append(("Around the world.", None))
        for s in glob:
            line = _speakable(s["title"])
            extra = _first_sentence(s["descr"], s["title"], 26)
            if extra:
                line += " " + extra
            segs.append((line, s))
    if kind == "evening" and ed.get("recap") and not topic:
        segs.append(("And now, your day in summary.", None))
        for sent in _chunks(ed["recap"]):
            segs.append((sent, {"recap": True}))
    segs.append(("That's the news. The full list is in the Hub.", None))
    return segs


def _chunks(text: str, max_chars: int = 260) -> list[str]:
    parts, cur = [], ""
    for sent in re.split(r"(?<=[.!?])\s+", text):
        if cur and len(cur) + len(sent) > max_chars:
            parts.append(cur)
            cur = sent
        else:
            cur = (cur + " " + sent).strip()
    if cur:
        parts.append(cur)
    return parts


def overlay_card(s: dict) -> dict:
    """One story as a card for the pill's news stack."""
    if s.get("recap"):
        return {"key": "recap", "topic": "top", "label": "Today in summary", "color": "#f8fafc",
                "title": "Your day in summary", "source": "Delilah", "url": None, "when": ""}
    mins = int(max(0, time.time() - s["ts"]) // 60)
    when = f"{mins}m" if mins < 60 else (f"{mins // 60}h" if mins < 1440 else f"{mins // 1440}d")
    more = len(s["sources"]) - 1
    return {"key": s["key"], "topic": s["topic"], "label": TOPIC_LABELS[s["topic"]],
            "color": TOPIC_COLORS[s["topic"]], "title": s["title"],
            "source": s["source"] + (f" +{more}" if more > 0 else ""), "url": s["url"], "when": when,
            "local": s["region"] == "local"}


# ---------------------------------------------------------------------- the schedule
def _hm(s: str) -> dt.time:
    try:
        h, m = s.split(":")
        return dt.time(int(h), int(m))
    except Exception:
        return dt.time(7, 0)


def user_present(max_idle_s: int = 120) -> bool:
    """Someone is at the laptop: the screen is unlocked and there was input in the last two minutes."""
    import subprocess
    try:
        lk = subprocess.run(["gdbus", "call", "--session", "--dest", "org.gnome.ScreenSaver", "--object-path",
                             "/org/gnome/ScreenSaver", "--method", "org.gnome.ScreenSaver.GetActive"],
                            capture_output=True, text=True, timeout=3).stdout
        if "true" in lk:
            return False
        idle = subprocess.run(["gdbus", "call", "--session", "--dest", "org.gnome.Mutter.IdleMonitor",
                               "--object-path", "/org/gnome/Mutter/IdleMonitor/Core", "--method",
                               "org.gnome.Mutter.IdleMonitor.GetIdletime"],
                              capture_output=True, text=True, timeout=3).stdout
        m = re.search(r"(\d+)", idle)
        return bool(m) and int(m.group(1)) < max_idle_s * 1000
    except Exception:
        return True


# when an edition stops being worth reading if you weren't around for it
_ENDS = {"morning": dt.time(11, 30), "noon": dt.time(16, 30), "evening": dt.time(23, 30)}


def due_edition(now: dt.datetime, present: bool) -> str | None:
    """Which edition should play now (None = nothing). Morning starts at its time, or as soon as you
    first use the laptop after the earliest time; every edition waits until you're at the laptop."""
    s = settings()
    if not s["enabled"] or not present:
        return None
    day = now.date().isoformat()
    for kind in reversed(EDITIONS):          # latest first: a missed morning gives way to noon
        start = _hm(s["times"][kind])
        if kind == "morning" and s["first_use"]:
            start = min(start, _hm(s["earliest"]))
        if not (start <= now.time() < _ENDS[kind]):
            continue
        ed = edition(kind, day)
        if ed and ed.get("delivered"):
            return None
        return kind
    return None


class NewsScheduler(threading.Thread):
    """Checks every 30 s; builds each edition a few minutes ahead, plays it when you're there."""

    def __init__(self, deliver, can_speak=lambda: True, brain=None):
        super().__init__(daemon=True, name="news")
        self.deliver, self.can_speak, self.brain = deliver, can_speak, brain
        self._building = False

    def _prebuild(self, now: dt.datetime):
        s = settings()
        for kind in EDITIONS:
            t = dt.datetime.combine(now.date(), _hm(s["times"][kind]))
            if t - dt.timedelta(minutes=10) <= now < t and not edition(kind):
                self._build(kind)

    def _build(self, kind: str):
        if self._building:
            return
        self._building = True
        try:
            build(kind, brain=self.brain)
        except Exception as e:
            print(f"[news] build {kind} failed: {e}", flush=True)
        finally:
            self._building = False

    def check(self, now: dt.datetime | None = None):
        now = now or dt.datetime.now()
        self._prebuild(now)
        kind = due_edition(now, user_present())
        if not kind or not self.can_speak():
            return
        ed = edition(kind)
        if not ed or time.time() - ed.get("created", 0) > 45 * 60:
            self._build(kind)
            ed = edition(kind)
        if ed and not ed.get("delivered"):
            mark_delivered(kind)
            self.deliver(kind)

    def run(self):
        time.sleep(20)
        while True:
            try:
                self.check()
            except Exception as e:
                print(f"[news] scheduler: {e}", flush=True)
            time.sleep(30)
