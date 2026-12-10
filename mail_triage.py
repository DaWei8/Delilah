"""Delilah's inbox: unread Gmail sorted into Urgent / Important / Updates / Casual / Nonsense.

- fetch: reads the last few days of unread mail through the Google account in GNOME Online
  Accounts (see google_account.py). The mailbox is opened read-only; nothing is marked read,
  moved or deleted in Gmail. The categories live only in Delilah's own database (delilah.db).
- sort: Gmail's own tabs (Promotions, Social, Updates) and labels (Important, Starred), mailing-
  list headers, contacts and plain keyword rules. No language model, so it stays fast on this CPU.
  When you move an email to another category in the Hub, Delilah remembers that for the sender.
- watch: a background thread keeps an IMAP IDLE connection open, so Gmail tells Delilah about a
  new email the moment it arrives. Each new email is sorted and handed to `on_new`.
"""
from __future__ import annotations

import email
import email.utils
import html
import re
import select
import threading
import time

import config
import store

CATEGORIES = ["urgent", "important", "updates", "casual", "nonsense"]
LABELS = {"urgent": "Urgent", "important": "Important", "updates": "Updates",
          "casual": "Casual", "nonsense": "Nonsense"}
COLORS = {"urgent": "#f2637e", "important": "#f2b84b", "updates": "#38bdf8",
          "casual": "#34d399", "nonsense": "#94a3b8"}

WINDOW_DAYS = int(getattr(config, "MAIL_WINDOW_DAYS", 3))

_SCHEMA = """
CREATE TABLE IF NOT EXISTS mail (
    uid INTEGER PRIMARY KEY,
    thrid TEXT DEFAULT '',
    ts REAL DEFAULT 0,
    from_name TEXT DEFAULT '',
    from_addr TEXT DEFAULT '',
    subject TEXT DEFAULT '',
    snippet TEXT DEFAULT '',
    gm_cat TEXT DEFAULT '',        -- primary / promotions / social / updates / forums
    labels TEXT DEFAULT '',
    bulk INTEGER DEFAULT 0,        -- has List-Unsubscribe / Precedence: bulk
    category TEXT DEFAULT 'casual',
    reason TEXT DEFAULT '',
    unread INTEGER DEFAULT 1,
    read_out INTEGER DEFAULT 0,    -- Delilah has read it to you
    announced INTEGER DEFAULT 0,   -- Delilah spoke up about it when it arrived
    added_at REAL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS mail_ts ON mail(ts);
CREATE TABLE IF NOT EXISTS mail_rules (       -- your corrections: sender (or @domain) -> category
    sender TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    updated_at REAL NOT NULL
);
"""
_ready = False
_db_lock = threading.Lock()


def _ensure():
    global _ready
    if _ready:
        return
    with _db_lock, store.db() as con:
        con.executescript(_SCHEMA)
    _ready = True


# ---------------------------------------------------------------------- sorting rules
_URGENT_RE = re.compile(
    r"\b(urgent|asap|immediately|right away|action required|action needed|respond by|reply by|"
    r"final notice|final reminder|overdue|past due|payment (?:failed|declined|due today)|card (?:was )?declined|"
    r"account (?:will be )?(?:suspended|locked|closed)|security alert|suspicious|unusual (?:sign.?in|activity|login)|"
    r"new (?:device )?(?:sign.?in|log.?in)|(?:sign.?in|log.?in) detected|someone (?:has )?(?:tried|signed)|password (?:was )?changed|deadline (?:is )?(?:today|tomorrow)|"
    r"due (?:today|tomorrow)|expires? (?:today|tomorrow|in \d+ hours?)|time.sensitive|emergency|"
    r"interview (?:today|tomorrow)|meeting (?:today|in \d+))\b", re.I)
_SPAMMY_RE = re.compile(
    r"(\d+\s?% off|\bsale\b|\bdeals?\b|\bdiscount|\bcoupon|\bpromo\b|\boffer\b|\bfree shipping|\bwebinar|"
    r"\blast chance\b|\blimited time|\bwin\b|\bgiveaway|\bblack friday|\bcyber monday|\bnewsletter|"
    r"\bunlock\b|\bupgrade (?:now|today)|\bdon'?t miss|\bchallenge\b|\bexclusive\b|\bbonus\b|\blow prices?\b|"
    r"\bnew arrivals?\b|\bjust (?:landed|arrived)\b|\byour picks\b|\bsomething new\b|\bshop (?:now|the)\b|"
    r"\bbest.?sellers?\b|\bflash\b|\bclearance\b|\bwe miss you\b|\bcome back\b)", re.I)
