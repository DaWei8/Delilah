"""Cross-platform Google / Gmail account connector for Delilah (macOS, Windows, and Linux).

Supports three local-only authentication sources (merged seamlessly, deduplicated by email):
  1. Local Google Account credentials saved in `paths.config("google_accounts.json")` (`0o600`):
     Gmail address + 16-character Google App Password (plus optional Google Calendar Secret iCal URL).
     Works out-of-the-box on macOS, Windows, and Linux with zero cloud project / API key setup,
     including automatic HTTP CONNECT proxy tunneling when behind a local proxy (e.g. Clash / Surge).
  2. Direct Google OAuth2 token (`paths.config("google_token.json")`) when configured via `google_sync`.
  3. GNOME Online Accounts (`org.gnome.OnlineAccounts` over D-Bus) on Linux GNOME desktops.

Gmail is opened strictly read-only for inbox & finance sync, and only ever appends to `[Gmail]/Drafts`
when explicitly asked to save a draft — Delilah never sends email on her own.
"""
from __future__ import annotations

import base64
import email
import email.header
import email.utils
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.parse
from email.message import EmailMessage

import paths

ACCOUNTS_FILE = paths.config("google_accounts.json")
NO_ACCOUNT_MSG = "No Google account is connected yet. Click 'Connect Google' in Hub → Apps or Inbox."

_GOA = ["gdbus", "call", "--session", "--dest", "org.gnome.OnlineAccounts"]
_cache: dict = {"t": 0.0, "acct": None, "all": []}


def has_gnome_online_accounts() -> bool:
    """True only on Linux desktops that actually have GNOME Online Accounts & Settings installed."""
    return sys.platform.startswith("linux") and bool(
        shutil.which("gdbus") and shutil.which("gnome-control-center")
    )


def invalidate_cache():
    _cache.update(t=0.0, acct=None, all=[])


# ---------------------------------------------------------------------------
# Local stored accounts (paths.config("google_accounts.json"), mode 0o600)
# ---------------------------------------------------------------------------
def _read_local_raw() -> list[dict]:
    if not ACCOUNTS_FILE.is_file():
        return []
    try:
        data = json.loads(ACCOUNTS_FILE.read_text(encoding="utf-8"))
        rows = data.get("accounts", []) if isinstance(data, dict) else []
        out = []
        for r in rows:
            if isinstance(r, dict) and (r.get("email") or "").strip():
                out.append({
                    "email": r["email"].strip(),
                    "app_password": (r.get("app_password") or "").strip(),
                    "ical_url": (r.get("ical_url") or "").strip(),
                    "added_at": float(r.get("added_at") or 0.0),
                })
        return out
    except Exception:
        return []


def _write_local_raw(rows: list[dict]):
    ACCOUNTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"accounts": rows}, indent=2)
    ACCOUNTS_FILE.write_text(payload, encoding="utf-8")
    if os.name == "posix":
        try:
            ACCOUNTS_FILE.chmod(0o600)
        except OSError:
            pass
    invalidate_cache()


def local_accounts() -> list[dict]:
    """Return locally configured Google accounts from google_accounts.json."""
    return _read_local_raw()


def clean_app_password(raw: str) -> str:
    """Google displays 16-char App Passwords in 4 groups ('abcd efgh ijkl mnop'); strip whitespace."""
    return "".join((raw or "").split())


def verify_app_password(email_addr: str, app_password: str) -> tuple[bool, str]:
    """Test IMAP login against imap.gmail.com:993 (proxy-aware). Returns (ok, error_or_status)."""
    import imaplib
    addr = (email_addr or "").strip()
    pw = clean_app_password(app_password)
    if not addr or "@" not in addr:
        return False, "Enter a valid Google / Gmail email address."
    if len(pw) < 8:
        return False, "Enter your 16-character Google App Password."
    try:
        m = _open_imap_socket("imap.gmail.com", 993, timeout=18)
        try:
            m.login(addr, pw)
            m.select("INBOX", readonly=True)
            return True, f"Connected to {addr}"
        finally:
            try:
                m.logout()
            except Exception:
                pass
    except imaplib.IMAP4.error as e:
        raw = str(e)
        if "Application-specific password required" in raw or "Invalid credentials" in raw or "AUTHENTICATIONFAILED" in raw:
            return (
                False,
                "Google rejected that password. Make sure 2-Step Verification is enabled and paste a "
                "16-character Google App Password (not your regular Google password).",
            )
        return False, f"Gmail login failed: {raw}"
    except Exception as e:
        return False, f"Couldn't reach imap.gmail.com: {e}"


