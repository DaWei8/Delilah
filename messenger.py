"""End-to-end outbound messaging dispatch (Email/SMTP, Telegram Bot API, WhatsApp Web).

Resolves recipient email / Telegram chat ID from Delilah's Contact KB (`store.contacts`
+ `contacts_kb`) and dispatches replies after explicit voice confirmation.
"""
from __future__ import annotations

from email.message import EmailMessage
import json
import os
import re
import smtplib
import ssl
import urllib.request

import config
import store



def _default_subject() -> str:
    try:
        import persona
        n = persona.user_name()
    except Exception:
        n = ""
    return f"Message from {n}" if n else "A message for you"


def _smtp_creds() -> tuple[str, int, str, str]:
    host = (getattr(config, "SMTP_HOST", "") or os.environ.get("DELILAH_SMTP_HOST", "smtp.gmail.com")).strip()
    port = int(getattr(config, "SMTP_PORT", 465) or 465)
    user = (getattr(config, "SMTP_USER", "") or os.environ.get("DELILAH_SMTP_USER", "")).strip()
    pw = (getattr(config, "SMTP_APP_PASSWORD", "") or os.environ.get("DELILAH_SMTP_PASSWORD", "")).strip()
    return host, port, user, pw


def _telegram_token() -> str:
    return (getattr(config, "TELEGRAM_BOT_TOKEN", "") or os.environ.get("DELILAH_TELEGRAM_TOKEN", "")).strip()


def resolve_recipient(recipient: str) -> dict:
    """Resolve a name, email, or handle into {name, email, phone, telegram_id}."""
    raw = (recipient or "").strip()
    out = {"name": raw, "email": "", "phone": "", "telegram_id": ""}
    if "@" in raw and "." in raw and " " not in raw:
        out["email"] = raw
        return out
    if raw.lstrip("-").isdigit() and len(raw) >= 5:
        out["telegram_id"] = raw
        return out
    import contacts_kb
    row = contacts_kb.resolve_contact(raw)
    if row:
        prof = contacts_kb.load_profile(row)
        out["name"] = prof.get("full_name") or row.get("name") or raw
        out["email"] = (prof.get("email") or "").strip()
        out["phone"] = (prof.get("phone") or "").strip()
        extra = prof.get("extra") or {}
        handles = prof.get("social_handles") or {}
        tg = (
            extra.get("telegram_id")
            or extra.get("Telegram")
            or extra.get("telegram")
            or handles.get("telegram")
            or prof.get("alt_phone")
            or ""
        )
        out["telegram_id"] = str(tg).strip()
        out["whatsapp_handle"] = str(handles.get("whatsapp") or "").strip()
    return out


def send_email(recipient: str, subject: str, body: str) -> tuple[bool, str]:
    """Send an email via SMTP_SSL / STARTTLS using configured credentials."""
    host, port, user, pw = _smtp_creds()
    if not user or not pw:
        return False, "Email isn't configured yet — set smtp_user and smtp_app_password in config.toml."
    info = resolve_recipient(recipient)
    to_addr = info["email"]
    if not to_addr:
        return False, f"I don't have an email address saved for {recipient}."
    msg = EmailMessage()
    msg["From"] = user
    msg["To"] = to_addr
    msg["Subject"] = (subject or _default_subject()).strip()
    msg.set_content(body.strip())
    try:
        ctx = ssl.create_default_context()
        if port == 465:
            with smtplib.SMTP_SSL(host, port, context=ctx, timeout=10) as s:
                s.login(user, pw)
                s.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=10) as s:
                s.starttls(context=ctx)
                s.login(user, pw)
                s.send_message(msg)
        store.bump_contact_interaction(info["name"])
        return True, f"Sent email to {info['name']}."
    except Exception as e:
        return False, f"Email failed: {e}"


