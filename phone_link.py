"""Your iPhone, over your home Wi-Fi. Nothing goes through the internet.

Delilah listens on your local network (port 8765). Two kinds of pass get in:

    the phone key       shown as a QR code in the Hub; Siri shortcuts use it directly
    a phone's own pass  given to each phone the first time it scans the code, and built into the address the
                        phone page lives at, so a Home Screen icon stays signed in for good. Each phone can be
                        forgotten on its own from Hub → Devices; "Cut off all phones" makes a new key and
                        forgets every pass.

    GET  /                    the phone page (ask Delilah, send and receive files)
    POST /pair                swap the phone key for this phone's own pass
    POST /ask    {text}       ask her anything; the answer comes back as text (Siri can read it out)
    POST /phone  {...}        battery, charging, where you are
    POST /share  {text}       a link or some text: lands on the pill and the laptop's clipboard
    POST /upload ?name=       a file from the phone: saved in Downloads/From iPhone
    GET  /outbox              what the laptop has sent to the phone; GET /outbox/<id> downloads one
"""
from __future__ import annotations

import hashlib
import hmac
import json
import mimetypes
import re
import secrets
import shutil
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

import config
import paths

PORT = int(getattr(config, "PHONE_LINK_PORT", 8765))
MAX_UPLOAD = 4 * 1024 ** 3                       # 4 GB a file
_KEY_FILE = paths.config("phone_key")
_server: ThreadingHTTPServer | None = None
_handlers: dict = {"ask": None, "share": None, "phone": None, "received": None, "clip": None}
_fails: dict[str, list[float]] = {}
_lock = threading.Lock()


def _get(name: str, default):
    try:
        import store
        return json.loads(store.get_setting(name, "") or "null") or default
    except Exception:
        return default


def _put(name: str, value):
    import store
    store.set_setting(name, json.dumps(value) if value else "")


# ---------------------------------------------------------------------------------------------- the key
def key() -> str:
    try:
        k = _KEY_FILE.read_text().strip()
        if len(k) >= 16:
            return k
    except OSError:
        pass
    return new_key()


def new_key() -> str:
    """A fresh key. Every phone and shortcut is cut off until it scans the new code."""
    k = secrets.token_urlsafe(18)
    try:
        _put("phone_clients", None)
        _put("phone_devices", None)
    except Exception:
        pass
    _KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    _KEY_FILE.write_text(k + "\n")
    try:
        _KEY_FILE.chmod(0o600)
    except OSError:
        pass
    return k


# ---------------------------------------------------------------------------------------------- each phone's pass
def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def pair(name: str, ip: str = "", ua: str = "") -> str:
    """A new phone's own pass ("<id>.<secret>"). Only its fingerprint is kept here."""
    pid, secret = secrets.token_hex(4), secrets.token_urlsafe(24)
    with _lock:
        devs = _get("phone_devices", {})
        devs[pid] = {"name": (name or "").strip()[:40] or _kind(ua).split(" · ")[0], "hash": _hash(secret),
                     "created": time.time(), "last": time.time(), "ip": ip, "count": 0}
        _put("phone_devices", devs)
    return f"{pid}.{secret}"


def check_pass(token: str) -> str:
    """The phone's id if the pass is good, else ""."""
    pid, _, secret = (token or "").partition(".")
    d = _get("phone_devices", {}).get(pid)
    if d and secret and hmac.compare_digest(d.get("hash", ""), _hash(secret)):
        return pid
    return ""


def _touch(pid: str, ip: str):
    with _lock:
        devs = _get("phone_devices", {})
        if pid in devs:
            devs[pid].update(last=time.time(), ip=ip, count=devs[pid].get("count", 0) + 1)
            _put("phone_devices", devs)


def devices() -> list[dict]:
    """Phones that have their own pass, newest first: {"id", "name", "created", "last", "ip", "count"}."""
    return sorted(({"id": k, **{x: v for x, v in d.items() if x != "hash"}}
                   for k, d in _get("phone_devices", {}).items()), key=lambda d: -d.get("last", 0))


def forget(pid: str) -> bool:
    with _lock:
        devs = _get("phone_devices", {})
        gone = devs.pop(pid, None) is not None
        _put("phone_devices", devs)
    return gone