_UPDATE_RE = re.compile(
    r"\b(receipt|invoice|order|shipped|delivered|delivery|tracking|statement|confirm(?:ation|ed)|"
    r"verification code|one.time (?:code|password)|otp|sign.?in code|your code|alert|notification|"
    r"reminder|job alert|jobs? (?:for you|in)|application|transaction|credited|debited|payment received|"
    r"subscription|renewal|password reset|reset your password|welcome to)\b", re.I)
_NOREPLY_RE = re.compile(r"^(no.?reply|do.?not.?reply|notifications?|alerts?|mailer|info|news|newsletter|"
                         r"updates?|hello|team|support|marketing|jobs?|digest)[@+.\-_]", re.I)


def _rules() -> dict:
    _ensure()
    with store.db() as con:
        return {r["sender"]: r["category"] for r in con.execute("SELECT sender, category FROM mail_rules")}


def _contact_emails() -> set:
    out = set()
    try:
        import json
        with store.db() as con:
            for r in con.execute("SELECT profile_json FROM contacts"):
                try:
                    e = (json.loads(r["profile_json"] or "{}").get("email") or "").strip().lower()
                except Exception:
                    e = ""
                if e:
                    out.add(e)
    except Exception:
        pass
    return out


def classify(m: dict, rules: dict | None = None, contacts: set | None = None) -> tuple[str, str]:
    """(category, reason) for one mail dict (from_addr, subject, snippet, gm_cat, labels, bulk)."""
    rules = _rules() if rules is None else rules
    contacts = _contact_emails() if contacts is None else contacts
    addr = (m.get("from_addr") or "").lower()
    dom = "@" + addr.split("@")[-1] if "@" in addr else ""
    if addr in rules:
        return rules[addr], "you sorted this sender"
    if dom and dom in rules:
        return rules[dom], f"you sorted {dom}"
    subj = m.get("subject") or ""
    head = f"{subj}\n{(m.get('snippet') or '')[:400]}"
    labels = m.get("labels") or ""
    gm = m.get("gm_cat") or "primary"
    bulk = bool(m.get("bulk"))
    known = addr in contacts
    if gm == "promotions":
        return "nonsense", "Gmail Promotions"
    if (bulk and _SPAMMY_RE.search(head)) or (_SPAMMY_RE.search(subj) and "\\Important" not in labels):
        return "nonsense", "marketing"
    # mailing lists only count as urgent when the subject line itself says so
    hit = _URGENT_RE.search(subj if bulk else head)
    if hit:
        return "urgent", f"says “{hit.group(0).lower()}”"
    if known:
        return "important", "from one of your contacts"
    if "\\Starred" in labels:
        return "important", "starred"
    if gm == "social":
        return "casual", "Gmail Social"
    if gm in ("updates", "forums") or _NOREPLY_RE.search(addr) or bulk:
        if _UPDATE_RE.search(head) or gm == "updates" or _NOREPLY_RE.search(addr):
            return "updates", "automatic notice"
        return "casual", "mailing list"
    if "\\Important" in labels:
        return "important", "a person wrote to you, and Gmail marked it important"
    if _UPDATE_RE.search(subj):
        return "updates", "automatic notice"
    return "casual", "personal email"


_SYSTEM_APPS = re.compile(r"\b(delilah|gnome|settings|software|updates?|files|nautilus|power|battery|network|"
                          r"bluetooth|disks?|terminal|screenshot|firefox|chrome|brave|calendar|clocks?)\b", re.I)


def _contact_names() -> set:
    try:
        with store.db() as con:
            return {r[0].strip().lower() for r in con.execute("SELECT name FROM contacts") if r[0]}
    except Exception:
        return set()


_GROUP_RE = re.compile(r"^[^:\n]{1,48}?\u200e?:\s")       # WhatsApp group lines look like "Ada‎: text"
_CALL_RE = re.compile(r"^(missed |incoming )?(voice|video) call\b|\bmissed call\b", re.I)


def message_key(app: str, sender: str) -> str:
    return f"msg:{(app or '').strip().lower()}:{(sender or '').strip().lower()}"