def save_local_account(
    email_addr: str,
    app_password: str = "",
    ical_url: str = "",
    verify_imap: bool = True,
) -> tuple[bool, str]:
    """Verify and store a Google account locally (0o600) for Gmail, Finance, and Calendar."""
    addr = (email_addr or "").strip()
    if not addr or "@" not in addr:
        return False, "Enter a valid Google / Gmail email address."
    rows = _read_local_raw()
    existing = next((r for r in rows if r["email"].lower() == addr.lower()), None)
    pw = clean_app_password(app_password) or (existing.get("app_password", "") if existing else "")
    ical = (ical_url or "").strip()
    if not ical and existing:
        ical = existing.get("ical_url", "")
    if ical and not (ical.startswith("https://") or ical.startswith("http://") or ical.startswith("webcal://")):
        return False, "Calendar iCal URL should start with https:// (from Google Calendar → Secret address in iCal format)."
    if ical.startswith("webcal://"):
        ical = "https://" + ical[len("webcal://"):]

    if verify_imap and pw:
        ok, msg = verify_app_password(addr, pw)
        if not ok:
            return False, msg
    elif verify_imap and not pw and not ical:
        return False, "Enter your 16-character Google App Password (or a Google Calendar iCal URL)."

    entry = {
        "email": addr,
        "app_password": pw,
        "ical_url": ical,
        "added_at": existing["added_at"] if existing and existing.get("added_at") else time.time(),
    }
    new_rows = [entry] + [r for r in rows if r["email"].lower() != addr.lower()]
    _write_local_raw(new_rows)
    try:
        import gcal
        gcal.invalidate_cache()
    except Exception:
        pass
    parts = []
    if pw:
        parts.append("Gmail")
    if ical:
        parts.append("Calendar")
    linked = " & ".join(parts) if parts else "Google account"
    return True, f"Connected {linked} ({addr})."


def remove_local_account(email_addr: str) -> bool:
    addr = (email_addr or "").strip().lower()
    rows = _read_local_raw()
    kept = [r for r in rows if r["email"].lower() != addr]
    if len(kept) == len(rows):
        return False
    _write_local_raw(kept)
    try:
        import gcal
        gcal.invalidate_cache()
    except Exception:
        pass
    return True


# ---------------------------------------------------------------------------
# Proxy-aware IMAP4_SSL (supports Clash / HTTP CONNECT proxies on macOS/Win/Linux)
# ---------------------------------------------------------------------------
def _detect_http_proxy() -> tuple[str, int, str] | None:
    """Return (host, port, basic_auth_b64) if an HTTP proxy is configured in env or macOS scutil."""
    raw = (
        os.environ.get("https_proxy")
        or os.environ.get("HTTPS_PROXY")
        or os.environ.get("http_proxy")
        or os.environ.get("HTTP_PROXY")
        or ""
    ).strip()
    if not raw and sys.platform == "darwin":
        try:
            out = subprocess.run(["scutil", "--proxy"], capture_output=True, text=True, timeout=1.5).stdout or ""
            en = re.search(r"HTTPSEnable\s*:\s*1", out)
            mh = re.search(r"HTTPSProxy\s*:\s*(\S+)", out)
            mp = re.search(r"HTTPSPort\s*:\s*(\d+)", out)
            if en and mh and mp:
                raw = f"http://{mh.group(1)}:{mp.group(1)}"
        except Exception:
            pass
    if not raw:
        return None
    if "://" not in raw:
        raw = "http://" + raw
    u = urllib.parse.urlparse(raw)
    if u.scheme not in ("http", "https") or not u.hostname or not u.port:
        return None
    auth = ""
    if u.username:
        cred = f"{urllib.parse.unquote(u.username)}:{urllib.parse.unquote(u.password or '')}"
        auth = base64.b64encode(cred.encode("utf-8")).decode("ascii")
    return u.hostname, int(u.port), auth


