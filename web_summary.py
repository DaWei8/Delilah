"""Fetch short, clean web summaries for spoken answers (no scraping/CAPTCHA)."""
import json
import re
import socket
import threading
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

UA = {"User-Agent": "DelilahVoiceAssistant/1.0"}

NEWS_RE = re.compile(
    r"\b(?:news|headlines?|breaking|top stories|current events|what(?:'s| is) happening)\b",
    re.I,
)
TIMELY_RE = re.compile(
    r"\b(?:latest|news|headlines?|breaking|today|tonight|yesterday|this week|recent|"
    r"current|live|score|scores|price|stock|exchange rate|weather|202[5-9])\b",
    re.I,
)


def _extract_news_topic(query: str) -> str:
    t = re.sub(
        r"\b(?:what(?:'s| is| are)?|tell me|give me|show me|get|the|some|latest|top|today(?:'s)?|"
        r"breaking|recent|current|news|headlines?|stories|updates?|about|on|for|in)\b",
        " ",
        query,
        flags=re.I,
    )
    return re.sub(r"\s+", " ", t).strip(" ?.!,")


def news_url(query: str) -> str:
    topic = _extract_news_topic(query)
    if topic:
        return f"https://news.google.com/search?q={urllib.parse.quote_plus(topic)}&hl=en&gl=NG&ceid=NG:en"
    return "https://news.google.com/?hl=en-NG&gl=NG&ceid=NG:en"


def fetch_news(query: str, limit: int = 3) -> str:
    """Fetch live headlines from Google News RSS (no API key, always fresh)."""
    topic = _extract_news_topic(query)
    if topic:
        rss_url = f"https://news.google.com/rss/search?q={urllib.parse.quote_plus(topic)}&hl=en&gl=NG&ceid=NG:en"
    else:
        rss_url = "https://news.google.com/rss?hl=en-NG&gl=NG&ceid=NG:en"
    try:
        req = urllib.request.Request(rss_url, headers={"User-Agent": "Mozilla/5.0 Delilah/1.0"})
        with urllib.request.urlopen(req, timeout=5) as r:
            xml_data = r.read()
        root = ET.fromstring(xml_data)
        items = []
        for it in root.findall(".//item")[:limit]:
            title = (it.findtext("title") or "").strip()
            if title:
                # Google News titles are "Headline - Publisher"; keep it clean for speech
                title = re.sub(r"\s+-\s+[^-]+$", "", title).strip()
                items.append(title)
        if items:
            prefix = f"Latest {topic} news: " if topic else "Here are the latest headlines: "
            return prefix + " ".join(f"{i + 1}. {h}." for i, h in enumerate(items))
    except Exception:
        pass
    return ""


def _get_json(url: str, timeout: int = 5):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", errors="ignore"))


def _clean_for_speech(text: str, max_sentences: int = 2) -> str:
    text = re.sub(r"\([^)]*\)", "", text)      # drop parenthetical IPA / dates
    text = re.sub(r"\[[^\]]*\]", "", text)     # drop [1] citations
    text = re.sub(r"\s+", " ", text).strip()
    sents = re.split(r"(?<=[.!?])\s+", text)
    out = " ".join(sents[:max_sentences]).strip()
    if len(out) > 280:
        out = out[:277].rsplit(" ", 1)[0] + "."
    return out


