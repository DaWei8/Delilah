"""Playwright-over-CDP controller for Delilah's Chrome browser automation.

Connects to an existing Chrome/Chromium instance launched with
`--remote-debugging-port=9222` (no duplicate browser process, preserves real
logged-in sessions/cookies), and uses Accessibility Tree locators for reliable
clicking, typing, scrolling, and reading.
"""
from __future__ import annotations

import paths
import json
import os
import subprocess
import time
import urllib.parse
import urllib.request
from contextlib import contextmanager

import config

DEFAULT_CDP_URL = getattr(config, "CHROME_CDP_URL", "http://127.0.0.1:9222")


def _cdp_url() -> str:
    return getattr(config, "CHROME_CDP_URL", DEFAULT_CDP_URL).rstrip("/")


_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def is_cdp_available(cdp_url: str | None = None, timeout: float = 0.35) -> bool:
    """Fast probe checking if Chrome remote debugging is listening."""
    base = (cdp_url or _cdp_url()).rstrip("/")
    try:
        req = urllib.request.Request(f"{base}/json/version", method="GET")
        with _LOCAL_OPENER.open(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            return bool(data.get("webSocketDebuggerUrl"))
    except Exception:
        return False


def launch_chrome_cdp(url: str | None = None, port: int = 9222) -> bool:
    """Launch Google Chrome with remote debugging enabled if not already listening."""
    base = f"http://127.0.0.1:{port}"
    if is_cdp_available(base):
        return True
    profile_dir = str(paths.data("chrome-cdp"))
    os.makedirs(profile_dir, exist_ok=True)
    cmd = [
        "google-chrome",
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    if url:
        cmd.append(url)
    try:
        subprocess.Popen(
            cmd,
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        return False
    for _ in range(20):
        if is_cdp_available(base, timeout=0.25):
            return True
        time.sleep(0.2)
    return False


@contextmanager
def _active_page(cdp_url: str | None = None):
    """Yield `(playwright, browser, page)` connected over CDP without closing the user's browser."""
    from playwright.sync_api import sync_playwright

    base = (cdp_url or _cdp_url()).rstrip("/")
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(base, timeout=3500)
        contexts = browser.contexts
        if not contexts:
            ctx = browser.new_context()
        else:
            ctx = contexts[0]
        pages = [pg for pg in ctx.pages if not pg.is_closed()]
        page = pages[-1] if pages else ctx.new_page()
        yield page


def _normalize_url(query_or_url: str) -> str:
    s = (query_or_url or "").strip()
    if not s:
        return "https://www.google.com"
    if s.startswith(("http://", "https://")):
        return s
    if "." in s and " " not in s:
        return "https://" + s
    return config.SEARCH_URL.format(urllib.parse.quote_plus(s))


def cdp_open(query_or_url: str, ensure_launch: bool = False) -> dict:
    """Open or navigate a Chrome tab via CDP and return title, url, and readable text."""
    if not is_cdp_available():
        if not ensure_launch or not launch_chrome_cdp():
            return {"ok": False, "error": "Chrome CDP is not running on port 9222."}
    url = _normalize_url(query_or_url)
    try:
        with _active_page() as page:
            page.goto(url, wait_until="domcontentloaded", timeout=12000)
            try:
                page.wait_for_load_state("networkidle", timeout=2500)
            except Exception:
                pass
            title = page.title() or url
            text = page.evaluate("() => (document.body && document.body.innerText) ? document.body.innerText : ''")
            return {"ok": True, "url": page.url, "title": title, "text": (text or "")[:12000]}
    except Exception as e:
        return {"ok": False, "error": f"Chrome CDP open failed: {e}"}


def cdp_read() -> dict:
    """Read title, url, and text from the currently active Chrome CDP tab."""
    if not is_cdp_available():
        return {"ok": False, "error": "Chrome CDP is not running on port 9222."}
    try:
        with _active_page() as page:
            title = page.title() or page.url
            text = page.evaluate("() => (document.body && document.body.innerText) ? document.body.innerText : ''")
            return {"ok": True, "url": page.url, "title": title, "text": (text or "")[:12000]}
    except Exception as e:
        return {"ok": False, "error": f"Chrome CDP read failed: {e}"}


def cdp_click(target: str) -> dict:
    """Click a button, link, tab, or text target using Playwright AXTree locators."""
    if not is_cdp_available():
        return {"ok": False, "error": "Chrome CDP is not running on port 9222."}
    t = (target or "").strip()
    if not t:
        return {"ok": False, "error": "No target specified."}
    try:
        with _active_page() as page:
            candidates = [
                page.get_by_role("button", name=t),
                page.get_by_role("link", name=t),
                page.get_by_role("tab", name=t),
                page.get_by_role("menuitem", name=t),
                page.get_by_label(t),
                page.get_by_text(t, exact=False),
            ]
            for loc in candidates:
                try:
                    if loc.count() > 0:
                        first = loc.first
                        first.scroll_into_view_if_needed(timeout=1500)
                        first.click(timeout=2500)
                        return {"ok": True, "clicked": t, "url": page.url}
                except Exception:
                    continue
            return {"ok": False, "error": f"Couldn't find '{t}' on the active Chrome page."}
    except Exception as e:
        return {"ok": False, "error": f"Chrome CDP click failed: {e}"}


def cdp_type(target: str, text: str, submit: bool = False) -> dict:
    """Type text into an input/textbox matching `target` (or currently focused element)."""
    if not is_cdp_available():
        return {"ok": False, "error": "Chrome CDP is not running on port 9222."}
    t = (target or "").strip()
    val = text or ""
    try:
        with _active_page() as page:
            loc = None
            if t:
                for cand in (
                    page.get_by_label(t),
                    page.get_by_placeholder(t),
                    page.get_by_role("textbox", name=t),
                    page.get_by_role("searchbox", name=t),
                ):
                    try:
                        if cand.count() > 0:
                            loc = cand.first
                            break
                    except Exception:
                        continue
            if loc is not None:
                loc.scroll_into_view_if_needed(timeout=1500)
                loc.click(timeout=2000)
                loc.fill(val, timeout=2500)
            else:
                page.keyboard.type(val, delay=10)
            if submit:
                page.keyboard.press("Enter")
            return {"ok": True, "typed": val, "target": t or "focused"}
    except Exception as e:
        return {"ok": False, "error": f"Chrome CDP type failed: {e}"}


def cdp_scroll(direction: str = "down") -> dict:
    """Scroll the active Chrome CDP tab up or down."""
    if not is_cdp_available():
        return {"ok": False, "error": "Chrome CDP is not running on port 9222."}
    dy = -550 if "up" in (direction or "").lower() else 550
    try:
        with _active_page() as page:
            page.mouse.wheel(0, dy)
            return {"ok": True, "direction": "up" if dy < 0 else "down"}
    except Exception as e:
        return {"ok": False, "error": f"Chrome CDP scroll failed: {e}"}