def rename(pid: str, name: str) -> bool:
    with _lock:
        devs = _get("phone_devices", {})
        if pid not in devs or not name.strip():
            return False
        devs[pid]["name"] = name.strip()[:40]
        _put("phone_devices", devs)
    return True


# ---------------------------------------------------------------------------------------------- files
def inbox_dir() -> Path:
    """Where files from the phone land: Downloads/From iPhone (or PHONE_INBOX)."""
    custom = str(getattr(config, "PHONE_INBOX", "") or "").strip()
    if custom:
        d = Path(custom).expanduser()
    else:
        dl = ""
        if shutil.which("xdg-user-dir"):
            try:
                dl = subprocess.run(["xdg-user-dir", "DOWNLOAD"], capture_output=True, text=True, timeout=3).stdout.strip()
            except Exception:
                dl = ""
        base_dl = Path(dl or Path.home() / "Downloads")
        legacy = base_dl / "From iPhone"
        d = legacy if legacy.exists() else (base_dl / "From Phone")
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe_name(name: str, ctype: str = "") -> str:
    name = Path(unquote(name or "").replace("\\", "/")).name.strip().strip(".")
    name = re.sub(r"[\x00-\x1f<>:\"|?*]", "_", name)[:150]
    if not name:
        ext = mimetypes.guess_extension((ctype or "").split(";")[0].strip()) or ""
        name = time.strftime("Phone %Y-%m-%d %H.%M.%S") + ext
    return name


def _unique(folder: Path, name: str) -> Path:
    p = folder / name
    stem, suf, n = p.stem, p.suffix, 2
    while p.exists():
        p = folder / f"{stem} ({n}){suf}"
        n += 1
    return p


def _outbox_dir() -> Path:
    d = paths.data("phone_outbox")
    d.mkdir(parents=True, exist_ok=True)
    return d


def outbox() -> list[dict]:
    """What's waiting for the phone, newest first: {"id", "kind": file|text, "name", "size", "text", "at", "got"}."""
    items = _get("phone_outbox", [])
    return sorted([i for i in items if i.get("kind") == "text" or (_outbox_dir() / i["id"]).exists()],
                  key=lambda i: -i.get("at", 0))


def send_files(files) -> int:
    """Put files in the outbox for the phone (copies, so moving or deleting the originals is fine)."""
    n = 0
    with _lock:
        items = _get("phone_outbox", [])
        for f in files:
            f = Path(f)
            if not f.is_file():
                continue
            iid = secrets.token_hex(6)
            dest = _outbox_dir() / iid
            dest.mkdir()
            shutil.copy2(f, dest / f.name)
            items.append({"id": iid, "kind": "file", "name": f.name, "size": f.stat().st_size, "at": time.time()})
            n += 1
        _put("phone_outbox", items[-100:])
    return n


def send_text(text: str) -> bool:
    text = (text or "").strip()
    if not text:
        return False
    with _lock:
        items = _get("phone_outbox", [])
        items.append({"id": secrets.token_hex(6), "kind": "text", "name": text[:60], "text": text[:20000],
                      "size": len(text), "at": time.time()})
        _put("phone_outbox", items[-100:])
    return True


def remove_item(iid: str) -> bool:
    with _lock:
        items = _get("phone_outbox", [])
        keep = [i for i in items if i["id"] != iid]
        _put("phone_outbox", keep)
    shutil.rmtree(_outbox_dir() / re.sub(r"[^0-9a-f]", "", iid), ignore_errors=True)
    return len(keep) != len(items)


def _mark_got(iid: str):
    with _lock:
        items = _get("phone_outbox", [])
        for i in items:
            if i["id"] == iid:
                i["got"] = time.time()
        _put("phone_outbox", items)


def _item_file(iid: str) -> Path | None:
    d = _outbox_dir() / re.sub(r"[^0-9a-f]", "", iid)
    files = [p for p in d.iterdir()] if d.is_dir() else []
    return files[0] if files else None


# ---------------------------------------------------------------------------------------------- addresses
def local_ip() -> str:
    """This laptop's address on the Wi-Fi (the route to the internet, without sending anything)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))          # a reserved test address: no packet leaves the machine
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def host_name() -> str:
    """The laptop's name on the network ("7xe7.local"): keeps working when the router hands out a new address."""
    return f"{socket.gethostname()}.local"


def base_url(by_name: bool = True) -> str:
    return f"http://{host_name() if by_name else local_ip()}:{PORT}"