def classify_message(row: dict, rules: dict | None = None, names: set | None = None) -> tuple[str, str]:
    """(category, reason) for an app notification / chat message, on the same scale as email."""
    import notifications as nt
    rules = _rules() if rules is None else rules
    names = _contact_names() if names is None else names
    app, sender = row.get("app") or "", row.get("sender") or row.get("summary") or ""
    k = message_key(app, sender)
    if k in rules:
        return rules[k], "you sorted this sender"
    ka = message_key(app, "*")
    if ka in rules:
        return rules[ka], f"you sorted {app}"
    text = f"{row.get('summary', '')} {row.get('body', '')}"
    social = nt.is_social_app(app, row.get("summary", ""), row.get("body", ""))
    low = sender.strip().lower()
    known = bool(low and (low in names or any(n and (n == low or low.startswith(n + " ")) for n in names)))
    if nt.content_urgent(row) or (row.get("urgency") in ("urgent", "very_urgent") and not known):
        return "urgent", "the message sounds urgent"
    if social:
        body = (row.get("body") or "").strip()
        if _CALL_RE.search(body):
            return "important", "a call"
        if _GROUP_RE.match(body):
            return "casual", "group chat"
        if known:
            return "important", "from one of your contacts"
        if _SPAMMY_RE.search(text):
            return "nonsense", "marketing"
        return "casual", "chat message"
    if _SPAMMY_RE.search(text):
        return "nonsense", "marketing"
    return "updates", "app or system notice"


def message_source(row: dict) -> str:
    """'messages' (people / chat apps) or 'alerts' (apps and the system)."""
    import notifications as nt
    return "messages" if nt.is_social_app(row.get("app", ""), row.get("summary", ""), row.get("body", "")) \
        else "alerts"


def set_rule(sender: str, category: str):
    """Remember your correction: every email from `sender` (an address or '@domain') goes to `category`."""
    _ensure()
    sender = sender.strip().lower()
    if category not in CATEGORIES or not sender:
        return
    with _db_lock, store.db() as con:
        con.execute("INSERT INTO mail_rules(sender, category, updated_at) VALUES(?,?,?) "
                    "ON CONFLICT(sender) DO UPDATE SET category=excluded.category, updated_at=excluded.updated_at",
                    (sender, category, time.time()))
        if sender.startswith("@"):
            con.execute("UPDATE mail SET category=?, reason=? WHERE from_addr LIKE ?",
                        (category, f"you sorted {sender}", "%" + sender))
        else:
            con.execute("UPDATE mail SET category=?, reason='you sorted this sender' WHERE lower(from_addr)=?",
                        (category, sender))


# ---------------------------------------------------------------------- reading from Gmail
def _text_of(msg) -> str:
    """Readable text of a (possibly truncated) message: text/plain, else stripped HTML."""
    plain, htm = "", ""
    for part in (msg.walk() if msg.is_multipart() else [msg]):
        ct = part.get_content_type()
        if ct not in ("text/plain", "text/html") or part.get_filename():
            continue
        try:
            raw = part.get_payload(decode=True) or b""
            txt = raw.decode(part.get_content_charset() or "utf-8", "replace")
        except Exception:
            continue
        if ct == "text/plain" and not plain:
            plain = txt
        elif ct == "text/html" and not htm:
            htm = txt
    if not plain and htm:
        t = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", " ", htm)
        t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", t)
        plain = html.unescape(re.sub(r"<[^>]+>", " ", t))
    plain = re.sub(r"(?m)^>.*$", "", plain)                       # quoted replies
    plain = re.sub(r"\[(?:image|cid)[^\]]*\]", " ", plain, flags=re.I)
    plain = re.sub(r"https?://\S+", "", plain)                     # tracking links are noise when read out
    plain = re.sub(r"[​-‏͏­﻿]+", "", plain)
    return " ".join(plain.split())[:600]


_FETCH_ITEMS = ("(X-GM-THRID X-GM-LABELS INTERNALDATE BODY.PEEK[HEADER.FIELDS "
                "(FROM SUBJECT LIST-UNSUBSCRIBE PRECEDENCE CONTENT-TYPE CONTENT-TRANSFER-ENCODING MIME-VERSION)] BODY.PEEK[TEXT]<0.12000>)")


