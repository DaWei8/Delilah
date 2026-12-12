"""Smart web-routing algorithm for Delilah.

Decides the fastest, lowest-RAM execution tier for every web task:
  Tier 0 (direct_api):   Weather (wttr.in), News RSS, explicit Wikipedia (<300ms)
  Tier 1 (json_search):  Self-hosted SearXNG JSON -> ddgs fallback -> Instant Answer
                         (+ trafilatura pure-HTTP article extraction if snippets are thin)
  Tier 2 (hub_browser):  Delilah Hub QtWebEngine (visual open/read or JS-rendered public pages)
  Tier 3 (chrome_cdp):   Playwright over Chrome CDP (logged-in sites, clicking, typing, forms)
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass

_SEARCH_CACHE: dict[str, tuple[float, str]] = {}
_CACHE_TTL_S = 300.0

import config

URL_RE = re.compile(r"^(?:https?://|[a-z0-9.-]+\.[a-z]{2,}(?:/|$))", re.I)
INTERACTIVE_RE = re.compile(
    r"\b(?:click|press|tap|type|fill|submit|login|sign\s*in|scroll|check\s+my|open\s+my|"
    r"compose|reply|comment|upload|download|cart|checkout)\b",
    re.I,
)
AUTH_SITES_RE = re.compile(
    r"\b(?:gmail|mail\.google|youtube|github|linkedin|whatsapp|telegram|notion|"
    r"slack|discord|drive\.google|docs\.google|calendar\.google|chatgpt|claude|"
    r"reddit|x\.com|twitter|instagram|facebook)\b",
    re.I,
)
VISUAL_OPEN_RE = re.compile(r"\b(?:open|show|launch|view|display|pull\s+up)\b", re.I)
DEEP_READ_RE = re.compile(r"\b(?:read|summarize|summarise|explain|article|full\s+page)\b", re.I)


@dataclass(frozen=True)
class RouteDecision:
    tier: str       # "direct_api" | "json_search" | "trafilatura" | "hub_browser" | "chrome_cdp"
    reason: str
    target: str


_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _searxng_url() -> str:
    return getattr(config, "SEARXNG_URL", "http://127.0.0.1:8080").rstrip("/")


def is_searxng_available(timeout: float = 0.35) -> bool:
    """Fast health check for local SearXNG instance."""
    try:
        req = urllib.request.Request(f"{_searxng_url()}/healthz", method="GET")
        with _LOCAL_OPENER.open(req, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        try:
            req = urllib.request.Request(f"{_searxng_url()}/", method="GET")
            with _LOCAL_OPENER.open(req, timeout=timeout) as resp:
                return resp.status == 200
        except Exception:
            return False


def decide_route(
    query_or_url: str,
    intent: str = "search",
    prefer_visual: bool = False,
) -> RouteDecision:
    """Classify a web request into the optimal execution tier.

    Args:
        query_or_url: Natural-language query or URL.
        intent: One of "search", "browse", "interact".
        prefer_visual: True when the user explicitly wants the page displayed.
    """
    q = (query_or_url or "").strip()
    low = q.lower()
    has_url = bool(URL_RE.match(q))

    import chrome_cdp
    cdp_up = chrome_cdp.is_cdp_available()

    # 1. Explicit UI interaction (click, type, scroll, form fill, auth-gated apps)
    if intent == "interact" or INTERACTIVE_RE.search(low):
        if cdp_up or AUTH_SITES_RE.search(low):
            return RouteDecision("chrome_cdp", "interactive or auth-gated site -> Chrome CDP", q)
        return RouteDecision("hub_browser", "interactive request without CDP -> Hub browser", q)

    # 2. Direct live feeds (weather, news RSS, explicit Wikipedia)
    import web_summary
    if not has_url and (
        web_summary.NEWS_RE.search(q)
        or "weather" in low
        or "forecast" in low
        or "wikipedia" in low
    ):
        return RouteDecision("direct_api", "live feed (weather/news/wikipedia)", q)

    # 3. Direct URL handling
    if has_url:
        if AUTH_SITES_RE.search(low) and cdp_up:
            return RouteDecision("chrome_cdp", "auth-gated URL with active Chrome CDP", q)
        if prefer_visual or (intent == "browse" and VISUAL_OPEN_RE.search(low)):
            return RouteDecision("hub_browser", "visual page open requested", q)
        if DEEP_READ_RE.search(low) or intent == "browse":
            return RouteDecision("trafilatura", "fast HTTP article extraction before browser fallback", q)
        return RouteDecision("hub_browser", "URL open in Hub browser", q)

    # 4. General search queries -> fast JSON search first!
    if prefer_visual and VISUAL_OPEN_RE.search(low):
        return RouteDecision("hub_browser", "user asked to visually open search", q)
    return RouteDecision("json_search", "fast JSON search (SearXNG -> ddgs -> Instant Answer)", q)


def search_searxng(query: str, max_results: int = 5, timeout: float = 2.0) -> list[dict]:
    """Query local SearXNG JSON endpoint using fast non-CAPTCHA engines."""
    u = (
        f"{_searxng_url()}/search?q={urllib.parse.quote_plus(query)}"
        "&format=json&language=en&engines=brave,wikipedia"
    )
    req = urllib.request.Request(u, headers={"Accept": "application/json", "User-Agent": "Delilah/1.0"})
    with _LOCAL_OPENER.open(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="ignore"))
    hits: list[dict] = []
    for box in (data.get("infoboxes") or [])[:1]:
        if box.get("content"):
            hits.append({
                "title": box.get("infobox", "Summary"),
                "url": box.get("id", ""),
                "snippet": box["content"],
                "engine": "infobox",
            })
    for r in (data.get("results") or [])[:max_results]:
        hits.append({
            "title": (r.get("title") or "").strip(),
            "url": (r.get("url") or "").strip(),
            "snippet": (r.get("content") or "").strip(),
            "engine": ",".join(r.get("engines") or [r.get("engine") or "searxng"]),
        })
    return [h for h in hits if h["snippet"] or h["title"]]


def search_ddgs(query: str, max_results: int = 5) -> list[dict]:
    """In-process DuckDuckGo search via `ddgs` (proxy-aware) when SearXNG is unavailable."""
    import net_env
    from ddgs import DDGS

    proxy = net_env.configure_network_env() or None
    kwargs = {"timeout": 6}
    if proxy:
        kwargs["proxy"] = proxy
    raw = DDGS(**kwargs).text(query, max_results=max_results)
    hits: list[dict] = []
    for r in raw or []:
        hits.append({
            "title": (r.get("title") or "").strip(),
            "url": (r.get("href") or r.get("url") or "").strip(),
            "snippet": (r.get("body") or r.get("snippet") or "").strip(),
            "engine": "ddgs",
        })
    return [h for h in hits if h["snippet"] or h["title"]]


def search_ddg_html_lite(query: str, max_results: int = 5, timeout: float = 5.0) -> list[dict]:
    """Pure-HTTPS DuckDuckGo HTML fallback using stdlib urllib (works directly over HTTP_PROXY)."""
    import html as _html
    import net_env
    net_env.configure_network_env()
    u = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote_plus(query)}"
    req = urllib.request.Request(
        u,
        headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        page = resp.read(350_000).decode("utf-8", errors="ignore")
    titles = re.findall(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', page, re.S)
    snips = re.findall(r'class="result__snippet"[^>]*>(.*?)</(?:a|div)>', page, re.S)
    hits: list[dict] = []
    for idx, (href, raw_t) in enumerate(titles[:max_results]):
        clean_t = _html.unescape(re.sub(r"<[^>]+>", "", raw_t)).strip()
        raw_s = snips[idx] if idx < len(snips) else ""
        clean_s = _html.unescape(re.sub(r"<[^>]+>", "", raw_s)).strip()
        url = href
        m_uddg = re.search(r"[?&]uddg=([^&]+)", href)
        if m_uddg:
            url = urllib.parse.unquote(m_uddg.group(1))
        if clean_t or clean_s:
            hits.append({"title": clean_t, "url": url, "snippet": clean_s, "engine": "ddg-html"})
    return hits


def search_wikipedia_api(query: str, max_results: int = 3, timeout: float = 4.5) -> list[dict]:
    """Zero-key Wikipedia search fallback over HTTPS."""
    import html as _html
    import net_env
    net_env.configure_network_env()
    u = (
        "https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch="
        + urllib.parse.quote_plus(query)
        + f"&format=json&srlimit={int(max_results)}"
    )
    req = urllib.request.Request(u, headers={"User-Agent": "Delilah/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="ignore"))
    hits: list[dict] = []
    for r in (data.get("query") or {}).get("search") or []:
        title = (r.get("title") or "").strip()
        snip = _html.unescape(re.sub(r"<[^>]+>", "", r.get("snippet") or "")).strip()
        if title and snip:
            hits.append({
                "title": title,
                "url": f"https://en.wikipedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'))}",
                "snippet": snip,
                "engine": "wikipedia",
            })
    return hits


def fetch_article_text(url: str, max_chars: int = 3200, timeout: float = 4.0) -> str:
    """Fast pure-HTTP article extraction using trafilatura (0 browser RAM)."""
    import trafilatura

    norm = url if url.startswith(("http://", "https://")) else f"https://{url}"
    req = urllib.request.Request(
        norm,
        headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Delilah/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        html = resp.read(512_000).decode("utf-8", errors="ignore")
    extracted = trafilatura.extract(html, include_comments=False, include_tables=False) or ""
    return extracted.strip()[:max_chars]


def api_lookup(query: str) -> dict:
    """Search APIs only, never the browser: Tier 0 live feeds, then SearXNG -> ddgs -> Instant Answer.
    Returns {"answer": text} (a ready answer), {"results": text, "source": engine} (results to
    summarize), or {} when nothing useful came back."""
    import web_summary

    q = (query or "").strip()
    if not q or not web_summary._is_online():
        return {}
    decision = decide_route(q, intent="search")
    if decision.tier == "direct_api":
        ans = web_summary.fetch_summary(q)
        if ans:
            return {"answer": ans, "source": "live feed"}
    hits: list[dict] = []
    search_chain = [
        (search_ddgs, {}),
        (search_ddg_html_lite, {}),
        (search_wikipedia_api, {}),
    ]
    if sys.platform.startswith("linux"):
        search_chain.insert(0, (search_searxng, {"timeout": 2.5}))
    for fn, kw in search_chain:
        try:
            hits = fn(q, max_results=5, **kw)
        except Exception:
            hits = []
        if hits:
            break
    if hits:
        blob = "\n".join(f"- {h['title']}: {h['snippet']}" for h in hits[:5] if h.get("snippet"))
        if len(blob) < 160 and hits[0].get("url"):     # thin snippets: read the top article too
            try:
                deep = fetch_article_text(hits[0]["url"], max_chars=2000)
                if deep:
                    blob = f"{blob}\n\nArticle excerpt:\n{deep}"
            except Exception:
                pass
        if blob.strip():
            return {"results": blob, "source": hits[0].get("engine") or "search API"}
    ans = web_summary.fetch_summary(q)                 # DuckDuckGo Instant Answer / Wikipedia
    if ans:
        return {"answer": ans, "source": "instant answer"}
    return {}


def smart_search(query: str, summarize_fn=None) -> str:
    """Execute a search using the smart router (Tier 0 -> Tier 1 -> Tier 2 fallback)."""
    import web_summary

    q = (query or "").strip()
    if not q:
        return ""
    cache_key = q.lower()
    cached = _SEARCH_CACHE.get(cache_key)
    if cached and (time.monotonic() - cached[0]) < _CACHE_TTL_S:
        return cached[1]
    if not web_summary._is_online():
        return "You appear to be offline right now."

    decision = decide_route(q, intent="search")
    print(f"[web_router] {q!r} -> {decision.tier} ({decision.reason})", flush=True)

    # Tier 0: Direct live feeds (weather / news RSS / explicit wikipedia)
    if decision.tier == "direct_api":
        ans = web_summary.fetch_summary(q)
        if ans:
            return ans

    # Tier 1: SearXNG (Linux) -> ddgs -> DDG HTML Lite -> Wikipedia
    hits: list[dict] = []
    chain = [search_ddgs, search_ddg_html_lite, search_wikipedia_api]
    if sys.platform.startswith("linux"):
        chain.insert(0, search_searxng)
    for fn in chain:
        try:
            hits = fn(q, max_results=5)
        except Exception:
            hits = []
        if hits:
            break

    if hits:
        # Check if snippets are rich enough; if thin (<160 chars) & we have a top URL, deep-fetch!
        snippet_blob = "\n".join(
            f"- {h['title']}: {h['snippet']}" for h in hits[:4] if h.get("snippet")
        )
        if len(snippet_blob) < 160 and hits[0].get("url"):
            try:
                deep = fetch_article_text(hits[0]["url"], max_chars=2000)
                if deep:
                    snippet_blob = f"{snippet_blob}\n\nArticle excerpt:\n{deep}"
            except Exception:
                pass

        if summarize_fn and snippet_blob:
            try:
                ans = summarize_fn(
                    f"User question: {q}\n\nLive web search results:\n{snippet_blob[:2600]}",
                    "browser_answer",
                )
                if ans:
                    _SEARCH_CACHE[cache_key] = (time.monotonic(), ans)
                    return ans
            except Exception:
                pass
        first_snip = next((h["snippet"] for h in hits if h.get("snippet")), "")
        if first_snip:
            ans_c = web_summary._clean_for_speech(first_snip, max_sentences=2)
            _SEARCH_CACHE[cache_key] = (time.monotonic(), ans_c)
            return ans_c

    # Fallback: Instant Answer API
    ans = web_summary.fetch_summary(q)
    if ans:
        return ans

    # Tier 2 final fallback: Hub browser
    return web_summary._browser_fallback_search(q, summarize_fn=summarize_fn)


def smart_browse(query_or_url: str, summarize_fn=None) -> dict:
    """Smart page open/read across trafilatura, Hub browser, and Chrome CDP."""
    q = (query_or_url or "").strip()
    decision = decide_route(q, intent="browse")
    print(f"[web_router] browse {q!r} -> {decision.tier} ({decision.reason})", flush=True)

    if decision.tier == "chrome_cdp":
        import chrome_cdp
        res = chrome_cdp.cdp_open(q, ensure_launch=True)
        if res.get("ok"):
            return res

    if decision.tier == "trafilatura":
        try:
            txt = fetch_article_text(q, max_chars=4000)
            if len(txt) >= 180:
                return {"ok": True, "url": q, "title": q, "text": txt, "via": "trafilatura"}
        except Exception:
            pass

    import browser_client
    res = browser_client.open_url(q)
    if res and res.get("ok"):
        res["via"] = "hub_browser"
    return res or {"ok": False, "error": "Could not load page."}