def _open_imap_socket(host: str = "imap.gmail.com", port: int = 993, timeout: float = 20):
    import imaplib
    import ssl

    proxy = _detect_http_proxy()
    if proxy:
        class _ProxyIMAP4_SSL(imaplib.IMAP4_SSL):
            """IMAP4_SSL over an HTTP CONNECT proxy tunnel."""

            def __init__(self, h: str, p: int, prx: tuple[str, int, str], to: float = 20):
                self._proxy = prx
                self._connect_timeout = to
                super().__init__(host=h, port=p, ssl_context=ssl.create_default_context(), timeout=to)

            def _create_socket(self, timeout=None):
                phost, pport, pauth = self._proxy
                t = timeout if timeout is not None else self._connect_timeout
                sock = socket.create_connection((phost, pport), timeout=t)
                try:
                    hdrs = [
                        f"CONNECT {self.host}:{self.port} HTTP/1.1",
                        f"Host: {self.host}:{self.port}",
                        "Proxy-Connection: Keep-Alive",
                    ]
                    if pauth:
                        hdrs.append(f"Proxy-Authorization: Basic {pauth}")
                    sock.sendall(("\r\n".join(hdrs) + "\r\n\r\n").encode("ascii"))
                    buf = b""
                    while b"\r\n\r\n" not in buf and len(buf) < 16384:
                        chunk = sock.recv(4096)
                        if not chunk:
                            break
                        buf += chunk
                    first = buf.split(b"\r\n", 1)[0].decode("latin1", errors="replace")
                    if " 200 " not in first and not first.endswith(" 200"):
                        raise OSError(f"Proxy CONNECT failed: {first}")
                    return self.ssl_context.wrap_socket(sock, server_hostname=self.host)
                except Exception:
                    try:
                        sock.close()
                    except Exception:
                        pass
                    raise

        try:
            return _ProxyIMAP4_SSL(host, port, proxy, to=timeout)
        except Exception:
            pass
    return imaplib.IMAP4_SSL(host, port=port, timeout=timeout)