def _parse_fetch(data) -> list[dict]:
    """IMAP FETCH response -> [{uid, thrid, labels, ts, header bytes, text bytes}]."""
    out, cur = [], None
    for item in data:
        if isinstance(item, tuple):
            meta = item[0].decode("utf-8", "replace")
            mu = re.search(r"\bUID (\d+)", meta)
            if mu and (cur is None or cur.get("uid") != int(mu.group(1))):
                cur = {"uid": int(mu.group(1)), "header": b"", "text": b""}
                out.append(cur)
            if cur is None:
                continue
            mt = re.search(r"X-GM-THRID (\d+)", meta)
            if mt:
                cur["thrid"] = mt.group(1)
            ml = re.search(r"X-GM-LABELS \(([^)]*)\)", meta)
            if ml:
                cur["labels"] = ml.group(1)
            md = re.search(r'INTERNALDATE "([^"]+)"', meta)
            if md:
                try:
                    cur["ts"] = email.utils.parsedate_to_datetime(md.group(1)).timestamp()
                except Exception:
                    pass
            if "HEADER.FIELDS" in meta:
                cur["header"] = item[1]
            elif "BODY[TEXT]" in meta:
                cur["text"] = item[1]
    return out


def _search(m, crit: str) -> list[int]:
    typ, d = m.uid("SEARCH", None, crit)
    return [int(x) for x in d[0].split()] if typ == "OK" and d and d[0] else []


def _gm_search(m, raw: str, uids: list[int] | None = None) -> list[int]:
    crit = (f"UID {','.join(map(str, uids))} " if uids else "") + f'X-GM-RAW "{raw}"'
    return _search(m, crit)


def _fetch_uids(m, uids: list[int]) -> list[dict]:
    """Fetch, parse and sort these UIDs (already selected INBOX)."""
    if not uids:
        return []
    cats = {}
    for gm in ("promotions", "social", "updates", "forums"):
        for u in _gm_search(m, f"category:{gm}", uids):
            cats[u] = gm
    rows = []
    for i in range(0, len(uids), 25):
        chunk = uids[i:i + 25]
        typ, data = m.uid("FETCH", ",".join(map(str, chunk)), _FETCH_ITEMS)
        if typ == "OK":
            rows.extend(_parse_fetch(data))
    rules, contacts = _rules(), _contact_emails()
    mails = []
    for r in rows:
        h = email.message_from_bytes(r["header"] or b"")
        from google_account import _dec
        name, addr = email.utils.parseaddr(_dec(h.get("From")))
        body = email.message_from_bytes((r["header"] or b"") + b"\r\n" + (r["text"] or b""))
        mail = {
            "uid": r["uid"], "thrid": r.get("thrid", ""), "ts": r.get("ts") or time.time(),
            "from_name": (name or addr.split("@")[0] or "Someone").strip().strip('"'),
            "from_addr": addr.lower(),
            "subject": " ".join((_dec(h.get("Subject")) or "(no subject)").split()),
            "snippet": _text_of(body),
            "gm_cat": cats.get(r["uid"], "primary"),
            "labels": r.get("labels", ""),
            "bulk": int(bool(h.get("List-Unsubscribe")) or (h.get("Precedence") or "").lower() in ("bulk", "list")),
        }
        mail["category"], mail["reason"] = classify(mail, rules, contacts)
        mails.append(mail)
    return mails


def _save(mails: list[dict]) -> list[dict]:
    """Insert mails not seen before. Returns only the new ones."""
    _ensure()
    new = []
    now = time.time()
    with _db_lock, store.db() as con:
        for x in mails:
            if con.execute("SELECT 1 FROM mail WHERE uid=?", (x["uid"],)).fetchone():
                continue
            con.execute("INSERT INTO mail(uid, thrid, ts, from_name, from_addr, subject, snippet, gm_cat, labels, "
                        "bulk, category, reason, unread, added_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,1,?)",
                        (x["uid"], x["thrid"], x["ts"], x["from_name"], x["from_addr"], x["subject"],
                         x["snippet"], x["gm_cat"], x["labels"], x["bulk"], x["category"], x["reason"], now))
            new.append(x)
    return new


def _mark_unread_set(unread_uids: list[int]):
    """Emails you've since opened in Gmail (or that left the inbox) drop off Delilah's list."""
    _ensure()
    cutoff = time.time() - WINDOW_DAYS * 86400
    with _db_lock, store.db() as con:
        con.execute("UPDATE mail SET unread=0 WHERE unread=1")
        for i in range(0, len(unread_uids), 400):
            chunk = unread_uids[i:i + 400]
            con.execute(f"UPDATE mail SET unread=1 WHERE uid IN ({','.join('?' * len(chunk))})", chunk)
        con.execute("DELETE FROM mail WHERE ts < ?", (cutoff - 14 * 86400,))