def setup_url(by_name: bool = True) -> str:
    """What the QR code holds: the phone page, with the key after # so it never travels in a request line."""
    return f"{base_url(by_name)}/#key={key()}"


# ---------------------------------------------------------------------------------------------- phone state
def phone_state() -> dict:
    """The last things your phone told her: {"battery", "charging", "place", "at", ...}."""
    try:
        import store
        return json.loads(store.get_setting("phone_state", "") or "{}")
    except Exception:
        return {}


def _save_state(upd: dict) -> dict:
    st = phone_state()
    st.update({k: v for k, v in upd.items() if v not in (None, "")})
    st["at"] = time.time()
    try:
        import store
        store.set_setting("phone_state", json.dumps(st))
    except Exception:
        pass
    return st


def describe_state() -> str:
    """A sentence about the phone, for "how's my phone battery"."""
    st = phone_state()
    if not st.get("at"):
        return ("Your phone hasn't checked in yet. Set up the 'Tell Delilah' shortcut on it: "
                "Hub, Settings, Your iPhone.")
    mins = int((time.time() - st["at"]) // 60)
    when = "just now" if mins < 2 else f"{mins} minutes ago" if mins < 90 else f"{mins // 60} hours ago"
    bits = []
    if st.get("battery") not in (None, ""):
        b = st["battery"]
        try:
            b = round(float(b) * 100) if float(b) <= 1 else round(float(b))
        except (TypeError, ValueError):
            pass
        bits.append(f"your phone was on {b}%" + (" and charging" if str(st.get("charging")).lower() in ("1", "true", "yes", "charging") else ""))
    if st.get("place"):
        bits.append(f"you were {_place_phrase(st['place'])}")
    if not bits:
        return f"Your phone last checked in {when}."
    return f"As of {when}, " + " and ".join(bits) + "."


def _place_phrase(place: str) -> str:
    p = str(place).strip()
    low = p.lower()
    if low in ("home", "work", "the office", "office", "school", "the gym", "gym"):
        return "at " + ("the office" if low == "office" else "the gym" if low == "gym" else low)
    return p if low.startswith(("at ", "in ", "on ", "near ", "leaving", "heading")) else f"at {p}"


# ---------------------------------------------------------------------------------------------- who's connected
def _default_phone_name(ua: str) -> str:
    """Friendly device name inferred from User-Agent when no custom name was given."""
    u = ua or ""
    low = u.lower()
    if "ipad" in low:
        return "iPad"
    if "android" in low:
        m = re.search(r"Android[^;)]*;\s*([^;)]+?)(?:\s+Build/|\))", u, re.I)
        model = (m.group(1).strip() if m else "")
        if model and model.lower() not in ("k", "wv", "mobile"):
            return model[:40]
        return "Android Phone"
    if "iphone" in low or "darwin" in low or "cfnetwork" in low:
        return "iPhone"
    return "Phone"


def _kind(ua: str) -> str:
    """What sort of client from its User-Agent: the phone page in Safari/Chrome, or a Shortcut request."""
    u = ua.lower()
    dev = "iPad" if "ipad" in u else "iPhone" if ("iphone" in u or "darwin" in u or "cfnetwork" in u) else \
        "Android phone" if "android" in u else "Mac" if "macintosh" in u else "Computer" if u else "Device"
    how = "Siri & Shortcuts" if ("shortcuts" in u or ("cfnetwork" in u and "safari" not in u)) else \
        "Android Shortcut" if ("okhttp" in u or "http-shortcuts" in u or "tasker" in u) else \
        "Phone page" if ("safari" in u or "mozilla" in u or "chrome" in u) else "App"
    return f"{dev} · {how}"


def _seen(ip: str, ua: str, route: str):
    try:
        import store
        cl = json.loads(store.get_setting("phone_clients", "") or "{}")
        kind = _kind(ua)
        k = f"{kind}|{ip}"
        now = time.time()
        c = cl.get(k) or {"kind": kind, "ip": ip, "first": now, "count": 0}
        c.update(last=now, count=c.get("count", 0) + 1, route=route)
        cl[k] = c
        if len(cl) > 20:                                    # keep the twenty most recent
            cl = dict(sorted(cl.items(), key=lambda kv: -kv[1].get("last", 0))[:20])
        store.set_setting("phone_clients", json.dumps(cl))
    except Exception:
        pass


def clients() -> list[dict]:
    """Phones and shortcuts that have used the link, newest first (forgotten when the key is changed)."""
    try:
        import store
        cl = json.loads(store.get_setting("phone_clients", "") or "{}")
    except Exception:
        cl = {}
    return sorted(cl.values(), key=lambda c: -c.get("last", 0))




# ---------------------------------------------------------------------------------------------- the server
class _Handler(BaseHTTPRequestHandler):
    server_version = "Delilah"
    sys_version = ""

    def log_message(self, fmt, *args):         # requests carry what you ask her: keep them out of the log
        pass

    # -- helpers
    def _send(self, code: int, body, ctype: str = "application/json", extra: dict | None = None):
        data = body if isinstance(body, bytes) else (json.dumps(body) if ctype == "application/json"
                                                      else str(body)).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype if ctype.startswith(("image/", "application/octet", "font/")) else
                         f"{ctype}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "public, max-age=2592000" if ctype.startswith("font/") else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _query(self) -> dict:
        return {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return {}
        raw = self.rfile.read(min(n, 64 * 1024))
        try:
            d = json.loads(raw.decode("utf-8"))
            return d if isinstance(d, dict) else {"text": str(d)}
        except Exception:
            txt = raw.decode("utf-8", "ignore").strip()
            if "=" in txt and "&" in txt or txt.startswith("text="):
                return {k: v[0] for k, v in parse_qs(txt).items()}
            return {"text": txt}

    def _who(self, body: dict | None = None) -> str:
        """"key" (the phone key), a phone's id (its own pass), or "" (refused)."""
        ip = self.client_address[0]
        now = time.time()
        recent = [t for t in _fails.get(ip, []) if now - t < 300]
        if len(recent) >= 10:                     # ten wrong passes in five minutes: stop answering that device
            _fails[ip] = recent
            return ""
        body = body or {}
        given_key = (self.headers.get("X-Delilah-Key") or body.get("key") or "").strip()
        if given_key and hmac.compare_digest(given_key.encode(), key().encode()):
            _fails.pop(ip, None)
            _seen(ip, self.headers.get("User-Agent") or "", urlparse(self.path).path)
            return "key"
        tok = (self.headers.get("X-Delilah-Device") or self._query().get("d") or "").strip()
        pid = check_pass(tok) if tok else ""
        if pid:
            _fails.pop(ip, None)
            _touch(pid, ip)
            return pid
        if given_key or tok:
            recent.append(now)
            _fails[ip] = recent
            time.sleep(0.6)
        return ""

    def _plain(self) -> bool:
        return self._query().get("plain") == "1" or "text/plain" in (self.headers.get("Accept") or "")

    def _reply(self, plain_text: str, data: dict, code: int = 200):
        if self._plain():
            return self._send(code, plain_text, "text/plain")
        return self._send(code, data)

    def _refuse(self):
        return self._reply("Delilah didn't recognise this phone. Scan the code in Hub, Settings, Your iPhone again.",
                           {"error": "not recognised"}, 401)

    # -- routes
    def do_GET(self):
        route = urlparse(self.path).path
        if route in ("/", "/index.html"):
            import phone_page
            return self._send(200, phone_page.PAGE, "text/html")
        if route == "/manifest.json":
            tok = self._query().get("d", "")
            start_url = f"/?d={quote(tok)}" if tok and check_pass(tok) else "/"
            return self._send(200, {"name": "Delilah", "short_name": "Delilah", "start_url": start_url,
                                    "display": "standalone", "background_color": "#f6f5fb",
                                    "theme_color": "#f6f5fb",
                                    "icons": [{"src": "/icon.png", "sizes": "512x512", "type": "image/png"}]})
        if route in ("/icon.png", "/apple-touch-icon.png"):
            ico = config.BASE / "assets" / "delilah.png"
            if ico.exists():
                return self._send(200, ico.read_bytes(), "image/png")
            return self._send(404, {"error": "no icon"})
        m = re.fullmatch(r"/fonts/(Outfit-(?:Regular|Medium|SemiBold|Bold))\.ttf", route)
        if m:                                          # the Hub's typeface, served from here: no font sites
            f = config.BASE / "assets" / "fonts" / f"{m.group(1)}.ttf"
            if f.exists():
                return self._send(200, f.read_bytes(), "font/ttf")
            return self._send(404, {"error": "no font"})
        if route == "/ping":
            return self._send(200, {"ok": True, "name": "Delilah"})
        who = self._who()
        if not who:
            return self._refuse()
        if route == "/me":
            d = next((x for x in devices() if x["id"] == who), None)
            return self._send(200, {"ok": True, "name": d["name"] if d else "Shortcut", "id": who})
        if route == "/outbox":
            return self._send(200, {"items": [{k: v for k, v in i.items() if k != "path"} for i in outbox()]})
        if route == "/api/clips":
            import clip_history
            q = self._query()
            items = clip_history.items(int(q.get("limit") or 100), q.get("q", "")[:100], q.get("kind", ""))
            return self._send(200, {"version": clip_history.version(), "items": items, "stats": clip_history.stats()})
        if route == "/clip/latest":                         # for a Shortcut: "Get Contents of URL" -> "Copy to Clipboard"
            import clip_history
            r = clip_history.recent(1)
            t = r[0]["text"] if r else ""
            return self._send(200, t, "text/plain")
        m = re.fullmatch(r"/api/(today|planner|work|news|files|money)", route)
        if m:
            import phone_api
            try:
                fn = getattr(phone_api, m.group(1))
                data = fn(self._query().get("span", "today")) if m.group(1) == "work" else fn()
            except Exception as e:
                print(f"[phone] {m.group(1)}: {e!r}", flush=True)
                return self._send(500, {"error": "Delilah couldn't read that just now."})
            return self._send(200, json.loads(json.dumps(data, default=str)))
        m = re.fullmatch(r"/outbox/([0-9a-f]{12})", route)
        if m:
            f = _item_file(m.group(1))
            if not f:
                return self._send(404, {"error": "gone"})
            ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            size = f.stat().st_size
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(f.name)}")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            with open(f, "rb") as fh:
                shutil.copyfileobj(fh, self.wfile, 1 << 20)
            _mark_got(m.group(1))
            return
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        route = urlparse(self.path).path
        if route == "/upload":
            return self._upload()
        if route == "/pair-scan":
            return self._pair_scan()
        if route == "/pair-code":
            return self._pair_code()
        body = self._body()
        who = self._who(body)
        if not who:
            return self._refuse()
        if route == "/pair":
            if who != "key":                      # already paired: hand the same phone back its id
                return self._send(200, {"ok": True, "id": who})
            tok = pair(str(body.get("name") or ""), self.client_address[0], self.headers.get("User-Agent") or "")
            return self._send(200, {"ok": True, "token": tok})
        if route == "/ask":
            text = str(body.get("text") or body.get("q") or "").strip()[:1000]
            fn = _handlers.get("ask")
            reply = fn(text) if (fn and text) else ("Ask me something." if fn else "I'm still starting up.")
            return self._reply(reply, {"reply": reply})
        if route == "/phone":
            st = _save_state({k: body.get(k) for k in ("battery", "charging", "place", "focus", "note")})
            fn = _handlers.get("phone")
            if fn:
                try:
                    fn(st, body)
                except Exception as e:
                    print(f"[phone] state handler: {e!r}", flush=True)
            return self._reply("Thanks, got it.", {"ok": True})
        if route == "/share":
            text = str(body.get("text") or body.get("url") or "").strip()[:5000]
            fn = _handlers.get("share")
            if fn and text:
                fn(text)
            return self._reply("Sent to Delilah." if text else "Nothing to send.", {"ok": bool(text)})
        if route in ("/api/clip", "/clip"):                # text copied on the iPhone (the app, or a Shortcut)
            text = str(body.get("text") or "").strip()[:25000]
            if not text:
                return self._reply("Nothing to copy.", {"ok": False}, 400)
            dev = next((d.get("name") for d in devices() if d["id"] == who), "") if who != "key" else "Shortcut"
            fn = _handlers.get("clip")
            if fn:
                fn(text, dev or "iPhone")
            else:
                import clip_history
                clip_history.add(text, "iphone", dev or "iPhone")
            return self._reply("On the laptop's clipboard.", {"ok": True})
        if route in ("/api/clip/remove", "/api/clip/pin"):
            import clip_history
            try:
                cid = int(body.get("id"))
            except (TypeError, ValueError):
                return self._send(400, {"ok": False})
            ok = clip_history.remove(cid) if route.endswith("remove") else clip_history.pin(cid, bool(body.get("on", True)))
            return self._send(200, {"ok": ok})
        if route == "/api/clip/copy":                      # put an old item back on the laptop's clipboard
            import clip_history
            try:
                it = clip_history.get(int(body.get("id")))
            except (TypeError, ValueError):
                it = None
            if not it:
                return self._send(404, {"ok": False})
            fn = _handlers.get("clip")
            if fn:
                fn(it["text"], "")
            return self._send(200, {"ok": True})
        m = re.fullmatch(r"/outbox/([0-9a-f]{12})/remove", route)
        if m:
            return self._send(200, {"ok": remove_item(m.group(1))})
        if route == "/api/task/add":
            import phone_api
            tid = phone_api.add_task(str(body.get("title") or ""), str(body.get("priority") or "normal"))
            return self._send(200 if tid else 400, {"ok": bool(tid), "id": tid})
        if route == "/api/task/done":
            import phone_api
            try:
                return self._send(200, {"ok": phone_api.complete_task(int(body.get("id")))})
            except (TypeError, ValueError):
                return self._send(400, {"ok": False})
        return self._send(404, {"error": "not found"})

    def _pair_code(self):
        """Sign a phone in with the six-digit code shown in Hub › Settings › Your iPhone (changes every 10 min)."""
        ip = self.client_address[0]
        now = time.time()
        recent = [t for t in _fails.get(ip, []) if now - t < 300]
        if len(recent) >= 5:
            return self._send(429, {"ok": False, "error": "Too many wrong codes. Wait five minutes."})
        body = self._body()
        if not check_otp(str(body.get("code") or "")):
            _fails[ip] = recent + [now]
            time.sleep(0.8)
            return self._send(403, {"ok": False, "error": "That code didn't work. Check the code in Hub › Settings › "
                                                          "Your Phone; it changes every 10 minutes."})
        _fails.pop(ip, None)
        ua = self.headers.get("User-Agent") or ""
        _seen(ip, ua, "/pair-code")
        tok = pair(str(body.get("name") or _default_phone_name(ua))[:40], ip, ua)
        print(f"[phone] a phone signed in with the code from {ip}", flush=True)
        return self._send(200, {"ok": True, "token": tok})

    def _pair_scan(self):
        """Sign a phone in from a photo of the QR code in the Hub (the in-app "Scan the code" button)."""
        ip = self.client_address[0]
        now = time.time()
        recent = [t for t in _fails.get(ip, []) if now - t < 300]
        if len(recent) >= 10:
            return self._send(429, {"ok": False, "error": "Too many tries. Wait a few minutes."})
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if not 0 < n <= 25 * 1024 * 1024:
            return self._send(413 if n else 400, {"ok": False, "error": "Send a photo of the code."})
        data = self.rfile.read(n)
        txt = read_qr(data)
        if not txt:
            return self._send(422, {"ok": False, "error": "Couldn't see a code in that photo. Fill the frame "
                                                          "with the code and hold steady."})
        given = (re.search(r"[#&?]key=([^&#\s]+)", txt) or [None, ""])[1]
        if not given or not hmac.compare_digest(unquote(given).encode(), key().encode()):
            _fails[ip] = recent + [now]
            return self._send(403, {"ok": False, "error": "That code is old. Open Hub › Settings › Your Phone "
                                                          "and photograph the code shown there now."})
        _fails.pop(ip, None)
        ua = self.headers.get("User-Agent") or ""
        _seen(ip, ua, "/pair-scan")
        name = unquote(self._query().get("name") or "") or _default_phone_name(ua)
        tok = pair(name[:40], ip, ua)
        return self._send(200, {"ok": True, "token": tok})

    def _upload(self):
        """A file from the phone, streamed straight to disk (photos and videos can be large)."""
        who = self._who()
        n = int(self.headers.get("Content-Length") or 0)
        if not who:
            return self._refuse()
        if n <= 0:
            return self._reply("Nothing was sent.", {"error": "empty"}, 400)
        if n > MAX_UPLOAD:
            return self._reply("That file is too big (4 GB at most).", {"error": "too big"}, 413)
        folder = inbox_dir()
        if shutil.disk_usage(folder).free < n + 500 * 1024 ** 2:
            return self._reply("The laptop is nearly out of space.", {"error": "no space"}, 507)
        name = _safe_name(self._query().get("name") or self.headers.get("X-File-Name") or "",
                          self.headers.get("Content-Type") or "")
        dest = _unique(folder, name)
        part = dest.with_name(dest.name + ".part")
        left = n
        try:
            with open(part, "wb") as out:
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        raise OSError("the phone stopped sending")
                    out.write(chunk)
                    left -= len(chunk)
            part.rename(dest)
        except OSError as e:
            part.unlink(missing_ok=True)
            print(f"[phone] upload failed: {e}", flush=True)
            return self._reply("The file didn't arrive in full. Try again.", {"error": "incomplete"}, 400)
        text = ""
        if dest.suffix.lower() == ".txt" and n < 20000:          # text from the share sheet: also to the clipboard
            try:
                text = dest.read_text(errors="ignore").strip()
            except OSError:
                pass
        fn = _handlers.get("received")
        if fn:
            try:
                fn(dest, text)
            except Exception as e:
                print(f"[phone] received handler: {e!r}", flush=True)
        return self._reply(f"Saved {dest.name} on the laptop.", {"ok": True, "saved": dest.name})


# ---------------------------------------------------------------------------------------------- sign-in code
OTP_PERIOD = 600                                   # a new six-digit code every ten minutes
_otp_fails: dict[int, int] = {}                    # wrong codes per ten-minute window (all phones together)


def _otp_for(window: int) -> str:
    salt = _get("phone_otp_salt", 0)               # bumped after each use: a code works once
    mac = hmac.new(key().encode(), f"otp:{window}:{salt}".encode(), hashlib.sha256).digest()
    return f"{int.from_bytes(mac[:8], 'big') % 1_000_000:06d}"


def otp() -> tuple[str, int]:
    """The code the Hub shows now, and the seconds until it changes."""
    now = time.time()
    return _otp_for(int(now // OTP_PERIOD)), int(OTP_PERIOD - now % OTP_PERIOD)


def check_otp(code: str) -> bool:
    """True if this is the current code (or the last one, in the first minute after it changed). Uses it up."""
    code = re.sub(r"\D", "", code or "")
    now = time.time()
    w = int(now // OTP_PERIOD)
    if len(code) != 6 or _otp_fails.get(w, 0) >= 20:      # 20 wrong guesses: no more codes until the next one
        return False
    ok = hmac.compare_digest(code, _otp_for(w)) or (now % OTP_PERIOD < 60 and hmac.compare_digest(code, _otp_for(w - 1)))
    if ok:
        with _lock:
            _put("phone_otp_salt", int(_get("phone_otp_salt", 0)) + 1)
    else:
        _otp_fails[w] = _otp_fails.get(w, 0) + 1
        for k in [k for k in _otp_fails if k < w - 1]:
            _otp_fails.pop(k, None)
    return ok


def read_qr(data: bytes) -> str:
    """The text in a QR code photographed by the phone, or "" (OpenCV, on this laptop)."""
    try:
        import cv2
        import numpy as np
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
    except Exception:
        return ""
    if img is None:
        return ""
    det = cv2.QRCodeDetector()
    h, w = img.shape[:2]
    for side in (1600, 1000, 2400, max(h, w)):          # phone photos are big; QR finders like ~1-2k px
        f = min(1.0, side / max(h, w))
        im = cv2.resize(img, (int(w * f), int(h * f)), interpolation=cv2.INTER_AREA) if f < 1 else img
        for cand in (im, cv2.equalizeHist(im)):
            try:
                txt, _, _ = det.detectAndDecode(cand)
            except Exception:
                txt = ""
            if txt:
                return txt
    return ""


def start(ask=None, share=None, phone=None, received=None, clip=None) -> bool:
    """Start listening. ask(text) -> reply; share(text); phone(state, raw); received(path, text)."""
    global _server
    _handlers.update(ask=ask, share=share, phone=phone, received=received, clip=clip)
    if _server is not None:
        return True
    try:
        _server = ThreadingHTTPServer(("0.0.0.0", PORT), _Handler)
    except OSError as e:
        print(f"[phone] can't listen on port {PORT}: {e}", flush=True)
        return False
    _server.daemon_threads = True
    threading.Thread(target=_server.serve_forever, daemon=True, name="phone-link").start()
    print(f"[phone] listening on {base_url()} ({local_ip()})", flush=True)
    return True


def stop():
    global _server
    if _server is not None:
        _server.shutdown()
        _server.server_close()
        _server = None


def running() -> bool:
    return _server is not None