def send_telegram(recipient: str, text: str) -> tuple[bool, str]:
    """Send a Telegram message via Bot API."""
    token = _telegram_token()
    if not token:
        return False, "Telegram isn't configured yet — set telegram_bot_token in config.toml."
    info = resolve_recipient(recipient)
    chat_id = info["telegram_id"] or str(getattr(config, "TELEGRAM_DEFAULT_CHAT_ID", "") or "").strip()
    if not chat_id:
        return False, f"I don't have a Telegram ID saved for {recipient}."
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps({"chat_id": chat_id, "text": text.strip()}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            res = json.loads(r.read().decode("utf-8"))
        if res.get("ok"):
            store.bump_contact_interaction(info["name"])
            return True, f"Sent Telegram message to {info['name']}."
        return False, f"Telegram error: {res.get('description', 'unknown')}"
    except Exception as e:
        return False, f"Telegram failed: {e}"


def infer_channel(app_name: str, recipient: str = "") -> str:
    """Pick the best outbound channel ('whatsapp', 'telegram', 'email') from app name or contact."""
    a = (app_name or "").lower()
    if "whatsapp" in a:
        return "whatsapp"
    if "telegram" in a:
        return "telegram"
    if any(k in a for k in ("mail", "gmail", "thunderbird", "outlook", "geary")):
        return "email"
    info = resolve_recipient(recipient)
    if info["email"] and _smtp_creds()[2]:
        return "email"
    if info["telegram_id"] and _telegram_token():
        return "telegram"
    return "whatsapp"


# ---------------------------------------------------------------------------
# Electron / Browser CDP driver for WhatsApp Desktop (exact DOM, zero mis-paste)
# ---------------------------------------------------------------------------
_CDP_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _cdp_endpoints() -> list[str]:
    wa_url = str(getattr(config, "WHATSAPP_CDP_URL", "http://127.0.0.1:9223") or "").strip().rstrip("/")
    ch_url = str(getattr(config, "CHROME_CDP_URL", "http://127.0.0.1:9222") or "").strip().rstrip("/")
    out = []
    for u in (wa_url, ch_url):
        if u and u not in out:
            out.append(u)
    return out


def _find_whatsapp_cdp_ws(timeout: float = 0.35) -> str | None:
    """Find the DevTools WebSocket URL of a live WhatsApp Web / Electron Desktop page."""
    for base in _cdp_endpoints():
        try:
            req = urllib.request.Request(f"{base}/json/list", method="GET")
            with _CDP_LOCAL_OPENER.open(req, timeout=timeout) as resp:
                targets = json.loads(resp.read().decode("utf-8", errors="ignore"))
        except Exception:
            continue
        if not isinstance(targets, list):
            continue
        # Prefer exact web.whatsapp.com page targets first, then title match
        for t in targets:
            if t.get("type") != "page":
                continue
            url = str(t.get("url") or "").lower()
            ws = t.get("webSocketDebuggerUrl")
            if ws and "web.whatsapp.com" in url:
                return str(ws)
        for t in targets:
            if t.get("type") != "page":
                continue
            title = str(t.get("title") or "").lower()
            ws = t.get("webSocketDebuggerUrl")
            if ws and "whatsapp" in title:
                return str(ws)
    return None


class _LocalCDP:
    """Zero-dependency RFC 6455 localhost WebSocket client for Electron/Chromium CDP (<5 ms connect)."""

    def __init__(self, ws_url: str, timeout: float = 5.0):
        import base64
        import socket
        import urllib.parse

        parsed = urllib.parse.urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 9223
        path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("CDP handshake closed")
            buf += chunk
        head, self._extra = buf.split(b"\r\n\r\n", 1)
        if b"101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError(f"CDP upgrade rejected: {head[:120]!r}")
        self._seq = 0

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _read_exact(self, n: int) -> bytes:
        chunks = []
        if self._extra:
            take = min(n, len(self._extra))
            chunks.append(self._extra[:take])
            self._extra = self._extra[take:]
            n -= take
        while n > 0:
            c = self.sock.recv(n)
            if not c:
                raise ConnectionError("CDP socket closed")
            chunks.append(c)
            n -= len(c)
        return b"".join(chunks)

    def _send_text(self, payload: str):
        import struct
        data = payload.encode("utf-8")
        mask = os.urandom(4)
        n = len(data)
        header = bytearray([0x81])
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", n))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", n))
        header.extend(mask)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
        self.sock.sendall(bytes(header) + masked)

    def _recv_frame(self) -> tuple[int, bytes]:
        import struct
        while True:
            b1, b2 = self._read_exact(2)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            ln = b2 & 0x7F
            if ln == 126:
                ln = struct.unpack("!H", self._read_exact(2))[0]
            elif ln == 127:
                ln = struct.unpack("!Q", self._read_exact(8))[0]
            mask = self._read_exact(4) if masked else b""
            body = self._read_exact(ln) if ln else b""
            if masked:
                body = bytes(b ^ mask[i & 3] for i, b in enumerate(body))
            if opcode == 0x9:  # ping -> pong
                continue
            return opcode, body

    def call(self, method: str, params: dict | None = None) -> dict:
        self._seq += 1
        cid = self._seq
        self._send_text(json.dumps({"id": cid, "method": method, "params": params or {}}))
        while True:
            op, body = self._recv_frame()
            if op == 0x8:
                raise ConnectionError("CDP closed")
            if op != 0x1:
                continue
            msg = json.loads(body.decode("utf-8", errors="ignore"))
            if msg.get("id") == cid:
                if "error" in msg:
                    raise RuntimeError(str(msg["error"]))
                return msg.get("result") or {}

    def eval_js(self, expr: str):
        res = self.call("Runtime.evaluate", {
            "expression": expr,
            "returnByValue": True,
            "awaitPromise": True,
        })
        if res.get("exceptionDetails"):
            raise RuntimeError(str(res["exceptionDetails"].get("text") or "JS error"))
        return (res.get("result") or {}).get("value")


