"""Gmail through the Google account already signed in to GNOME (Settings → Online Accounts).

The same login the Google Calendar card uses also covers Gmail, so Delilah doesn't need a
separate sign-in for it. GNOME hands out a short-lived access token; Delilah uses it with Gmail's
IMAP server to:
  - read: the newest unread mail in your Primary inbox (opened read-only, nothing is marked read)
  - draft: save an email into your Gmail Drafts folder. She never sends; you send it from Gmail.

YouTube isn't covered (GNOME's Google login has no YouTube permission); it still uses one Google
sign-in inside Delilah's own browser.
"""
from __future__ import annotations

import email
import email.header
import email.utils
import imaplib
import re
import subprocess
import time
from email.message import EmailMessage

_GOA = ["gdbus", "call", "--session", "--dest", "org.gnome.OnlineAccounts"]
_cache: dict = {"t": 0.0, "acct": None}


def _gdbus(path: str, method: str, timeout: float = 5) -> str:
    try:
        return subprocess.check_output(_GOA + ["--object-path", path, "--method", method],
                                       text=True, timeout=timeout, stderr=subprocess.DEVNULL)
    except Exception:
        return ""


def account(max_age: float = 60) -> dict | None:
    """{'path', 'email'} of the first GNOME Google account with Mail switched on, or None."""
    if time.time() - _cache["t"] < max_age:
        return _cache["acct"]
    found = _list_accounts()
    acct = found[0] if found else None
    _cache.update(t=time.time(), acct=acct, all=found)
    return acct


def accounts(max_age: float = 60) -> list[dict]:
    """Every GNOME Google account with Mail switched on, as [{'path', 'email'}]. The first is the main one."""
    account(max_age)
    return list(_cache.get("all") or [])


def _list_accounts() -> list[dict]:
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
            found.append({"path": path, "email": m.group(1)})
    return found


def _token(acct: dict) -> str:
    out = _gdbus(acct["path"], "org.gnome.OnlineAccounts.OAuth2Based.GetAccessToken", timeout=15)
    m = re.search(r"\('([^']+)'", out)
    if not m:
        raise RuntimeError("GNOME couldn't give me a Google token. Open Settings → Online Accounts and "
                           "check the Google account still says it's signed in.")
    return m.group(1)


def _imap(acct: dict) -> imaplib.IMAP4_SSL:
    tok = _token(acct)
    m = imaplib.IMAP4_SSL("imap.gmail.com", timeout=20)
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
        raise RuntimeError("No Google account with Mail is set up in GNOME Online Accounts.")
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
    acct = account()
    if not acct:
        raise RuntimeError("No Google account with Mail is set up in GNOME Online Accounts.")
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