def _is_online(timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection(("1.1.1.1", 53), timeout=timeout):
            return True
    except OSError:
        return False


def fetch_summary(query: str) -> str:
    """Return a concise 1-2 sentence factual summary for query, or ''."""
    q = query.strip()
    if not q:
        return ""
    if not _is_online():
        return "You appear to be offline right now."

    # 1) Weather shortcut via wttr.in
    m = re.search(r"\bweather(?:\s+in|\s+for|\s+at)?\s+([a-zA-Z\s,.-]+)", q, re.I)
    if m:
        loc = m.group(1).strip().rstrip("?.!")
        if loc:
            try:
                url = f"https://wttr.in/{urllib.parse.quote(loc)}?format=%l:+%C,+%t,+humidity+%h"
                req = urllib.request.Request(url, headers=UA)
                with urllib.request.urlopen(req, timeout=4) as r:
                    txt = r.read().decode("utf-8", errors="ignore").strip()
                if txt and "Unknown location" not in txt:
                    return f"Current weather in {txt}."
            except Exception:
                pass

    # 1b) Live news headlines via Google News RSS (never hit Wikipedia for news!)
    if NEWS_RE.search(q):
        news = fetch_news(q, limit=3)
        if news:
            return news
        return ""

    # 2) DuckDuckGo Instant Answer API
    try:
        u = (
            "https://api.duckduckgo.com/?q="
            + urllib.parse.quote_plus(q)
            + "&format=json&no_html=1&skip_disambig=1"
        )
        d = _get_json(u)
        txt = d.get("Answer") or d.get("AbstractText") or d.get("Definition") or ""
        if txt:
            return _clean_for_speech(txt)
    except Exception:
        pass

    # 3) Wikipedia ONLY if explicitly requested (never turn "what" or "latest news" into albums/movies!)
    if "wikipedia" in q.lower():
        try:
            u = (
                "https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch="
                + urllib.parse.quote_plus(re.sub(r"\bwikipedia\b", "", q, flags=re.I).strip() or q)
                + "&format=json&srlimit=1"
            )
            hits = _get_json(u).get("query", {}).get("search", [])
            if hits:
                title = hits[0]["title"].replace(" ", "_")
                u2 = "https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title)
                ext = _get_json(u2).get("extract", "")
                if ext:
                    return _clean_for_speech(ext)
        except Exception:
            pass

    return ""


def _clean_browser_text(txt: str) -> str:
    s = re.sub(r"\[Highlight (?:start|end)\]", " ", txt or "", flags=re.I)
    s = re.sub(
        r"^(?:Accessibility links|Skip to main content|Accessibility help|Accessibility feedback|"
        r"Filters and topics|AllImagesVideosForumsShort videosNewsMoreTools|Sign in|"
        r"BackAI Mode conversation|Back AI Mode conversation|\s)+",
        " ",
        s,
        flags=re.I,
    )
    s = re.sub(r"You said:.*?(?:AI Mode reply for\s+\S+(?:\s+\S+){0,8}|AI Overview)", " ", s, flags=re.I)
    s = re.sub(r"An AI Overview is not available for this search.*?(?:Loading…|Try again later\.)", " ", s, flags=re.I)
    s = re.sub(r"\bAI Overview\b(?:AI Mode reply for [^.]+)?", " ", s, flags=re.I)
    s = re.sub(r"Thinking\s*Searching\s*Thinking a little longer\s*", " ", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip()


def _browser_fallback_search(query: str, summarize_fn=None) -> str:
    """Fallback browser search in Delilah's built-in browser when JSON search fails."""
    q = query.strip()
    if not q:
        return ""
    if not _is_online():
        return "You appear to be offline right now."

    import browser_client

    # 1) Live news -> open Google News in Delilah's browser + read live RSS headlines
    if NEWS_RE.search(q):
        url = news_url(q)
        news = fetch_news(q, limit=3)
        if news:
            threading.Thread(target=lambda: browser_client.open_url(url), daemon=True).start()
            return news
        res = browser_client.open_url(url)
        clean_txt = _clean_browser_text(res.get("text", "") if res and res.get("ok") else "")
        if clean_txt and summarize_fn:
            ans = summarize_fn(
                f"User question: {q}\n\nSearch page content:\n{clean_txt[:2400]}",
                "browser_answer",
            )
            if ans:
                return ans
        return _clean_for_speech(clean_txt) if clean_txt else f"I opened the news page for {q} in Delilah's browser."

    # 2) Explicit Wikipedia query
    if "wikipedia" in q.lower():
        threading.Thread(target=lambda: browser_client.open_url(q), daemon=True).start()
        ans = fetch_summary(q)
        if ans:
            return ans

    # 3) Load in Delilah's built-in browser
    res = browser_client.open_url(q)
    clean_txt = _clean_browser_text(res.get("text", "") if res and res.get("ok") else "")
    if clean_txt:
        if summarize_fn:
            try:
                ans = summarize_fn(
                    f"User question: {q}\n\nSearch page content:\n{clean_txt[:2400]}",
                    "browser_answer",
                )
                if ans:
                    return ans
            except Exception:
                pass
        return _clean_for_speech(clean_txt, max_sentences=2)

    # 4) Fallback if built-in browser page text couldn't be read
    ans = fetch_summary(q)
    return ans or f"I opened a search for {q} in Delilah's browser."


def search_in_browser(query: str, summarize_fn=None) -> str:
    """Smart search: fast JSON (SearXNG -> ddgs -> trafilatura) first, browser fallback."""
    import web_router
    return web_router.smart_search(query, summarize_fn=summarize_fn)


if __name__ == "__main__":
    import sys
    for q in sys.argv[1:] or ["Mount Kilimanjaro height", "weather in Lagos", "Python programming language"]:
        print(q, "->", fetch_summary(q))