def _send_whatsapp_cdp(search_name: str, msg_text: str, display_name: str) -> tuple[bool, str] | None:
    """Send a WhatsApp message directly via Electron/Browser CDP DOM selectors.
    Returns `(ok, msg)` when CDP is active, or `None` if no WhatsApp CDP endpoint is available.
    """
    import time

    ws_url = _find_whatsapp_cdp_ws()
    if not ws_url:
        return None

    target_json = json.dumps(search_name)
    try:
        with _LocalCDP(ws_url, timeout=6.0) as cdp:
            cdp.call("Runtime.enable")

            # 1) Check if target chat is ALREADY open, or directly clickable in [aria-label="Chat list"]
            step1 = cdp.eval_js(f"""(() => {{
                const target = ({target_json}).trim().toLowerCase();
                const norm = s => (s || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                const clickEl = el => {{
                    if (!el) return false;
                    el.scrollIntoView({{ block: 'center' }});
                    const r = el.getBoundingClientRect();
                    const opts = {{ bubbles: true, cancelable: true, clientX: r.left + r.width/2, clientY: r.top + r.height/2 }};
                    el.dispatchEvent(new MouseEvent('mousedown', opts));
                    el.dispatchEvent(new MouseEvent('mouseup', opts));
                    el.dispatchEvent(new MouseEvent('click', opts));
                    return true;
                }};
                // Already open in #main header?
                const hdr = document.querySelector('#main header');
                if (hdr) {{
                    const titles = Array.from(hdr.querySelectorAll('span[title], [dir="auto"]')).map(e => norm(e.getAttribute('title') || e.textContent));
                    if (titles.some(t => t === target || (target.length >= 3 && t.includes(target)))) {{
                        return {{ status: 'open' }};
                    }}
                }}
                // Visible in Chat list rows?
                const list = document.querySelector('div[aria-label="Chat list"]') || document.querySelector('#pane-side');
                if (list) {{
                    const rows = Array.from(list.querySelectorAll('[role="row"], [role="listitem"]'));
                    let best = null, bestScore = 0;
                    for (const row of rows) {{
                        const sp = row.querySelector('span[title]');
                        const nm = norm(sp ? sp.getAttribute('title') : row.textContent);
                        if (!nm) continue;
                        let sc = 0;
                        if (nm === target) sc = 3;
                        else if (nm.startsWith(target)) sc = 2;
                        else if (target.length >= 3 && nm.includes(target)) sc = 1;
                        if (sc > bestScore) {{ bestScore = sc; best = row; }}
                    }}
                    if (best) {{
                        clickEl(best.querySelector('[role="gridcell"]') || best);
                        return {{ status: 'clicked_list' }};
                    }}
                }}
                // Otherwise focus the WhatsApp search box
                const srch = document.querySelector('div[role="textbox"][data-tab="3"]')
                    || document.querySelector('div[contenteditable="true"][aria-label*="Search" i]')
                    || document.querySelector('div[contenteditable="true"][title*="Search" i]')
                    || document.querySelector('#side div[contenteditable="true"]');
                if (!srch) return {{ status: 'no_search' }};
                clickEl(srch);
                srch.focus();
                document.execCommand('selectAll', false, null);
                document.execCommand('delete', false, null);
                return {{ status: 'need_search' }};
            }})()""") or {}

            st = step1.get("status")
            if st == "no_search":
                return False, "WhatsApp Desktop is open, but appears logged out or still loading."

            if st == "need_search":
                cdp.call("Input.insertText", {"text": search_name})
                clicked = False
                for _ in range(16):
                    time.sleep(0.14)
                    res_click = cdp.eval_js(f"""(() => {{
                        const target = ({target_json}).trim().toLowerCase();
                        const norm = s => (s || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                        const pane = document.querySelector('#pane-side') || document.querySelector('div[aria-label*="Search results" i]') || document.body;
                        const rows = Array.from(pane.querySelectorAll('[role="row"], [role="listitem"]'));
                        let best = null, bestScore = 0;
                        for (const row of rows) {{
                            const sp = row.querySelector('span[title]');
                            const nm = norm(sp ? sp.getAttribute('title') : '');
                            if (!nm || nm.includes('search or start')) continue;
                            let sc = 0;
                            if (nm === target) sc = 3;
                            else if (nm.startsWith(target)) sc = 2;
                            else if (target.length >= 3 && nm.includes(target)) sc = 1;
                            if (sc > bestScore) {{ bestScore = sc; best = row; }}
                        }}
                        if (!best) return false;
                        const clickTarget = best.querySelector('[role="gridcell"]') || best;
                        const r = clickTarget.getBoundingClientRect();
                        const opts = {{ bubbles: true, cancelable: true, clientX: r.left + r.width/2, clientY: r.top + r.height/2 }};
                        clickTarget.dispatchEvent(new MouseEvent('mousedown', opts));
                        clickTarget.dispatchEvent(new MouseEvent('mouseup', opts));
                        clickTarget.dispatchEvent(new MouseEvent('click', opts));
                        return true;
                    }})()""")
                    if res_click:
                        clicked = True
                        break
                if not clicked:
                    return False, f"Couldn't find a WhatsApp chat matching '{search_name}'."

            # 2) Wait for #main footer compose box to mount & focus it (NEVER the search box!)
            box_ready = False
            for _ in range(15):
                time.sleep(0.1)
                box_ready = bool(cdp.eval_js("""(() => {
                    const box = document.querySelector('#main footer div[contenteditable="true"][role="textbox"]')
                        || document.querySelector('#main footer div[contenteditable="true"][data-tab="10"]')
                        || document.querySelector('#main footer div[contenteditable="true"]');
                    if (!box) return false;
                    const r = box.getBoundingClientRect();
                    if (r.width < 20 || r.height < 10) return false;
                    const opts = { bubbles: true, cancelable: true, clientX: r.left + r.width/2, clientY: r.top + r.height/2 };
                    box.dispatchEvent(new MouseEvent('mousedown', opts));
                    box.dispatchEvent(new MouseEvent('mouseup', opts));
                    box.dispatchEvent(new MouseEvent('click', opts));
                    box.focus();
                    return document.activeElement === box || box.contains(document.activeElement);
                })()"""))
                if box_ready:
                    break
            if not box_ready:
                return False, f"Opened WhatsApp for {display_name}, but couldn't focus the message box."

            # 3) Insert message lines via CDP Input.insertText (Shift+Enter between lines)
            lines = msg_text.splitlines() or [msg_text]
            for idx_ln, ln in enumerate(lines):
                if ln:
                    cdp.call("Input.insertText", {"text": ln})
                if idx_ln < len(lines) - 1:
                    cdp.call("Input.dispatchKeyEvent", {
                        "type": "keyDown", "modifiers": 8, "key": "Enter",
                        "code": "Enter", "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13,
                    })
                    cdp.call("Input.dispatchKeyEvent", {
                        "type": "keyUp", "modifiers": 8, "key": "Enter",
                        "code": "Enter", "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13,
                    })
            time.sleep(0.12)

            # 4) Click exact Send button inside #main footer, or dispatch Enter on focused compose box
            clicked_send = bool(cdp.eval_js("""(() => {
                const btn = document.querySelector('#main footer button[aria-label="Send" i]')
                    || document.querySelector('#main footer span[data-icon="send"]')?.closest('button')
                    || document.querySelector('#main footer span[data-icon="wds-ic-send-filled"]')?.closest('button');
                if (!btn) return false;
                btn.click();
                return true;
            })()"""))
            if not clicked_send:
                cdp.call("Input.dispatchKeyEvent", {
                    "type": "keyDown", "key": "Enter", "code": "Enter",
                    "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13,
                })
                cdp.call("Input.dispatchKeyEvent", {
                    "type": "keyUp", "key": "Enter", "code": "Enter",
                    "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13,
                })
            time.sleep(0.25)
            store.bump_contact_interaction(display_name)
            return True, f"Sent WhatsApp message to {display_name}."
    except Exception as e:
        print(f"[messenger] WhatsApp CDP error (falling back): {e}", flush=True)
        return None


