"""Apps Delilah can use through her built-in browser (Hub → Apps).

The user signs in once inside Delilah's browser; the login stays in its own profile
(~/.local/share/delilah/webprofile), separate from Chrome/Firefox. Delilah then:
  - reads: opens the app's inbox/notifications page and summarizes what's on screen
  - posts: drafts the text, fills it in where the site allows (or puts it on the clipboard), and
    opens the compose page. The user presses Post. Delilah never posts or sends by herself here.

Sign-in state is detected from the browser's cookies by the Hub and saved to STATUS_FILE, so the
voice assistant can tell "you're not signed in" without opening anything.
"""
from __future__ import annotations

import paths
import json
import time
import urllib.parse
from pathlib import Path

STATUS_FILE = paths.data("connected_apps.json")


def _q(t: str) -> str:
    return urllib.parse.quote(t, safe="")


# key, name, icon (mdi6), login url, inbox url, compose url (with {text} if it can be prefilled),
# sign-in cookies [(domain suffix, cookie name, required value or None)], what Delilah can do
APPS = [
    dict(key="gmail", name="Gmail", icon="mdi6.gmail", color="#ea4335",
         login="https://accounts.google.com/ServiceLogin?service=mail&continue=https://mail.google.com/mail/",
         inbox="https://mail.google.com/mail/feed/atom", compose="https://mail.google.com/mail/?view=cm&fs=1&body={text}",
         cookies=[("google.com", "SID", None), ("google.com", "__Secure-1PSID", None)],
         can="Reads your unread email, saves drafts for you to send. Uses your Google account from Calendar"),
    dict(key="linkedin", name="LinkedIn", icon="mdi6.linkedin", color="#0a66c2",
         login="https://www.linkedin.com/login", inbox="https://www.linkedin.com/messaging/",
         compose="https://www.linkedin.com/feed/?shareActive=true&text={text}",
         cookies=[("linkedin.com", "li_at", None)], can="Reads recent messages, fills in posts for you to publish"),
    dict(key="instagram", name="Instagram", icon="mdi6.instagram", color="#e1306c",
         login="https://www.instagram.com/accounts/login/", inbox="https://www.instagram.com/direct/inbox/",
         compose="https://www.instagram.com/", cookies=[("instagram.com", "sessionid", None)],
         can="Reads recent DMs, writes captions (you add the photo and post)"),
    dict(key="facebook", name="Facebook", icon="mdi6.facebook", color="#1877f2",
         login="https://www.facebook.com/login/", inbox="https://www.facebook.com/messages/",
         compose="https://www.facebook.com/", cookies=[("facebook.com", "c_user", None)],
         can="Reads recent messages, writes posts (pasted for you to publish)"),
    dict(key="x", name="X (Twitter)", icon="mdi6.twitter", color="#111111",
         login="https://x.com/i/flow/login", inbox="https://x.com/messages",
         compose="https://x.com/intent/post?text={text}", cookies=[("x.com", "auth_token", None),
                                                                   ("twitter.com", "auth_token", None)],
         can="Reads recent messages, fills in posts for you to publish"),
    dict(key="pinterest", name="Pinterest", icon="mdi6.pinterest", color="#e60023",
         login="https://www.pinterest.com/login/", inbox="https://www.pinterest.com/notifications/",
         compose="https://www.pinterest.com/pin-creation-tool/", cookies=[("pinterest.com", "_auth", "1")],
         can="Reads notifications, writes pin descriptions (you add the image)"),
    dict(key="whatsapp", name="WhatsApp", icon="mdi6.whatsapp", color="#25d366",
         login="https://web.whatsapp.com/", inbox="https://web.whatsapp.com/", compose="https://web.whatsapp.com/",
         cookies=[], can="Reads recent chats, drafts replies you confirm"),
    dict(key="youtube", name="YouTube", icon="mdi6.youtube", color="#ff0000",
         login="https://accounts.google.com/ServiceLogin?service=youtube&continue=https://www.youtube.com/",
         inbox="https://www.youtube.com/feed/subscriptions", compose="https://studio.youtube.com/",
         cookies=[("google.com", "SID", None), ("youtube.com", "LOGIN_INFO", None)],
         can="Reads your latest subscriptions"),
]
BY_KEY = {a["key"]: a for a in APPS}
ALIASES = {"twitter": "x", "tweet": "x", "insta": "instagram", "ig": "instagram", "fb": "facebook",
           "email": "gmail", "mail": "gmail", "google mail": "gmail", "whats app": "whatsapp", "yt": "youtube",
           "linked in": "linkedin"}


def find(name: str) -> dict | None:
    n = (name or "").strip().lower()
    n = ALIASES.get(n, n)
    if n in BY_KEY:
        return BY_KEY[n]
    for a in APPS:
        if a["name"].lower().startswith(n) or n in a["name"].lower():
            return a
    for alias, key in ALIASES.items():
        if alias in n.split() or alias == n:
            return BY_KEY[key]
    return None


def detect_signed_in(cookies: set[tuple[str, str, str]]) -> dict[str, bool | None]:
    """cookies: {(domain, name, value)}. True/False per app; None when cookies can't tell (WhatsApp)."""
    out: dict[str, bool | None] = {}
    for a in APPS:
        if not a["cookies"]:
            out[a["key"]] = None
            continue
        out[a["key"]] = any(d.lstrip(".").endswith(suffix) and n == name and (want is None or v == want)
                            for (d, n, v) in cookies for (suffix, name, want) in a["cookies"])
    return out


def load_status() -> dict:
    try:
        return json.loads(STATUS_FILE.read_text())
    except Exception:
        return {}


def save_status(states: dict[str, bool | None]):
    data = load_status()
    now = time.time()
    for k, on in states.items():
        prev = data.get(k, {})
        data[k] = {"signed_in": on, "checked": now,
                   "since": prev.get("since") if prev.get("signed_in") == on and prev.get("since") else now}
    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATUS_FILE.write_text(json.dumps(data, indent=1))


def signed_in(key: str) -> bool | None:
    return load_status().get(key, {}).get("signed_in")


def compose_url(app: dict, text: str) -> tuple[str, bool]:
    """(url, prefilled). Sites without a text parameter get the plain compose page."""
    c = app["compose"]
    if "{text}" in c:
        return c.format(text=_q(text)), True
    return c, False


def parse_gmail_atom(xml: str, limit: int = 5) -> list[dict]:
    """Unread mail from Gmail's Atom feed (served to the signed-in browser)."""
    import xml.etree.ElementTree as ET
    ns = {"a": "http://purl.org/atom/ns#"}
    try:
        root = ET.fromstring(xml.strip())
    except ET.ParseError:
        return []
    out = []
    for e in root.findall("a:entry", ns)[:limit]:
        out.append({"from": (e.findtext("a:author/a:name", "", ns) or "").strip(),
                    "subject": (e.findtext("a:title", "", ns) or "").strip(),
                    "summary": (e.findtext("a:summary", "", ns) or "").strip()})
    return out
