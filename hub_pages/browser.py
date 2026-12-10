"""Delilah Hub: BrowserPage."""
import paths
import json
import time
from pathlib import Path

from PyQt6.QtCore import QTimer, QUrl
from PyQt6.QtWidgets import QHBoxLayout, QLineEdit, QVBoxLayout

import config
from ui_kit import EmptyState

from hub_pages.common import Page, button, label


# ---------------------------------------------------------------------- In-App Browser
class BrowserPage(Page):
    title = "Browser"
    subtitle = "Delilah's built-in browser. She can open URLs, read full rendered pages, and click links."

    def __init__(self):
        super().__init__()
        self._web = None
        self._pending_load_cbs = []
        bar = QHBoxLayout()
        self.url_in = QLineEdit()
        self.url_in.setPlaceholderText("Enter URL or Google search query…")
        self.url_in.returnPressed.connect(self._go)
        self.status_lbl = label("", "dim")
        bar.addWidget(button("", cb=lambda: self._web and self._web.back(), ico="back"))
        bar.addWidget(button("", cb=lambda: self._web and self._web.forward(), ico="forward"))
        bar.addWidget(button("", cb=lambda: self._web and self._web.reload(), ico="refresh"))
        bar.addWidget(self.url_in, 1)
        bar.addWidget(button("Go", "primary", self._go))
        bar.addWidget(button("Read aloud", cb=self._read_aloud, ico="speak"))
        self.body.addLayout(bar)
        self.body.addWidget(self.status_lbl)

        # the web engine starts only when needed (this tab opened, or Delilah asks), and unloads when idle
        self._holder = QVBoxLayout()
        self.body.addLayout(self._holder, 1)
        self._placeholder = EmptyState("browser", "Browser is asleep",
                                       "It starts when you open a page or Delilah needs it, and sleeps again "
                                       "after a few idle minutes to save memory.")
        self._holder.addWidget(self._placeholder)
        self._profile = None
        self._cookies: set[tuple[str, str, str]] = set()
        self._last_used = time.time()
        self._idle = QTimer(self)
        self._idle.setInterval(60_000)
        self._idle.timeout.connect(self._maybe_sleep)
        self._idle.start()

    IDLE_SLEEP_SEC = 5 * 60
    BLOCKED_HOSTS = ("doubleclick.net", "googlesyndication.com", "googleadservices.com", "google-analytics.com",
                     "googletagservices.com", "adservice.google.com", "scorecardresearch.com", "taboola.com",
                     "outbrain.com", "criteo.com", "criteo.net", "adnxs.com", "amazon-adsystem.com", "hotjar.com",
                     "moatads.com", "quantserve.com", "rubiconproject.com", "pubmatic.com", "openx.net")

    def _ensure_profile(self) -> bool:
        if self._profile is not None:
            return True
        try:
            from PyQt6.QtWebEngineCore import QWebEngineProfile, QWebEngineUrlRequestInterceptor

            class _Blocker(QWebEngineUrlRequestInterceptor):
                def __init__(self, hosts, parent=None):
                    super().__init__(parent)
                    self.hosts = hosts

                def interceptRequest(self, info):
                    host = info.requestUrl().host()
                    if any(host == h or host.endswith("." + h) for h in self.hosts):
                        info.block(True)

            prof_dir = paths.data("webprofile")
            prof_dir.mkdir(parents=True, exist_ok=True)
            self._profile = QWebEngineProfile("delilah", self)
            self._profile.setPersistentStoragePath(str(prof_dir))
            self._profile.setCachePath(str(prof_dir / "cache"))
            self._profile.setHttpCacheMaximumSize(64 * 1024 * 1024)
            self._profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
            self._profile.setHttpUserAgent(
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            )
            self._blocker = _Blocker(self.BLOCKED_HOSTS, self)
            self._profile.setUrlRequestInterceptor(self._blocker)
            st = self._profile.settings()
            from PyQt6.QtWebEngineCore import QWebEngineSettings as WS
            st.setAttribute(WS.WebAttribute.PluginsEnabled, False)
            st.setAttribute(WS.WebAttribute.PlaybackRequiresUserGesture, True)
            st.setAttribute(WS.WebAttribute.PdfViewerEnabled, True)
            # sign-in detection for Hub → Apps
            store_ = self._profile.cookieStore()
            store_.cookieAdded.connect(self._cookie_added)
            store_.cookieRemoved.connect(self._cookie_removed)
            self._cookie_tmr = QTimer(self)
            self._cookie_tmr.setSingleShot(True)
            self._cookie_tmr.setInterval(800)
            self._cookie_tmr.timeout.connect(self._save_signins)
            store_.loadAllCookies()
            return True
        except Exception as e:
            self.status_lbl.setText(f"Browser unavailable: {e}")
            return False

    def _cookie_added(self, c):
        self._cookies.add((c.domain(), bytes(c.name()).decode(errors="ignore"), bytes(c.value()).decode(errors="ignore")))
        self._cookie_tmr.start()

    def _cookie_removed(self, c):
        n = bytes(c.name()).decode(errors="ignore")
        self._cookies = {x for x in self._cookies if not (x[0] == c.domain() and x[1] == n)}
        self._cookie_tmr.start()

    def _save_signins(self):
        import connected_apps
        states = connected_apps.detect_signed_in(self._cookies)
        connected_apps.save_status(states)
        win = self.window()
        ap = getattr(win, "pages", {}).get("connections") if hasattr(win, "pages") else None
        if ap is not None:
            ap.refresh()

    def _ensure_web(self) -> bool:
        self._last_used = time.time()
        if self._web is not None:
            try:
                from PyQt6.QtWebEngineCore import QWebEnginePage
                if self._web.page().lifecycleState() != QWebEnginePage.LifecycleState.Active:
                    self._web.page().setLifecycleState(QWebEnginePage.LifecycleState.Active)
            except Exception:
                pass
            return True
        if not self._ensure_profile():
            return False
        try:
            from PyQt6.QtWebEngineCore import QWebEnginePage
            from PyQt6.QtWebEngineWidgets import QWebEngineView
            self._web = QWebEngineView()
            self._web.setPage(QWebEnginePage(self._profile, self._web))
            self._web.setMinimumHeight(520)
            self._web.urlChanged.connect(lambda u: self.url_in.setText(u.toString()))
            self._web.loadStarted.connect(lambda: self.status_lbl.setText("Loading…"))
            self._web.loadFinished.connect(self._on_loaded)
            self._placeholder.hide()
            self._holder.addWidget(self._web, 1)
            return True
        except Exception as e:
            self._web = None
            self.status_lbl.setText(f"Browser unavailable: {e}")
            return False

    def _maybe_sleep(self):
        """Unload the page's renderer after a few idle minutes while the tab isn't on screen."""
        if self._web is None or self.isVisible() or time.time() - self._last_used < self.IDLE_SLEEP_SEC:
            return
        try:
            from PyQt6.QtWebEngineCore import QWebEnginePage
            pg = self._web.page()
            if pg.lifecycleState() == QWebEnginePage.LifecycleState.Active:
                pg.setLifecycleState(QWebEnginePage.LifecycleState.Frozen)
            if pg.recommendedState() == QWebEnginePage.LifecycleState.Discarded or \
                    pg.lifecycleState() == QWebEnginePage.LifecycleState.Frozen:
                pg.setLifecycleState(QWebEnginePage.LifecycleState.Discarded)
            self.status_lbl.setText("Asleep to save memory; it wakes when you use it.")
        except Exception:
            pass

    def showEvent(self, e):
        super().showEvent(e)
        if self._ensure_web() and self._web.url().isEmpty():
            self.status_lbl.setText("Type an address or a search above.")

    def open_login(self, url: str):
        """Hub → Apps → Sign in: open the app's sign-in page here."""
        if self._ensure_web():
            self._web.setUrl(QUrl(url))

    def _on_loaded(self, ok: bool):
        title = self._web.title() if self._web else ""
        self.status_lbl.setText(f"{title}" if ok else "Page load finished with warnings.")
        cbs = list(self._pending_load_cbs)
        self._pending_load_cbs.clear()
        for cb in cbs:
            cb(ok)

    def _go(self):
        if not self._ensure_web():
            return
        s = self.url_in.text().strip()
        if not s:
            return
        if not s.startswith(("http://", "https://")):
            s = ("https://" + s) if ("." in s and " " not in s) else config.SEARCH_URL.format(s.replace(" ", "+"))
        self._web.setUrl(QUrl(s))

    def _read_aloud(self):
        def _got(res):
            txt = (res.get("text") or "").strip()
            if txt:
                import voice
                voice.speak_async(txt[:320])
        self.extract_page(_got)

    def extract_page(self, cb):
        if not self._ensure_web():
            cb({"ok": False, "error": "WebEngine unavailable"})
            return
        js = """
        (() => {
            const isGoogleSearch = location.hostname.includes('google.') && location.pathname === '/search';
            let root = (isGoogleSearch && document.querySelector('#rcnt'))
                || document.querySelector('main, [role="main"], article, #search')
                || document.body;
            let clone = root ? root.cloneNode(true) : null;
            if (clone) {
                for (const sel of ['script','style','noscript','nav','header','footer','[role="navigation"]','[aria-hidden="true"]']) {
                    clone.querySelectorAll(sel).forEach(el => el.remove());
                }
            }
            const raw = (clone ? clone.innerText : (document.body ? document.body.innerText : ''))
                .replace(/\\s+/g, ' ').trim();
            return {
                title: document.title || '',
                url: location.href || '',
                text: raw.slice(0, 6500)
            };
        })()
        """
        self._web.page().runJavaScript(js, lambda res: cb({"ok": True, **(res if isinstance(res, dict) else {"text": str(res)})}))

    def open_url_and_extract(self, url: str, cb):
        if not self._ensure_web():
            cb({"ok": False, "error": "WebEngine unavailable"})
            return
        done = {"fired": False}

        def _extract_ready(res):
            txt = (res.get("text") or "") if isinstance(res, dict) else ""
            if ("Thinking" in txt[:220] or "Loading…" in txt[:220]) and not done.get("retried"):
                done["retried"] = True
                QTimer.singleShot(1200, lambda: self.extract_page(cb))
            else:
                cb(res)

        def finish():
            if not done["fired"]:
                done["fired"] = True
                QTimer.singleShot(1100, lambda: self.extract_page(_extract_ready))

        self._pending_load_cbs.append(lambda _ok: finish())
        QTimer.singleShot(8500, finish)
        self._web.setUrl(QUrl(url))

    def click_element(self, target_text: str, cb):
        if not self._ensure_web():
            cb({"ok": False, "error": "WebEngine unavailable"})
            return
        q = json.dumps(target_text.strip().lower())
        js = f"""
        (() => {{
            const q = {q};
            const els = Array.from(document.querySelectorAll('a,button,input,[role="button"],[role="link"]'));
            let best = null, bestScore = 0;
            for (const el of els) {{
                const rect = el.getBoundingClientRect();
                if (rect.width < 4 || rect.height < 4) continue;
                const txt = (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().toLowerCase();
                if (!txt) continue;
                let s = txt === q ? 100 : (txt.includes(q) ? 80 : (q.includes(txt) && txt.length > 2 ? 70 : 0));
                if (s > bestScore) {{ bestScore = s; best = el; }}
            }}
            if (!best) return {{ok: false, error: 'Element not found'}};
            best.scrollIntoView({{block: 'center'}});
            best.click();
            return {{ok: true, clicked: (best.innerText || best.value || best.getAttribute('aria-label') || '').trim().slice(0, 80)}};
        }})()
        """
        self._web.page().runJavaScript(js, lambda res: cb(res if isinstance(res, dict) else {"ok": False}))

    def scroll_page(self, direction: str, cb):
        if not self._ensure_web():
            cb({"ok": False, "error": "WebEngine unavailable"})
            return
        dy = -550 if direction == "up" else 550
        self._web.page().runJavaScript(f"window.scrollBy({{top: {dy}, behavior: 'smooth'}}); true;",
                                       lambda _: cb({"ok": True, "direction": direction}))

    def eval_js(self, code: str, cb):
        if not self._ensure_web():
            cb({"ok": False, "error": "WebEngine unavailable"})
            return
        self._web.page().runJavaScript(
            code,
            lambda res: cb(res if isinstance(res, dict) else {"ok": True, "result": res}),
        )

    def wa_draft(self, contact: str, message: str, cb):
        """Open WhatsApp Web, find contact, and draft message in the compose box without sending."""
        if not self._ensure_web():
            cb({"ok": False, "error": "WebEngine unavailable"})
            return
        c_js = json.dumps(contact.strip())
        m_js = json.dumps(message.strip())

        def _step3_type(matched_name: str):
            js3 = f"""
            (() => {{
                const box = document.querySelector('footer div[contenteditable="true"]')
                    || document.querySelector('div[contenteditable="true"][data-tab="10"]');
                if (!box) return {{ok: false, error: 'Could not find the WhatsApp message box.'}};
                box.focus();
                document.execCommand('selectAll', false, null);
                document.execCommand('delete', false, null);
                document.execCommand('insertText', false, {m_js});
                return {{ok: true, contact: {json.dumps(matched_name)}, drafted: true}};
            }})()
            """
            self._web.page().runJavaScript(js3, lambda r: cb(r if isinstance(r, dict) else {"ok": False, "error": "Draft failed"}))

        def _step2_pick():
            js2 = f"""
            (() => {{
                const q = {c_js}.toLowerCase();
                const spans = Array.from(document.querySelectorAll('#pane-side span[title]'));
                let best = null, bestScore = 0;
                for (const sp of spans) {{
                    const t = (sp.getAttribute('title') || '').trim();
                    const low = t.toLowerCase();
                    if (!low) continue;
                    const s = low === q ? 100 : (low.startsWith(q) ? 90 : (low.includes(q) ? 80 : 0));
                    if (s > bestScore) {{ bestScore = s; best = sp; }}
                }}
                if (!best) return {{ok: false, error: 'Could not find a WhatsApp chat matching ' + {c_js}}};
                const row = best.closest('[role="listitem"]') || best.closest('[role="row"]') || best;
                for (const ev of ['mousedown', 'mouseup', 'click']) {{
                    row.dispatchEvent(new MouseEvent(ev, {{bubbles: true, cancelable: true}}));
                }}
                return {{ok: true, matched: best.getAttribute('title') || {c_js}}};
            }})()
            """

            def _after_pick(r):
                if not isinstance(r, dict) or not r.get("ok"):
                    cb(r if isinstance(r, dict) else {"ok": False, "error": "Contact not found"})
                    return
                QTimer.singleShot(700, lambda: _step3_type(r.get("matched", contact)))

            self._web.page().runJavaScript(js2, _after_pick)

        def _step1_search():
            js1 = f"""
            (() => {{
                const txt = (document.body ? document.body.innerText : '').toLowerCase();
                if (txt.includes('scan') && txt.includes('qr') || txt.includes('link with phone number')) {{
                    return {{ok: false, needs_login: true, error: 'Please scan the WhatsApp QR code in Delilah Hub Browser first.'}};
                }}
                const sb = document.querySelector('div[contenteditable="true"][data-tab="3"]')
                    || document.querySelector('[data-testid="chat-list-search"]')
                    || document.querySelector('div[role="textbox"][aria-label*="Search"]')
                    || document.querySelector('div[contenteditable="true"][title*="Search"]');
                if (!sb) return {{ok: false, error: 'WhatsApp Web is still loading. Try again in a few seconds.'}};
                sb.focus();
                document.execCommand('selectAll', false, null);
                document.execCommand('delete', false, null);
                document.execCommand('insertText', false, {c_js});
                return {{ok: true}};
            }})()
            """

            def _after_search(r):
                if not isinstance(r, dict) or not r.get("ok"):
                    cb(r if isinstance(r, dict) else {"ok": False, "error": "WhatsApp search failed"})
                    return
                QTimer.singleShot(1000, _step2_pick)

            self._web.page().runJavaScript(js1, _after_search)

        cur_url = self._web.url().toString()
        if "web.whatsapp.com" in cur_url:
            QTimer.singleShot(250, _step1_search)
        else:
            done = {"fired": False}

            def _loaded(_ok=True):
                if not done["fired"]:
                    done["fired"] = True
                    QTimer.singleShot(2200, _step1_search)

            self._pending_load_cbs.append(_loaded)
            QTimer.singleShot(7500, _loaded)
            self._web.setUrl(QUrl("https://web.whatsapp.com"))

    def wa_send(self, cb):
        """Click the WhatsApp Web Send button for the currently drafted message."""
        if not self._ensure_web():
            cb({"ok": False, "error": "WebEngine unavailable"})
            return
        js = """
        (() => {
            const btn = document.querySelector('button[aria-label="Send"]')
                || document.querySelector('[data-testid="compose-btn-send"]')
                || (document.querySelector('span[data-icon="send"]') && document.querySelector('span[data-icon="send"]').closest('button'));
            if (!btn) return {ok: false, error: 'Send button not found — is a message drafted?'};
            btn.click();
            return {ok: true, sent: true};
        })()
        """
        self._web.page().runJavaScript(js, lambda r: cb(r if isinstance(r, dict) else {"ok": False, "error": "Send failed"}))