def sync(m=None) -> list[dict]:
    """Bring delilah.db up to date with Gmail's unread inbox (last WINDOW_DAYS days).
    Returns the emails that weren't known before. Read-only on Gmail's side."""
    import google_account
    own = m is None
    if own:
        acct = google_account.account()
        if not acct:
            raise RuntimeError("No Google account with Mail is set up in GNOME Online Accounts.")
        m = google_account._imap(acct)
        m.select("INBOX", readonly=True)
    try:
        unread = _gm_search(m, f"in:inbox is:unread newer_than:{WINDOW_DAYS}d")
        _ensure()
        with store.db() as con:
            known = {r[0] for r in con.execute("SELECT uid FROM mail")}
        todo = [u for u in unread if u not in known][-150:]
        new = _save(_fetch_uids(m, todo))
        _mark_unread_set(unread)
        return new
    finally:
        if own:
            try:
                m.logout()
            except Exception:
                pass


def inbox(limit: int = 300, category: str = "", unread_only: bool = True) -> list[dict]:
    """Stored emails, newest first."""
    _ensure()
    q = "SELECT * FROM mail WHERE 1=1"
    args: list = []
    if unread_only:
        q += " AND unread=1"
    if category:
        q += " AND category=?"
        args.append(category)
    q += " ORDER BY ts DESC LIMIT ?"
    args.append(limit)
    with store.db() as con:
        return [dict(r) for r in con.execute(q, args)]


def counts(rows: list[dict] | None = None) -> dict:
    rows = inbox() if rows is None else rows
    c = {k: 0 for k in CATEGORIES}
    for r in rows:
        c[r["category"]] = c.get(r["category"], 0) + 1
    return c


def mark(uids: list[int], **fields):
    _ensure()
    if not uids or not fields:
        return
    sets = ", ".join(f"{k}=?" for k in fields)
    with _db_lock, store.db() as con:
        con.execute(f"UPDATE mail SET {sets} WHERE uid IN ({','.join('?' * len(uids))})",
                    list(fields.values()) + list(uids))


def gmail_url(row: dict) -> str:
    """Link that opens this email's conversation in Gmail."""
    import google_account
    acct = google_account.account() or {}
    th = row.get("thrid") or ""
    frag = f"#all/{int(th):x}" if th.isdigit() else "#inbox"
    who = f"?authuser={acct['email']}" if acct.get("email") else ""
    return f"https://mail.google.com/mail/{who}{frag}"


def when(ts: float) -> str:
    d = time.time() - ts
    if d < 60:
        return "now"
    if d < 3600:
        return f"{int(d // 60)}m"
    if d < 86400:
        return f"{int(d // 3600)}h"
    return f"{int(d // 86400)}d"


def recent_messages(hours: float = 24.0) -> list[dict]:
    """Recent app notifications as conversations, each with a category (newest first)."""
    import notifications as nt
    cutoff = time.time() - hours * 3600
    rows = [r for r in store.list_notifications_index(limit=600)
            if float(r.get("ts") or 0) >= cutoff and (r.get("app") or "").lower() != "delilah"]
    rules, names = _rules(), _contact_names()
    order = {c: i for i, c in enumerate(CATEGORIES)}
    out = []
    for g in nt.group_notifications(rows):
        best = min((classify_message(dict(r, urgency=g["urgency"] if r is g["items"][0] else r.get("urgency")),
                                     rules, names) for r in g["items"][:5]),
                   key=lambda cr: order[cr[0]])
        g["category"], g["reason"] = best
        g["source"] = message_source(g["items"][0])
        out.append(g)
    return out