# ---------------------------------------------------------------------------
# GNOME Online Accounts discovery (Linux only)
# ---------------------------------------------------------------------------
def _gdbus(path: str, method: str, timeout: float = 5) -> str:
    if not sys.platform.startswith("linux"):
        return ""
    try:
        return subprocess.check_output(
            _GOA + ["--object-path", path, "--method", method],
            text=True,
            timeout=timeout,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        return ""


def _list_goa_accounts() -> list[dict]:
    if not sys.platform.startswith("linux") or not shutil.which("gdbus"):
        return []
    found = []
    out = _gdbus("/org/gnome/OnlineAccounts", "org.freedesktop.DBus.ObjectManager.GetManagedObjects")
    for path in dict.fromkeys(re.findall(r"/org/gnome/OnlineAccounts/Accounts/account_[A-Za-z0-9_]+", out)):
        def prop(iface: str, name: str) -> str:
            try:
                return subprocess.check_output(
                    _GOA + ["--object-path", path, "--method", "org.freedesktop.DBus.Properties.Get", iface, name],
                    text=True, timeout=5, stderr=subprocess.DEVNULL)
            except Exception:
                return ""
        if "'google'" not in prop("org.gnome.OnlineAccounts.Account", "ProviderType"):
            continue
        if "true" in prop("org.gnome.OnlineAccounts.Account", "MailDisabled"):
            continue
        m = re.search(r"<'([^']+)'>", prop("org.gnome.OnlineAccounts.Mail", "EmailAddress"))
        if m:
            found.append({"kind": "goa", "path": path, "email": m.group(1)})
    return found


def _list_accounts() -> list[dict]:
    """Return all mail-capable Google accounts across local App Passwords, OAuth2, and GNOME Online Accounts."""
    found: list[dict] = []
    seen: set[str] = set()

    # 1. Locally configured Gmail App Password accounts (works on macOS, Windows, Linux)
    for r in _read_local_raw():
        em = r["email"]
        pw = clean_app_password(r.get("app_password", ""))
        if em and pw and em.lower() not in seen:
            found.append({"kind": "app_password", "email": em, "app_password": pw, "ical_url": r.get("ical_url", "")})
            seen.add(em.lower())

    # 2. Direct OAuth2 token if configured with mail scope
    try:
        import google_sync
        oa = google_sync.oauth_mail_account()
        if oa and oa.get("email") and oa["email"].lower() not in seen:
            found.append(oa)
            seen.add(oa["email"].lower())
    except Exception:
        pass

    # 3. GNOME Online Accounts on Linux
    for g in _list_goa_accounts():
        em = g["email"]
        if em.lower() not in seen:
            found.append(g)
            seen.add(em.lower())

    return found


def account(max_age: float = 60) -> dict | None:
    """First connected Google account with Mail access, or None."""
    if time.time() - _cache["t"] < max_age:
        return _cache["acct"]
    found = _list_accounts()
    acct = found[0] if found else None
    _cache.update(t=time.time(), acct=acct, all=found)
    return acct


def accounts(max_age: float = 60) -> list[dict]:
    """Every connected Google account with Mail access. The first is the primary account."""
    account(max_age)
    return list(_cache.get("all") or [])


def any_connected_email() -> str:
    """Return primary connected Google email (whether via Mail App Password, Calendar iCal, OAuth, or GOA)."""
    acct = account()
    if acct and acct.get("email"):
        return acct["email"]
    for r in _read_local_raw():
        if r.get("email"):
            return r["email"]
    try:
        import google_sync
        em = google_sync.connected_email()
        if em:
            return em
    except Exception:
        pass
    return ""


def _goa_token(acct: dict) -> str:
    out = _gdbus(acct["path"], "org.gnome.OnlineAccounts.OAuth2Based.GetAccessToken", timeout=15)
    m = re.search(r"\('([^']+)'", out)
    if not m:
        raise RuntimeError("GNOME couldn't give me a Google token. Open Settings → Online Accounts and "
                           "check the Google account still says it's signed in.")
    return m.group(1)


def _imap(acct: dict):
    kind = acct.get("kind") or ("goa" if acct.get("path") else "app_password")
    m = _open_imap_socket("imap.gmail.com", 993, timeout=20)
    if kind == "app_password":
        m.login(acct["email"], clean_app_password(acct["app_password"]))
        return m
    if kind == "oauth":
        import google_sync
        tok = google_sync.fresh_access_token()
        if not tok:
            raise RuntimeError("Google OAuth token expired — reconnect your Google account in Hub → Apps.")
        m.authenticate("XOAUTH2", lambda _: f"user={acct['email']}\x01auth=Bearer {tok}\x01\x01".encode())
        return m
    tok = _goa_token(acct)
    m.authenticate("XOAUTH2", lambda _: f"user={acct['email']}\x01auth=Bearer {tok}\x01\x01".encode())
    return m


def _dec(v: str | None) -> str:
    if not v:
        return ""
    try:
        return str(email.header.make_header(email.header.decode_header(v))).strip()
    except Exception:
        return v.strip()


def gmail_unread(limit: int = 5, query: str = "in:inbox is:unread category:primary") -> dict:
    """{'email', 'total', 'mails': [{'from', 'subject', 'date'}]} newest first. Read-only."""
    acct = account()
    if not acct:
        raise RuntimeError(NO_ACCOUNT_MSG)
    m = _imap(acct)
    try:
        m.select("INBOX", readonly=True)              # read-only: nothing gets marked as read
        typ, data = m.search(None, "X-GM-RAW", f'"{query}"')
        ids = data[0].split() if typ == "OK" and data and data[0] else []
        mails = []
        for mid in reversed(ids[-limit:]):
            typ, msg = m.fetch(mid, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
            if typ != "OK" or not msg or not isinstance(msg[0], tuple):
                continue
            h = email.message_from_bytes(msg[0][1])
            name, addr = email.utils.parseaddr(_dec(h.get("From")))
            mails.append({"from": name or addr, "subject": _dec(h.get("Subject")) or "(no subject)",
                          "date": _dec(h.get("Date"))})
        return {"email": acct["email"], "total": len(ids), "mails": mails}
    finally:
        try:
            m.logout()
        except Exception:
            pass


def gmail_save_draft(body: str, to: str = "", subject: str = "") -> str:
    """Put an email in Gmail's Drafts folder. Returns the account it went to. Never sends."""
    import imaplib
    acct = account()
    if not acct:
        raise RuntimeError(NO_ACCOUNT_MSG)
    msg = EmailMessage()
    msg["From"] = acct["email"]
    if to:
        msg["To"] = to
    msg["Subject"] = subject or ""
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg.set_content(body)
    m = _imap(acct)
    try:
        typ, _ = m.append('"[Gmail]/Drafts"', r"(\Draft)", imaplib.Time2Internaldate(time.time()),
                          msg.as_bytes())
        if typ != "OK":
            raise RuntimeError("Gmail didn't accept the draft.")
        return acct["email"]
    finally:
        try:
            m.logout()
        except Exception:
            pass