def _launch_whatsapp_with_cdp() -> bool:
    """Launch WhatsApp Desktop with --remote-debugging-port=9223 when not already running."""
    import shutil
    import subprocess
    import time

    port = 9223
    try:
        import urllib.parse
        p = urllib.parse.urlparse(str(getattr(config, "WHATSAPP_CDP_URL", "http://127.0.0.1:9223")))
        if p.port:
            port = p.port
    except Exception:
        pass

    bin_path = shutil.which("whatsapp-linux-desktop") or (
        "/snap/bin/whatsapp-linux-desktop" if os.path.exists("/snap/bin/whatsapp-linux-desktop") else ""
    )
    if not bin_path:
        return False
    try:
        subprocess.Popen(
            [bin_path, f"--remote-debugging-port={port}"],
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        return False
    for _ in range(25):
        if _find_whatsapp_cdp_ws(timeout=0.25):
            return True
        time.sleep(0.25)
    return False


def send_whatsapp_desktop(recipient: str, body: str) -> tuple[bool, str]:
    """Send via WhatsApp Desktop Electron CDP DOM first (exact selectors, background-capable);
    fall back to desktop focus + paste if WhatsApp was started without remote debugging."""
    import time
    import apps
    import clipboard
    import persona
    import screen_control

    info = resolve_recipient(recipient)
    search_name = (info.get("whatsapp_handle") or info.get("name") or recipient).strip()
    display_name = info.get("name") or recipient
    msg_text = (body or "").strip()
    if not search_name or not msg_text:
        return False, "Missing recipient or message text for WhatsApp."

    # 0) Fast-path: Electron / Chrome CDP direct DOM targeting (100% exact, zero focus-steal)
    cdp_res = _send_whatsapp_cdp(search_name, msg_text, display_name)
    if cdp_res is not None:
        return cdp_res

    # 1) Focus already-open WhatsApp Desktop if running; otherwise launch it WITH CDP enabled
    idx = apps.AppIndex()
    wa_app, _ = idx.match("WhatsApp Desktop")
    if not wa_app:
        wa_app, _ = idx.match("whatsapp")
    if not wa_app:
        return False, "WhatsApp Desktop isn't installed."
    already_open = apps.focus_running_app(wa_app)
    if not already_open:
        if _launch_whatsapp_with_cdp():
            cdp_res = _send_whatsapp_cdp(search_name, msg_text, display_name)
            if cdp_res is not None:
                return cdp_res
        else:
            apps.launch(wa_app)
    time.sleep(0.8 if already_open else 1.8)

    def _wa_win() -> tuple[str, int, int, int, int] | None:
        import os, subprocess
        env = dict(os.environ)
        env.setdefault("DISPLAY", ":0")
        try:
            wids = subprocess.check_output(
                ["xdotool", "search", "--onlyvisible", "--name", "WhatsApp"],
                env=env, stderr=subprocess.DEVNULL, timeout=1.2,
            ).decode().strip().splitlines()
            if not wids:
                return None
            wid = wids[-1].strip()
            geo = subprocess.check_output(
                ["xdotool", "getwindowgeometry", "--shell", wid],
                env=env, stderr=subprocess.DEVNULL, timeout=1.2,
            ).decode()
            vals = {}
            for ln in geo.splitlines():
                if "=" in ln:
                    k, v = ln.split("=", 1)
                    vals[k.strip()] = int(v.strip())
            if all(k in vals for k in ("X", "Y", "WIDTH", "HEIGHT")):
                return wid, vals["X"], vals["Y"], vals["WIDTH"], vals["HEIGHT"]
        except Exception:
            pass
        return None

    def _wa_click(rx: int, ry: int):
        import os, subprocess
        env = dict(os.environ)
        env.setdefault("DISPLAY", ":0")
        info_w = _wa_win()
        if info_w:
            wid, _, _, _, _ = info_w
            try:
                subprocess.run(
                    ["xdotool", "windowactivate", "--sync", wid, "mousemove", "--window", wid, str(rx), str(ry), "click", "1"],
                    env=env, timeout=2.0, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                return
            except Exception:
                pass
        screen_control.click_at(rx, ry)

    def _paste(txt: str):
        import os, shutil, subprocess
        persona.copy_to_clipboard(txt)
        if shutil.which("xclip"):
            try:
                env = dict(os.environ)
                env.setdefault("DISPLAY", ":0")
                subprocess.Popen(
                    ["xclip", "-selection", "clipboard"],
                    stdin=subprocess.PIPE, env=env,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                ).communicate(input=txt.encode("utf-8"), timeout=1.5)
            except Exception:
                pass
        time.sleep(0.15)
        clipboard.ydotool_keys([], ["ctrl+v"])

    win_info = _wa_win()

    # 2) Find and open contact chat via screen control first, falling back to WhatsApp search
    chat_opened = False
    hit = screen_control.find_on_screen(search_name, allow_portal=False)
    if hit and hit[1] > 140:
        screen_control.click_at(hit[0], hit[1])
        chat_opened = True
        time.sleep(0.7)

    if not chat_opened:
        srch = screen_control.find_on_screen("Search", allow_portal=False)
        if srch:
            screen_control.click_at(srch[0], srch[1])
        elif win_info:
            _wa_click(int(win_info[3] * 0.18), 115)
        else:
            clipboard.ydotool_keys([], ["ctrl+alt+slash"])
        time.sleep(0.35)
        clipboard.ydotool_keys([], ["ctrl+a"])
        clipboard.ydotool_keys([], ["BackSpace"])
        time.sleep(0.15)
        _paste(search_name)
        time.sleep(1.1)

        hit2 = screen_control.find_on_screen(search_name, allow_portal=False)
        if hit2 and hit2[1] > 180:
            screen_control.click_at(hit2[0], hit2[1])
        elif win_info:
            # First chat result sits below the filter chips (~y=215 in WhatsApp Desktop)
            _wa_click(int(win_info[3] * 0.18), 215)
        else:
            clipboard.ydotool_keys([], ["Return"])
        time.sleep(0.7)

    # 3) Ensure compose box is focused (exact window-relative click or OCR), paste & send
    if win_info:
        _wa_click(int(win_info[3] * 0.65), win_info[4] - 34)
    else:
        box = (
            screen_control.find_on_screen("Type a message", allow_portal=False)
            or screen_control.find_on_screen("Write a message", allow_portal=False)
        )
        if box:
            screen_control.click_at(box[0], box[1])
    time.sleep(0.25)

    _paste(msg_text)
    time.sleep(0.35)
    ok_send = clipboard.ydotool_keys(["28:1", "28:0"], ["Return"])
    if ok_send:
        store.bump_contact_interaction(display_name)
        return True, f"Sent WhatsApp message to {display_name}."
    return False, f"Typed message in WhatsApp Desktop for {display_name}, but couldn't press Enter."


def dispatch_reply(channel: str, recipient: str, body: str, subject: str = "") -> tuple[bool, str]:
    """Dispatch a confirmed reply over email, telegram, or WhatsApp Desktop."""
    ch = (channel or "").strip().lower()
    if ch == "email":
        return send_email(recipient, subject or "Re: your message", body)
    if ch == "telegram":
        return send_telegram(recipient, body)
    if ch == "whatsapp":
        return send_whatsapp_desktop(recipient, body)
    return False, f"Unsupported channel: {channel}"