def overlay_info(rows: list[dict] | None = None, current: int | None = None, reading: bool = False,
                 title: str = "", with_messages: bool | None = None) -> dict:
    """Compact data for the overlay's Inbox view: email plus recent messages (unless rows are given)."""
    if with_messages is None:
        with_messages = rows is None
    rows = inbox() if rows is None else rows
    order = {c: i for i, c in enumerate(CATEGORIES)}
    top = sorted([r for r in rows if r["category"] != "nonsense"],
                 key=lambda r: (order[r["category"]], -r["ts"]))
    if current is not None and not any(r["uid"] == current for r in top[:6]):
        cur = next((r for r in rows if r["uid"] == current), None)
        if cur:
            top = [cur] + [r for r in top if r["uid"] != current]
    info = {
        "total": len(rows), "counts": counts(rows), "current": current, "reading": reading,
        "title": title, "updated": time.time(),
        "mails": [{"uid": r["uid"], "cat": r["category"], "from": r["from_name"], "subject": r["subject"],
                   "ts": r["ts"], "when": when(r["ts"]), "url": gmail_url(r)} for r in top[:6]],
    }
    if with_messages:
        try:
            groups = recent_messages(12)
        except Exception:
            groups = []
        for g in groups:
            info["counts"][g["category"]] = info["counts"].get(g["category"], 0) + 1
        info["total"] += len(groups)
        info["messages"] = len(groups)
        items = [{"uid": f"m{g['items'][0].get('id')}", "cat": g["category"], "ts": g["latest_ts"],
                  "from": g["name"] if g["app"].lower() in g["name"].lower() else f"{g['name']} · {g['app'].split()[0]}",
                  "subject": " ".join((g["items"][0].get("body") or g["items"][0].get("summary") or "").split()),
                  "when": when(g["latest_ts"]), "url": None} for g in groups if g["category"] != "nonsense"]
        merged = sorted(info["mails"] + items, key=lambda m: (order[m["cat"]], -m.get("ts", 0)))
        if current is not None:
            merged.sort(key=lambda m: m["uid"] != current)
        info["mails"] = merged[:6]
    return info


# ---------------------------------------------------------------------- live watcher
class MailWatcher(threading.Thread):
    """Keeps an IMAP IDLE connection to Gmail open; calls on_new(list_of_new_mails) as they arrive.
    Reconnects every ~20 minutes for a fresh GNOME token, and backs off when offline."""

    IDLE_SEC = 9 * 60
    RECONNECT_SEC = 20 * 60

    def __init__(self, on_new, on_change=None):
        super().__init__(daemon=True, name="mail-watch")
        self.on_new = on_new
        self.on_change = on_change or (lambda: None)
        self._stop = threading.Event()
        self.last_error = ""
        self.connected = False

    def stop(self):
        self._stop.set()

    def run(self):
        import google_account
        backoff = 15
        first = True
        while not self._stop.is_set():
            acct = google_account.account(max_age=300)
            if not acct:
                self._stop.wait(300)
                continue
            m = None
            try:
                m = google_account._imap(acct)
                m.select("INBOX", readonly=True)
                self.connected, self.last_error, backoff = True, "", 15
                new = sync(m)
                # the very first sync after start-up is the backlog, not "just arrived"
                if new and not first:
                    self.on_new(new)
                first = False
                self.on_change()
                t_conn = time.time()
                while not self._stop.is_set() and time.time() - t_conn < self.RECONNECT_SEC:
                    self._idle(m)
                    new = sync(m)
                    if new:
                        self.on_new(new)
                    self.on_change()
            except Exception as e:
                self.last_error = str(e)[:200]
                print(f"[mail] watcher: {self.last_error}", flush=True)
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 600)
            finally:
                self.connected = False
                if m is not None:
                    try:
                        m.logout()
                    except Exception:
                        pass

    def _idle(self, m):
        """Wait (up to IDLE_SEC) until Gmail reports a change on the inbox."""
        tag = m._new_tag()
        m.send(tag + b" IDLE\r\n")
        resp = m.readline()
        if not resp.startswith(b"+"):
            raise RuntimeError(f"IDLE refused: {resp[:80]!r}")
        sock = m.sock
        deadline = time.time() + self.IDLE_SEC
        while not self._stop.is_set() and time.time() < deadline:
            pending = getattr(sock, "pending", lambda: 0)()
            if not pending:
                r, _, _ = select.select([sock], [], [], min(5.0, max(0.1, deadline - time.time())))
                if not r:
                    continue
            line = m.readline()
            if not line:
                raise ConnectionError("Gmail closed the connection")
            if re.match(rb"\* \d+ (EXISTS|EXPUNGE|FETCH)", line):
                time.sleep(1.0)          # let a burst of changes land, then look once
                break
        m.send(b"DONE\r\n")
        while True:
            line = m.readline()
            if not line:
                raise ConnectionError("Gmail closed the connection")
            if line.startswith(tag):
                break
