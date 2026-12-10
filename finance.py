"""Delilah's money tracker: what goes out of and comes into your accounts, read from bank alert
emails, plus your subscriptions and when they're due.

How balances work
- You tell Delilah what's in an account ("I have 50k in Kuda", or the Finance page in the Hub).
- Every alert after that moves the balance: money out subtracts, money in adds.
- Alerts that state the balance (OPay, ProvidusUnity and most bank alerts) correct it outright,
  so the number heals itself even if an alert was missed.

Context
- Transfers between your own accounts (money sent to your own name) aren't counted as spending.
- Each transaction gets a category (food, transport, airtime & data, bills, subscriptions, savings,
  family & friends, fees...). If you recategorise one in the Hub, that person/merchant keeps it.
- Payments that repeat every month to the same place are spotted as subscriptions.

Privacy: Gmail is opened read-only; nothing is marked read, moved or deleted. Everything is stored
in delilah.db on this computer. Account numbers are kept as the last 4 digits only. Questions
about your money are answered by the local model only, never a cloud one."""
from __future__ import annotations

import datetime as dt
import email
import email.utils
import html
import re
import threading
import time

import store

# ------------------------------------------------------------------ banks & services
# sender domain -> (account key, display name)
BANKS = {
    "opay-nigeria.com": ("opay", "OPay"), "opayweb.com": ("opay", "OPay"), "opay-inc.com": ("opay", "OPay"),
    "kuda.com": ("kuda", "Kuda"), "kudabank.com": ("kuda", "Kuda"),
    "providusbank.com": ("providus", "ProvidusUnity"), "providusunitybank.com": ("providus", "ProvidusUnity"),
    "unitybankng.com": ("providus", "ProvidusUnity"),
    "wemabank.com": ("wema", "Wema / ALAT"), "alat.ng": ("wema", "Wema / ALAT"),
    "grey.co": ("grey", "Grey"), "raenest.com": ("raenest", "Raenest"),
    "gtbank.com": ("gtbank", "GTBank"), "gtco.com": ("gtbank", "GTBank"),
    "accessbankplc.com": ("access", "Access Bank"), "zenithbank.com": ("zenith", "Zenith Bank"),
    "ubagroup.com": ("uba", "UBA"), "firstbanknigeria.com": ("firstbank", "First Bank"),
    "firstbankgroup.com": ("firstbank", "First Bank"), "fidelitybank.ng": ("fidelity", "Fidelity Bank"),
    "sterling.ng": ("sterling", "Sterling Bank"), "fcmb.com": ("fcmb", "FCMB"),
    "moniepoint.com": ("moniepoint", "Moniepoint"), "palmpay.com": ("palmpay", "PalmPay"),
    "stanbicibtc.com": ("stanbic", "Stanbic IBTC"), "ecobank.com": ("ecobank", "Ecobank"),
    "unionbankng.com": ("union", "Union Bank"), "polarisbanklimited.com": ("polaris", "Polaris Bank"),
    "keystonebankng.com": ("keystone", "Keystone Bank"), "jaizbankplc.com": ("jaiz", "Jaiz Bank"),
    "getcarbon.co": ("carbon", "Carbon"), "fairmoney.io": ("fairmoney", "FairMoney"),
    "vbank.ng": ("vbank", "VBank"), "fcmbgroup.com": ("fcmb", "FCMB"), "piggyvest.com": ("piggyvest", "PiggyVest"),
    "cowrywise.com": ("cowrywise", "Cowrywise"),
}
# senders with their own wording: an investment wallet, and card receipts
SPECIAL = {
    "investbamboo.com": ("bamboo", "Bamboo"), "investbamboo.dev": ("bamboo", "Bamboo"),
    "paystack.com": ("paystack", "Paystack receipts"),
}
RECEIPT_WINDOW = 20 * 60      # a card receipt and the bank's own alert for it arrive within minutes of each other
# money-moving subjects (a bank's marketing mail never matches these)
_TX_SUBJ = re.compile(
    r"transfer successful|payment successful|transaction (?:notification|alert|successful|receipt)|"
    r"(?:credit|debit) (?:alert|transaction|notification)|wallet funding|card (?:transaction|deposit|debit)|"
    r"withdrawal successful|deposit (?:successful|received)|money received|you(?:'ve| have)? received|"
    r"airtime|data (?:purchase|recharge)|bill payment|e-?payment notification|txn alert|alert\s*[:-]", re.I)
_TX_SKIP = re.compile(r"failed|declined|reversed|reversal|unsuccessful|autosave failed|limit|inactive|"
                      r"security|sign(?:ed)? in|log ?in|device|statement|otp|verify|update", re.I)

# subscriptions and recurring bills, by sender
SUB_SENDERS = {
    "google.com": "Google One", "apple.com": "Apple", "itunes.com": "Apple", "netflix.com": "Netflix",
    "spotify.com": "Spotify", "youtube.com": "YouTube Premium", "openai.com": "ChatGPT", "anthropic.com": "Claude",
    "lovable.dev": "Lovable", "fly.io": "Fly.io", "apata.io": "Fly.io", "cloudflare.com": "Cloudflare",
    "canva.com": "Canva", "figma.com": "Figma", "notion.so": "Notion", "github.com": "GitHub",
    "vercel.com": "Vercel", "amazonaws.com": "AWS", "aws.amazon.com": "AWS", "getbumpa.com": "Bumpa",
    "airtel.ng": "Airtel bundle", "mtn.ng": "MTN bundle", "dstv.com": "DStv", "gotvafrica.com": "GOtv",
    "showmax.com": "Showmax", "primevideo.com": "Prime Video", "adobe.com": "Adobe", "microsoft.com": "Microsoft 365",
    "linear.app": "Linear", "supabase.com": "Supabase", "cursor.com": "Cursor", "midjourney.com": "Midjourney",
    "dropbox.com": "Dropbox", "zoom.us": "Zoom", "slack.com": "Slack", "duolingo.com": "Duolingo",
}
_SUB_SUBJ = re.compile(r"receipt|invoice|renew|subscription|trial|will end|billing|plan|charged|"
                       r"payment (?:received|successful|confirmation)|expir|bundle|your order", re.I)
_SUB_SKIP = re.compile(r"changelog|newsletter|webinar|update [a-z]+ 20\d\d|monthly build|tips|welcome|"
                       r"security alert|sign.?in|verify", re.I)

CATEGORIES = ["Food & groceries", "Transport & fuel", "Airtime & data", "Bills & utilities", "Subscriptions",
              "Savings & investments", "Family & friends", "Shopping", "Rent & home", "Fees & charges",
              "Work & business", "Transfers", "Income", "Own accounts", "Other"]
CAT_COLORS = {"Food & groceries": "#f59e0b", "Transport & fuel": "#38bdf8", "Airtime & data": "#a78bfa",
              "Bills & utilities": "#f472b6", "Subscriptions": "#818cf8", "Savings & investments": "#34d399",
              "Family & friends": "#fb7185", "Shopping": "#fbbf24", "Rent & home": "#2dd4bf",
              "Fees & charges": "#94a3b8", "Work & business": "#60a5fa", "Transfers": "#7c8aa0",
              "Income": "#22c55e", "Own accounts": "#64748b", "Other": "#9ca3af"}
_CAT_RULES = [
    ("Fees & charges", r"\b(fee|charges?|stamp duty|vat|sms alert|maintenance|commission|levy)\b"),
    ("Airtime & data", r"\b(airtime|data|recharge|mtn|airtel|glo|9mobile|t2|smile|spectranet)\b"),
    ("Bills & utilities", r"\b(ikedc|ekedc|aedc|phed|ibedc|kedco|eedc|electricity|prepaid|meter|nepa|power|"
                          r"lawma|water|waste|gotv|dstv|startimes|cable|tv|bills?)\b"),
    ("Subscriptions", r"\b(netflix|spotify|apple|google|youtube|chatgpt|openai|anthropic|claude|lovable|fly\.?io|"
                      r"cloudflare|canva|figma|notion|github|vercel|aws|showmax|prime video|adobe|microsoft|"
                      r"subscription|bumpa|cursor|midjourney)\b"),
    ("Transport & fuel", r"\b(bolt|uber|indrive|rida|taxify|fuel|petrol|diesel|filling station|total ?energies|"
                         r"mobil|oando|conoil|ardova|nnpc|brt|lagride|transport|ride|okada|keke|parking|toll)\b"),
    ("Food & groceries", r"\b(food|chicken republic|kfc|domino|pizza|burger|suya|restaurant|eatery|kitchen|"
                         r"canteen|shawarma|bukka|amala|grocer(?:y|ies)|shoprite|spar|market|chowdeck|glovo|"
                         r"jumia food|heyfood|bakery|bread|drinks?|lunch|dinner|breakfast|cafe|coffee)\b"),
    ("Savings & investments", r"\b(cowrywise|piggyvest|risevest|bamboo|trove|chaka|safebox|savings?|invest(?:ment)?|"
                              r"cooperative|thrift|ajo|esusu|stocks?|treasury)\b"),
    ("Rent & home", r"\b(rent|landlord|caretaker|agent fee|house|apartment|furniture|repairs?|plumber|"
                    r"electrician|gas refill|cooking gas)\b"),
    ("Shopping", r"\b(jumia|konga|temu|amazon|aliexpress|shein|mall|store|shop|supermarket|pos purchase|"
                 r"pos|web purchase|purchase)\b"),
    ("Work & business", r"\b(salary|invoice|client|contract|freelance|upwork|fiverr|payroll|vendor|supplier)\b"),
]
_CAT_RES = [(c, re.compile(p, re.I)) for c, p in _CAT_RULES]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS fin_accounts (
    key TEXT PRIMARY KEY,                 -- opay / kuda / grey:USD ...
    name TEXT NOT NULL,
    currency TEXT DEFAULT 'NGN',
    balance REAL,                         -- the balance you set (or the last one an alert stated)
    balance_at REAL DEFAULT 0,            -- when that balance was true
    balance_src TEXT DEFAULT '',          -- 'you' | 'alert'
    hidden INTEGER DEFAULT 0,
    low_alert REAL DEFAULT 0              -- warn when the balance drops below this
);
CREATE TABLE IF NOT EXISTS fin_tx (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account TEXT NOT NULL,
    ts REAL NOT NULL,
    direction TEXT NOT NULL,              -- 'out' | 'in'
    amount REAL NOT NULL,
    currency TEXT DEFAULT 'NGN',
    party TEXT DEFAULT '',                -- who / where
    narration TEXT DEFAULT '',
    category TEXT DEFAULT 'Other',
    balance_after REAL,                   -- when the alert states it
    source TEXT DEFAULT 'email',          -- 'email' | 'you'
    ref TEXT UNIQUE,                      -- email uid or bank reference: never counted twice
    own INTEGER DEFAULT 0,                -- between your own accounts: not spending
    created REAL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS fin_tx_ts ON fin_tx(ts);
CREATE TABLE IF NOT EXISTS fin_subs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    amount REAL,
    currency TEXT DEFAULT 'NGN',
    cycle TEXT DEFAULT 'monthly',         -- weekly | monthly | yearly
    next_due REAL,
    source TEXT DEFAULT 'email',          -- 'email' | 'pattern' | 'you'
    active INTEGER DEFAULT 1,
    last_seen REAL DEFAULT 0,
    note TEXT DEFAULT '',
    reminded_for REAL DEFAULT 0           -- the due date we last reminded you about
);
CREATE TABLE IF NOT EXISTS fin_rules (party TEXT PRIMARY KEY, category TEXT NOT NULL, own INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS fin_seen (uid INTEGER PRIMARY KEY, ts REAL);
CREATE TABLE IF NOT EXISTS fin_seen_more (  -- emails already read in your other mailboxes
    acct TEXT NOT NULL, uid INTEGER NOT NULL, ts REAL, PRIMARY KEY (acct, uid)
);
CREATE TABLE IF NOT EXISTS fin_sources (    -- senders you told Delilah to read money emails from
    sender TEXT PRIMARY KEY,              -- a domain (bank.com) or a whole address (alerts@bank.com)
    name TEXT NOT NULL,                   -- the account its transactions go under
    words TEXT DEFAULT '',                -- only emails whose subject has one of these (comma separated)
    created REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS fin_budgets (  -- a monthly spending limit for a category (naira)
    category TEXT PRIMARY KEY,
    amount REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS fin_goals (    -- something you're saving towards
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    target REAL NOT NULL,
    saved REAL DEFAULT 0,                 -- what you've put aside (ignored when an account is linked)
    currency TEXT DEFAULT 'NGN',
    due REAL,                             -- when you want it by (optional)
    account TEXT DEFAULT '',              -- a linked account: its balance is the amount saved
    created REAL DEFAULT 0
);
"""
_ready = False
_lock = threading.RLock()


def _ensure():
    global _ready
    if _ready:
        return
    with _lock, store.db() as con:
        con.executescript(_SCHEMA)
    _ready = True


# ------------------------------------------------------------------ parsing
_AMT = r"(?:₦|NGN|N(?=\s?\d)|\$|USD|£|GBP|€|EUR)\s?([\d,]+(?:\.\d{1,2})?)"
_CUR_OF = {"₦": "NGN", "NGN": "NGN", "N": "NGN", "$": "USD", "USD": "USD", "£": "GBP", "GBP": "GBP",
           "€": "EUR", "EUR": "EUR"}


def _money(s: str) -> tuple[float, str] | None:
    m = re.search(r"(₦|NGN|N(?=\s?\d)|\$|USD|£|GBP|€|EUR)\s?([\d,]+(?:\.\d{1,2})?)", s)
    if not m:
        return None
    try:
        return float(m.group(2).replace(",", "")), _CUR_OF[m.group(1)]
    except ValueError:
        return None


def _text(msg) -> str:
    """Readable text of an email (plain, else stripped HTML), whitespace collapsed."""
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
    if htm and (not plain or len(plain) < 80):
        t = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", " ", htm)
        t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</td>", " \n ", t)
        plain = html.unescape(re.sub(r"<[^>]+>", " ", t))
    plain = re.sub(r"https?://\S+", "", plain)
    plain = re.sub(r"[​-‏͏­﻿]+", "", plain)
    return " ".join(plain.replace("：", ":").split())[:4000]


_LABELS = (r"Name|Bank|Account Number|Account No\.?|Account Name|Amount|Transaction No\.?|Transaction Date|"
           r"Transaction ID|Transaction Type|Narrative|Narration|Description|Remarks?|Time|Date|Value Date|Reference|"
           r"Ref(?:erence)? No\.?|Available Balance|Ledger Balance|Balance|Merchant|Recipient|Sender|Beneficiary|"
           r"Branch|Currency|Fee|Charges?|Status|Session ID|Biller|Phone|Token|Units|Channel|Card|DISCLAIMER|"
           r"For further|Thank you|Kindly|Love,|The [A-Z][a-z]+ Team")


def _field(text: str, *labels: str) -> str:
    """Value after a label, up to the next label: works for 'Name: X Bank: Y' and 'Narrative X Time Y'."""
    for lb in labels:
        m = re.search(rf"\b(?:{lb})(?!\w)\s*[:\-]?\s*(.+?)(?=\s+(?:{_LABELS})(?!\w)|\s*$)", text)
        if m and m.group(1).strip(" :.-"):
            return m.group(1).strip(" :.-")[:120]
    return ""


def _nice(name: str) -> str:
    name = " ".join(name.replace("_", " ").split()).strip(" .,-")
    if name.isupper() or name.islower():
        name = " ".join(w.capitalize() if len(w) > 2 or w.lower() not in ("of", "and") else w.lower()
                        for w in name.lower().split())
    return name[:60]


def _owner_tokens() -> set[str]:
    v = store.get_setting("fin_owner", "")
    return {t for t in v.lower().split() if len(t) > 2}


def _learn_owner(text: str):
    m = re.search(r"\b(?:Dear|Hi|Hello)\s+([A-Za-z][A-Za-z .'-]{3,60}?)\s*[,!]", text)
    if m and not store.get_setting("fin_owner", ""):
        name = " ".join(m.group(1).split())
        if len(name.split()) >= 2:
            store.set_setting("fin_owner", name)


def is_own(party: str) -> bool:
    """A transfer to an account in your own name (e.g. OPay -> your Kuda)."""
    mine = _owner_tokens()
    toks = {t for t in re.split(r"[^a-z]+", (party or "").lower()) if len(t) > 2}
    return len(mine) >= 2 and len(mine & toks) >= 2


def categorise(direction: str, party: str, narration: str) -> str:
    _ensure()
    key = _party_key(party)
    if key:
        with store.db() as con:
            r = con.execute("SELECT category FROM fin_rules WHERE party=?", (key,)).fetchone()
        if r:
            return r["category"]
    if is_own(party):
        return "Own accounts"
    blob = f"{party} {narration}"
    for cat, rx in _CAT_RES:
        if rx.search(blob):
            if direction == "in" and cat not in ("Work & business", "Savings & investments"):
                continue
            return cat
    if direction == "in":
        return "Income"
    # a person's name (two or three words, no business words) -> family & friends
    if re.fullmatch(r"[A-Za-z'-]+(?:\s+[A-Za-z'-]+){1,3}", party or "") and not re.search(
            r"\b(ltd|limited|enterprises?|ventures|services|global|nig|plc|society|cooperative|stores?|"
            r"international|solutions|company|co|inc|bank)\b", party, re.I):
        try:
            if store.get_contact(party.split()[0]):
                return "Family & friends"
        except Exception:
            pass
        return "Transfers"
    return "Other"


def _party_key(party: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", (party or "").lower()).strip()[:60]


def _date_in(text: str) -> float | None:
    """'Transaction Date: Dec 6th, 2026 17:32:26' / 'Time Tue, Sep 8, 2026 at 3:48 AM' -> ts."""
    m = re.search(r"([A-Z][a-z]{2,8})\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d\d)(?:\s*(?:at\s*)?(\d{1,2}):(\d\d)(?::\d\d)?\s*([AP]M)?)?",
                  text)
    if not m:
        return None
    try:
        mon = dt.datetime.strptime(m.group(1)[:3], "%b").month
        h, mi = int(m.group(4) or 12), int(m.group(5) or 0)
        if m.group(6):
            h = h % 12 + (12 if m.group(6) == "PM" else 0)
        return dt.datetime(int(m.group(3)), mon, int(m.group(2)), h, mi).timestamp()
    except ValueError:
        return None


def parse_alert(bank_key: str, subject: str, text: str) -> dict | None:
    """One bank alert -> {direction, amount, currency, party, narration, balance_after, ref, ts?}."""
    s = f"{subject} . {text}"
    out = None
    # --- OPay: "Your transfer of ₦2,200.00 is successful. Your available balance is ₦492,648.79 ..."
    m = re.search(r"Your (transfer|payment|withdrawal) of\s*" + _AMT + r".*?(?:available balance is\s*" + _AMT + ")?",
                  text, re.I)
    if m and bank_key == "opay":
        amt = _money(text[m.start(): m.start() + 60])
        bal = re.search(r"available balance is\s*" + _AMT, text, re.I)
        party = _field(text, "Name", "Merchant", "Recipient", "Biller")
        bank = _field(text, "Bank")
        out = {"direction": "out", "amount": amt[0], "currency": amt[1],
               "party": _nice(party) or m.group(1).title(),
               "narration": f"{m.group(1).title()}{' to ' + _nice(bank) if bank else ''}",
               "balance_after": float(bal.group(1).replace(",", "")) if bal else None,
               "ref": _field(text, r"Transaction No\.", "Transaction ID", "Reference")}
    # --- Kuda: "You just sent ₦4,050.00 to Dayo Lydia Oladepo - Fuel." / "recharged X with ₦750" / "received ₦X from Y"
    if out is None and bank_key == "kuda":
        k = re.search(r"You just sent\s*" + _AMT + r"\s+to\s+(.+?)(?:\s+-\s+(.+?))?\.\s", text)
        if k:
            amt = _money(text[k.start(): k.start() + 40])
            out = {"direction": "out", "amount": amt[0], "currency": amt[1], "party": _nice(k.group(2)),
                   "narration": (k.group(3) or "").strip()}
        if out is None:
            k = re.search(r"You just (?:recharged|paid for|bought|paid)\s+(.+?)\s+with\s*" + _AMT, text)
            if k:
                amt = _money(text[k.start(1) + len(k.group(1)):])
                what = k.group(1)
                out = {"direction": "out", "amount": amt[0], "currency": amt[1],
                       "party": _nice(re.split(r"\s+\d{6,}|\s+-\s+", what)[0]), "narration": what}
        if out is None:
            body = re.sub(r"^\s*Transaction Notification\s+", "", text)
            k = re.search(r"([A-Z][A-Za-z'.-]+(?:\s+[A-Z][A-Za-z'.-]+){0,4})\s+just sent you\s*" + _AMT, body)
            if k:
                amt = _money(body[k.end(1):k.end(1) + 40])
                out = {"direction": "in", "amount": amt[0], "currency": amt[1], "party": _nice(k.group(1)),
                       "narration": "Received"}
        if out is None:
            k = re.search(r"You just (?:received|got)\s*" + _AMT + r"\s+from\s+(.+?)(?:\s+-\s+(.+?))?\.\s", text)
            if k:
                amt = _money(text[k.start(): k.start() + 40])
                out = {"direction": "in", "amount": amt[0], "currency": amt[1], "party": _nice(k.group(2)),
                       "narration": (k.group(3) or "").strip()}
        if out is None:
            k = re.search(r"You (?:just )?(?:spent|used your card for)\s*" + _AMT + r"\s+(?:at|on)\s+(.+?)\.\s", text)
            if k:
                amt = _money(text[k.start(): k.start() + 40])
                out = {"direction": "out", "amount": amt[0], "currency": amt[1], "party": _nice(k.group(2)),
                       "narration": "Card"}
    # --- the usual Nigerian bank alert: Credit/Debit ... Amount NGN 5.42 Narrative ... Available Balance NGN 5.42
    if out is None and re.search(r"\b(credit|debit|dr|cr)\b", s, re.I) and re.search(r"\bAmount\b", text, re.I):
        dirm = re.search(r"\b(credit|debit)\b", subject, re.I) or re.search(r"a\s+(credit|debit)\s+transaction|"
                                                                           r"\b(credit|debit)\s+(?:alert|transaction)",
                                                                           text, re.I)
        word = next((g for g in (dirm.groups() if dirm else ()) if g), "") if dirm else ""
        am = re.search(r"\bAmount\s*[:\-]?\s*" + _AMT, text, re.I)
        if word and am:
            amt = _money(text[am.start(): am.start() + 40])
            bal = re.search(r"(?:Available|Avail\.?|Current|Closing)\s+Bal(?:ance)?\s*[:\-]?\s*" + _AMT, text, re.I)
            narr = _field(text, "Narrative", "Narration", "Description", "Remarks?", "Details")
            out = {"direction": "in" if word.lower() == "credit" else "out", "amount": amt[0], "currency": amt[1],
                   "party": _nice(re.sub(r"^(?:TRF|TRANSFER|NIP|FT|MOB|USSD)[\s/:-]+(?:FROM|TO)?\s*", "", narr,
                                         flags=re.I))[:60],
                   "narration": narr,
                   "balance_after": float(bal.group(1).replace(",", "")) if bal else None,
                   "ref": _field(text, "Reference", "Ref(?:erence)? No", "Transaction ID")}
    # --- wallets (Grey, Raenest...): "Wallet Funding Successful", "Card Transaction Successful", "Withdrawal Successful"
    if out is None and re.search(r"funding|deposit|withdrawal|card transaction|payment received|money received|"
                                 r"you(?:'ve| have) received|sent", s, re.I):
        amt = _money(text) or _money(subject)
        if amt:
            inbound = bool(re.search(r"funding|deposit|received|credited", subject, re.I))
            party = _field(text, "Merchant", "Sender", "From", "Recipient", "Beneficiary", "To")
            out = {"direction": "in" if inbound else "out", "amount": amt[0], "currency": amt[1],
                   "party": _nice(party) or subject.split(" ")[0], "narration": subject[:80]}
    if out is None or not out.get("amount"):
        return None
    out.setdefault("balance_after", None)
    out.setdefault("ref", "")
    out["ts"] = _date_in(text)
    return out


def parse_subscription(name: str, subject: str, text: str, ts: float) -> dict | None:
    """A receipt / renewal / expiry email -> {name, amount, currency, next_due, cycle}."""
    if _SUB_SKIP.search(subject) or not _SUB_SUBJ.search(subject):
        return None
    amt = _money(text)
    cycle = "yearly" if re.search(r"\b(annual|yearly|per year|/yr|12 months)\b", text, re.I) else \
        "weekly" if re.search(r"\b(weekly|per week|7 days)\b", text, re.I) else "monthly"
    due = None
    for rx in (r"(?:renews?|renewal|next (?:billing|payment|charge)(?: date)?|will (?:be )?(?:charged|billed|renew)|"
               r"trial (?:will )?ends?|(?:will )?ends? on|expires?|expiry|due)\D{0,25}?([A-Z][a-z]{2,8}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+20\d\d)",
               r"(?:renews?|expires?|expiry|due)\D{0,25}?(\d{1,2}(?:st|nd|rd|th)?\s+[A-Z][a-z]{2,8},?\s+20\d\d)",
               r"(?:renews?|expires?|expiry|due)\D{0,25}?(\d{1,2}[/-]\d{1,2}[/-]20\d\d)"):
        m = re.search(rx, text, re.I)
        if m:
            due = _parse_day(m.group(1))
            if due:
                break
    paid = re.search(r"receipt|payment (?:received|successful|confirmation)|invoice|charged", subject, re.I)
    if due is None and paid and amt:
        days = {"weekly": 7, "monthly": 30.44, "yearly": 365.25}[cycle]
        due = ts + days * 86400
    if due is None and not amt:
        return None
    if amt and amt[0] <= 0:
        amt = None
    return {"name": name, "amount": amt[0] if amt else None, "currency": amt[1] if amt else "NGN",
            "next_due": due, "cycle": cycle}


def parse_bamboo(subject: str, text: str) -> dict | None:
    """Bamboo: money into and out of the wallet, and shares bought and sold with it. All of it is your own
    money moving, so none of it counts as spending or income."""
    m = re.search(r"successfully deposited\s*" + _AMT, text, re.I)
    if m and re.search(r"deposit", subject, re.I):
        amt = _money(text[m.start():m.start() + 60])
        return {"direction": "in", "amount": amt[0], "currency": amt[1], "party": "Bamboo wallet",
                "narration": "Wallet deposit"}
    if re.search(r"withdrawal was successful", subject, re.I):
        m = re.search(r"Amount:\s*" + _AMT, text, re.I)
        if m:
            amt = _money(text[m.start():m.start() + 40])
            dest = re.search(r"Destination:\s*([A-Za-z][\w .&-]{1,30}?)\s+(?:⏰|Time:)", text)
            where = _nice(dest.group(1)) if dest else ""
            return {"direction": "out", "amount": amt[0], "currency": amt[1], "party": where or "Withdrawal",
                    "narration": f"Withdrawal{' to ' + where if where else ''}"}
    m = re.search(r"order to (buy|sell)\s+([\d,.]+)\s+share\(s\) of\s+([A-Z0-9.]+).*?total price of\s*" + _AMT,
                  text, re.I | re.S)
    if m and re.search(r"was successful", subject, re.I):
        buy = m.group(1).lower() == "buy"
        amt = _money(text[m.start(4) - 4:m.start(4) + 30])
        n = m.group(2).rstrip("0").rstrip(".")
        return {"direction": "out" if buy else "in", "amount": amt[0], "currency": amt[1], "party": m.group(3),
                "narration": f"{'Bought' if buy else 'Sold'} {n} share{'s' if n != '1' else ''} of {m.group(3)}"}
    return None


def parse_receipt(subject: str, text: str) -> dict | None:
    """A Paystack receipt: "<merchant> received your payment of NGN 25,000.00"."""
    if not re.search(r"^receipt from", subject, re.I) or re.search(r"test transaction", text, re.I):
        return None
    m = re.search(r"([A-Za-z0-9][\w .,&'-]{1,60}?)\s+received your payment of\s*" + _AMT, text)
    if not m:
        return None
    amt = _money(text[m.end(1):m.end(1) + 60])
    who = re.sub(r"^.*(?:\.com|\.ng|\.co)\s+", "", m.group(1)).strip()      # drop the support address before it
    bank = re.search(r"\bBank\s+(.+?)\s+Account\b", text)
    ref = re.search(r"Reference\s+(\S+)", text)
    return {"direction": "out", "amount": amt[0], "currency": amt[1], "party": _nice(who),
            "narration": "Card payment" + (f" from {_nice(bank.group(1))[:40]}" if bank else ""),
            "ref": ref.group(1) if ref else ""}


_IN_WORDS = re.compile(r"received|credited|credit alert|deposit|refund|funded|funding|payout|paid you|"
                       r"sent you|cash ?back|dividend|interest", re.I)


def parse_generic(subject: str, text: str) -> dict | None:
    """A money email from a sender you added yourself: the usual alert formats first, then the first amount
    it mentions, counted as money in when it talks about receiving and money out otherwise."""
    p = parse_alert("other", subject, text)
    if p:
        return p
    amt = _money(subject) or _money(text)
    if not amt:
        return None
    party = _field(text, "Merchant", "Sender", "From", "Recipient", "Beneficiary", "To", "Name")
    return {"direction": "in" if _IN_WORDS.search(subject) or _IN_WORDS.search(text[:400]) else "out",
            "amount": amt[0], "currency": amt[1], "party": _nice(party), "narration": subject[:80],
            "balance_after": None, "ref": "", "ts": None}


# ------------------------------------------------------------------ your own senders
def sources() -> list[dict]:
    _ensure()
    with store.db() as con:
        return [dict(r) for r in con.execute("SELECT * FROM fin_sources ORDER BY name")]


def clean_sender(s: str) -> str:
    """'Alerts <alerts@Bank.com>', 'https://bank.com/' or 'bank.com' -> 'alerts@bank.com' / 'bank.com'."""
    s = (s or "").strip().lower()
    m = re.search(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", s)
    if m:
        return m.group(0)
    s = re.sub(r"^https?://", "", s).split("/")[0].lstrip("@").removeprefix("www.")
    return s if re.fullmatch(r"[\w-]+(\.[\w-]+)+", s) else ""


def add_source(sender: str, name: str, words: str = "") -> str:
    """Start reading money emails from this sender. Returns '' or what's wrong, in plain words."""
    _ensure()
    snd = clean_sender(sender)
    if not snd:
        return "That doesn't look like an email address or a website name, e.g. alerts@mybank.com or mybank.com."
    if not name.strip():
        return "Give it a name, e.g. the bank or app it comes from."
    words = ", ".join(w.strip().lower() for w in words.split(",") if w.strip())
    with _lock, store.db() as con:
        con.execute("INSERT OR REPLACE INTO fin_sources(sender, name, words, created) VALUES(?,?,?,?)",
                    (snd, name.strip(), words, time.time()))
    return ""


def delete_source(sender: str):
    _ensure()
    with _lock, store.db() as con:
        con.execute("DELETE FROM fin_sources WHERE sender=?", (sender,))


def _source_for(addr: str, dom: str) -> dict | None:
    for s in sources():
        snd = s["sender"]
        if snd == addr or ("@" not in snd and (dom == snd or dom.endswith("." + snd))):
            return s
    return None


def _drop_double_receipts():
    """A card receipt and the bank's alert for the same payment are one payment: keep the bank's."""
    with _lock, store.db() as con:
        con.execute(
            "DELETE FROM fin_tx WHERE source='receipt' AND EXISTS (SELECT 1 FROM fin_tx b WHERE b.source!='receipt' "
            "AND b.direction='out' AND b.amount=fin_tx.amount AND b.currency=fin_tx.currency "
            "AND ABS(b.ts - fin_tx.ts) <= ?)", (RECEIPT_WINDOW,))


def _parse_day(s: str) -> float | None:
    s = re.sub(r"(\d)(st|nd|rd|th)", r"\1", s.replace(".", "")).replace(",", "")
    for f in ("%b %d %Y", "%B %d %Y", "%d %b %Y", "%d %B %Y", "%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y"):
        try:
            return dt.datetime.strptime(" ".join(s.split()), f).replace(hour=9).timestamp()
        except ValueError:
            continue
    return None


# ------------------------------------------------------------------ store
def accounts(include_hidden: bool = False) -> list[dict]:
    """Every account with its current balance (your figure / the last stated one, moved by later alerts)."""
    _ensure()
    with store.db() as con:
        accs = [dict(r) for r in con.execute("SELECT * FROM fin_accounts ORDER BY name")]
        for a in accs:
            # the newest anchor: your own figure, or the last alert that stated a balance
            anchor_ts, bal = float(a["balance_at"] or 0), a["balance"]
            r = con.execute("SELECT ts, balance_after FROM fin_tx WHERE account=? AND balance_after IS NOT NULL "
                            "AND ts>? ORDER BY ts DESC LIMIT 1", (a["key"], anchor_ts)).fetchone()
            if r:
                anchor_ts, bal, a["balance_src"] = float(r["ts"]), float(r["balance_after"]), "alert"
            if bal is not None:
                for t in con.execute("SELECT direction, amount FROM fin_tx WHERE account=? AND ts>? AND currency=?",
                                     (a["key"], anchor_ts, a["currency"])):
                    bal += t["amount"] if t["direction"] == "in" else -t["amount"]
            a["current"] = bal
            a["as_of"] = anchor_ts
            a["last_tx"] = (con.execute("SELECT MAX(ts) FROM fin_tx WHERE account=?", (a["key"],)).fetchone()[0] or 0)
    return [a for a in accs if include_hidden or not a["hidden"]]


def _ensure_account(con, key: str, name: str, currency: str):
    con.execute("INSERT OR IGNORE INTO fin_accounts(key, name, currency) VALUES(?,?,?)", (key, name, currency))


def set_balance(key_or_name: str, amount: float, currency: str = "") -> dict | None:
    """You say what's in an account now; later alerts move it from here."""
    _ensure()
    acc = find_account(key_or_name)
    with _lock, store.db() as con:
        if acc is None:
            name = key_or_name.strip().title() or "Cash"
            key = re.sub(r"[^a-z0-9]+", "", name.lower()) or "cash"
            _ensure_account(con, key, name, currency or "NGN")
            acc = {"key": key}
        con.execute("UPDATE fin_accounts SET balance=?, balance_at=?, balance_src='you', hidden=0"
                    + (", currency=?" if currency else "") + " WHERE key=?",
                    (amount, time.time(), *( [currency] if currency else []), acc["key"]))
    return find_account(acc["key"])


def find_account(q: str) -> dict | None:
    q = (q or "").lower().strip()
    if not q:
        return None
    alias = {"alat": "wema", "providus": "providus", "unity": "providus", "gtb": "gtbank", "gt bank": "gtbank",
             "guaranty": "gtbank", "first bank": "firstbank", "monie point": "moniepoint", "palm pay": "palmpay",
             "o pay": "opay", "opie": "opay", "kudah": "kuda", "cuda": "kuda"}
    for k, v in alias.items():
        if k in q:
            q = v
    for a in accounts(include_hidden=True):
        if q == a["key"] or q in a["name"].lower() or a["key"] in q.replace(" ", ""):
            return a
    return None


def add_transaction(account: str, direction: str, amount: float, party: str = "", narration: str = "",
                    ts: float | None = None, currency: str = "NGN", ref: str = "", source: str = "you",
                    balance_after: float | None = None) -> int | None:
    _ensure()
    acc = find_account(account)
    key = acc["key"] if acc else re.sub(r"[^a-z0-9]+", "", account.lower()) or "cash"
    cat = categorise(direction, party, narration)
    own = 1 if cat == "Own accounts" else 0
    with _lock, store.db() as con:
        if acc is None:
            _ensure_account(con, key, account.title() or "Cash", currency)
        try:
            cur = con.execute("INSERT INTO fin_tx(account, ts, direction, amount, currency, party, narration, category, "
                              "balance_after, source, ref, own, created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                              (key, ts or time.time(), direction, float(amount), currency, party, narration, cat,
                               balance_after, source, ref or f"you:{time.time()}", own, time.time()))
            return cur.lastrowid
        except Exception:          # the same alert twice
            return None


def set_category(tx_id: int, category: str, remember: bool = True):
    """Recategorise a transaction; with remember, everything with that person/merchant follows."""
    _ensure()
    with _lock, store.db() as con:
        r = con.execute("SELECT party FROM fin_tx WHERE id=?", (tx_id,)).fetchone()
        own = 1 if category == "Own accounts" else 0
        con.execute("UPDATE fin_tx SET category=?, own=? WHERE id=?", (category, own, tx_id))
        if remember and r and _party_key(r["party"]):
            k = _party_key(r["party"])
            con.execute("INSERT OR REPLACE INTO fin_rules(party, category, own) VALUES(?,?,?)", (k, category, own))
            con.execute("UPDATE fin_tx SET category=?, own=? WHERE lower(party)=? OR party=?",
                        (category, own, r["party"].lower(), r["party"]))


def delete_transaction(tx_id: int):
    _ensure()
    with _lock, store.db() as con:
        con.execute("DELETE FROM fin_tx WHERE id=?", (tx_id,))


def transactions(since: float = 0, until: float = 0, direction: str = "", account: str = "", limit: int = 500,
                 search: str = "") -> list[dict]:
    _ensure()
    q, args = "SELECT * FROM fin_tx WHERE ts>=?", [since]
    if until:
        q += " AND ts<?"
        args.append(until)
    if direction:
        q += " AND direction=?"
        args.append(direction)
    if account:
        q += " AND account=?"
        args.append(account)
    if search:
        q += " AND (party LIKE ? OR narration LIKE ? OR category LIKE ?)"
        args += [f"%{search}%"] * 3
    q += " ORDER BY ts DESC LIMIT ?"
    args.append(limit)
    with store.db() as con:
        rows = [dict(r) for r in con.execute(q, args)]
    names = {a["key"]: a["name"] for a in accounts(include_hidden=True)}
    for r in rows:
        r["account_name"] = names.get(r["account"], r["account"].title())
    return rows


def totals(since: float, until: float = 0, currency: str = "NGN") -> dict:
    """Spent / received (own-account moves left out) and spending by category."""
    rows = [r for r in transactions(since, until, limit=100000) if r["currency"] == currency and not r["own"]]
    out = sum(r["amount"] for r in rows if r["direction"] == "out")
    inn = sum(r["amount"] for r in rows if r["direction"] == "in")
    cats: dict[str, float] = {}
    for r in rows:
        if r["direction"] == "out":
            cats[r["category"]] = cats.get(r["category"], 0) + r["amount"]
    people: dict[str, float] = {}
    for r in rows:
        if r["direction"] == "out" and r["party"]:
            people[r["party"]] = people.get(r["party"], 0) + r["amount"]
    return {"out": out, "in": inn, "net": inn - out, "count": len(rows),
            "by_category": sorted(cats.items(), key=lambda x: -x[1]),
            "top_parties": sorted(people.items(), key=lambda x: -x[1])[:8]}


# ------------------------------------------------------------------ budgets
BUDGET_CATEGORIES = [c for c in CATEGORIES if c not in ("Income", "Own accounts")]


def budgets(month_start: float | None = None) -> list[dict]:
    """Each monthly limit with what's been spent against it this month: amount, spent, left, pct (0..)."""
    _ensure()
    with store.db() as con:
        rows = [dict(r) for r in con.execute("SELECT category, amount FROM fin_budgets")]
    if not rows:
        return []
    spent = dict(totals(month_start if month_start is not None else period("this month")[0])["by_category"])
    for r in rows:
        r["spent"] = spent.get(r["category"], 0.0)
        r["left"] = r["amount"] - r["spent"]
        r["pct"] = r["spent"] / r["amount"] if r["amount"] else 0.0
    return sorted(rows, key=lambda r: -r["pct"])


def set_budget(category: str, amount: float):
    _ensure()
    with _lock, store.db() as con:
        con.execute("INSERT INTO fin_budgets(category, amount) VALUES(?,?) "
                    "ON CONFLICT(category) DO UPDATE SET amount=excluded.amount", (category, float(amount)))


def delete_budget(category: str):
    _ensure()
    with _lock, store.db() as con:
        con.execute("DELETE FROM fin_budgets WHERE category=?", (category,))


# ------------------------------------------------------------------ budget planner
# What each kind of spending is for. A template gives each group a share of your income; inside a
# group the money is divided the way you actually spend, so the plan fits your life, not an average one.
NEEDS = ["Food & groceries", "Transport & fuel", "Airtime & data", "Bills & utilities", "Rent & home",
         "Fees & charges", "Work & business"]
WANTS = ["Shopping", "Family & friends", "Subscriptions", "Transfers", "Other"]
_START_NEEDS = ["Food & groceries", "Transport & fuel", "Airtime & data", "Bills & utilities"]
_START_WANTS = ["Shopping", "Family & friends", "Subscriptions"]

# The five built-in templates. split = (needs %, wants %, put aside %) of the income the plan is built on.
BUDGET_TEMPLATES = [
    {"id": "balanced", "name": "Balanced", "tag": "50 / 30 / 20", "split": (50, 30, 20),
     "note": "Half for needs, under a third for wants, a fifth put aside. A steady plan for a normal month."},
    {"id": "saver", "name": "Save hard", "tag": "45 / 15 / 40", "split": (45, 15, 40),
     "note": "Needs covered, wants kept small, and two fifths put aside. For when you're saving towards something."},
    {"id": "lean", "name": "Lean month", "tag": "70 / 10 / 20", "split": (70, 10, 20),
     "note": "Essentials first and very little else. For a tight month or after a big expense."},
    {"id": "history", "name": "Like my last 3 months", "tag": "from your spending", "mode": "history",
     "note": "Each limit is what you usually spend there, with wants trimmed by a tenth. The gentlest way to start."},
    {"id": "irregular", "name": "Irregular income", "tag": "from your leanest month", "mode": "lowest", "split": (60, 20, 20),
     "note": "Built on your lowest-earning month of the last six, so a slow month never breaks it. "
             "Whatever you earn above that is extra to put aside."},
]
_TPL_KEY = "fin_budget_templates"       # {"hidden": [built-in ids], "custom": [{id, name, shares: {cat: %}, save: %}]}
_PLAN_KEY = "fin_budget_plan"           # {"name", "income", "save", "applied"}: the plan the limits came from


def month_history(months: int = 6) -> list[dict]:
    """The last `months` complete months, newest first: start, label, income, out, by_category (dict).
    Months with no transactions at all are left out."""
    first = dt.datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    out = []
    end = first
    for _ in range(months):
        start = (end - dt.timedelta(days=1)).replace(day=1)
        t = totals(start.timestamp(), end.timestamp())
        if t["count"]:
            out.append({"start": start.timestamp(), "label": start.strftime("%B"), "income": t["in"], "out": t["out"],
                        "by_category": dict(t["by_category"])})
        end = start
    return out


def spending_profile() -> dict:
    """What the planner knows about you: usual (average monthly spend per category over the last three
    months with data), income_avg (same months), income_low (leanest of the last six), months (how many
    months that rests on)."""
    hist = month_history(6)
    recent = hist[:3]
    usual: dict[str, float] = {}
    for m in recent:
        for c, v in m["by_category"].items():
            usual[c] = usual.get(c, 0.0) + v
    n = max(1, len(recent))
    earning = sorted(m["income"] for m in hist if m["income"] > 0)
    if earning:                                   # a month that caught almost nothing isn't a lean month, it's a gap
        floor = 0.3 * earning[len(earning) // 2]
        earning = [v for v in earning if v >= floor]
    return {"usual": {c: v / n for c, v in usual.items() if c in BUDGET_CATEGORIES},
            "income_avg": float(round(sum(m["income"] for m in recent) / n)) if recent else 0.0,
            "income_low": float(round(min(earning))) if earning else 0.0,
            "months": len(recent), "history": hist}


def _round_limit(v: float) -> float:
    """A limit you'd write down yourself: to the nearest 500 under 20k, 1,000 under 200k, 5,000 above."""
    step = 500 if v < 20000 else 1000 if v < 200000 else 5000
    return max(step, round(v / step) * step)


def _share_out(total: float, cats: list[str], usual: dict[str, float], fallback: list[str]) -> dict[str, float]:
    """Divide `total` between the categories of one group in proportion to what you usually spend on each.
    With no history, split evenly over a sensible starting set."""
    have = {c: usual[c] for c in cats if usual.get(c, 0) >= 500}
    if not have:
        have = {c: 1.0 for c in fallback}
    weight = sum(have.values())
    return {c: _round_limit(total * w / weight) for c, w in have.items() if total * w / weight >= 250}


def budget_templates() -> list[dict]:
    """The templates on offer: the built-in five you haven't removed, then your own."""
    cfg = _tpl_cfg()
    return ([dict(t, builtin=True) for t in BUDGET_TEMPLATES if t["id"] not in cfg["hidden"]]
            + [dict(t, builtin=False, tag="yours", mode="shares",
                    note=f"Your own plan: {len(t['shares'])} limits" + (f", {t['save']:.0f}% put aside." if t.get("save") else "."))
               for t in cfg["custom"]])


def _tpl_cfg() -> dict:
    import json
    try:
        cfg = json.loads(store.get_setting(_TPL_KEY, "") or "{}")
    except ValueError:
        cfg = {}
    return {"hidden": list(cfg.get("hidden") or []), "custom": list(cfg.get("custom") or [])}


def _tpl_save(cfg: dict):
    import json
    store.set_setting(_TPL_KEY, json.dumps(cfg))


def save_template(name: str, limits: dict[str, float], income: float, save: float = 0.0) -> str:
    """Keep a plan as your own template. It is stored as shares of income, so it still fits when your
    income changes. Returns "" or why it couldn't be saved."""
    name = " ".join((name or "").split())[:40]
    if not name:
        return "Give the template a name"
    if not limits or income <= 0:
        return "Add at least one limit and an income first"
    cfg = _tpl_cfg()
    taken = {t["name"].lower() for t in BUDGET_TEMPLATES} | {t["name"].lower() for t in cfg["custom"]}
    if name.lower() in taken:
        return "There is already a template with that name"
    cfg["custom"].append({"id": f"mine-{int(time.time() * 1000)}", "name": name,
                          "shares": {c: round(100 * v / income, 3) for c, v in limits.items() if v > 0},
                          "save": round(100 * save / income, 3)})
    _tpl_save(cfg)
    return ""


def remove_template(tid: str):
    """Take a template off the list: your own is deleted, a built-in one is hidden (restore_templates brings it back)."""
    cfg = _tpl_cfg()
    if any(t["id"] == tid for t in BUDGET_TEMPLATES):
        if tid not in cfg["hidden"]:
            cfg["hidden"].append(tid)
    else:
        cfg["custom"] = [t for t in cfg["custom"] if t["id"] != tid]
    _tpl_save(cfg)


def restore_templates():
    cfg = _tpl_cfg()
    cfg["hidden"] = []
    _tpl_save(cfg)


def hidden_templates() -> int:
    return len(_tpl_cfg()["hidden"])


def plan_from_template(tpl: dict, income: float, profile: dict | None = None) -> dict:
    """Turn a template into limits for you: {"limits": {category: amount}, "save": amount to put aside,
    "income": the income it is built on, "why": a line explaining the numbers}."""
    prof = profile or spending_profile()
    usual = prof["usual"]
    mode = tpl.get("mode", "split")
    if mode == "lowest" and prof["income_low"] > 0:
        income = prof["income_low"]
    if mode == "shares":
        limits = {c: _round_limit(income * pct / 100) for c, pct in tpl["shares"].items() if c in BUDGET_CATEGORIES}
        return {"limits": limits, "save": round(income * (tpl.get("save") or 0) / 100), "income": income,
                "why": "Your own template, scaled to this income."}
    if mode == "history":
        if not usual:
            return {"limits": {}, "save": 0.0, "income": income,
                    "why": "There isn't a full month of spending to copy yet. Pick another template, or add limits yourself."}
        limits = {c: _round_limit(v * (0.9 if c in WANTS else 1.0)) for c, v in usual.items() if v >= 1000}
        return {"limits": limits, "save": max(0.0, round(income - sum(limits.values()))), "income": income,
                "why": f"What you spent on average over your last {prof['months']} month{'s' if prof['months'] != 1 else ''}, "
                       "with wants trimmed by a tenth."}
    needs, wants, save = tpl["split"]
    limits = {**_share_out(income * needs / 100, NEEDS, usual, _START_NEEDS),
              **_share_out(income * wants / 100, WANTS, usual, _START_WANTS)}
    based = ("divided the way you usually spend" if any(usual.get(c, 0) >= 500 for c in limits)
             else "split evenly, as there is no spending history yet")
    why = f"{needs}% for needs and {wants}% for wants, {based}; {save}% put aside."
    if mode == "lowest" and prof["income_low"] > 0:
        why = f"Built on your leanest recent month ({fmt(income)}). " + why
    left = income - sum(limits.values())           # rounding the limits moves a little; what's put aside takes it up
    return {"limits": limits, "save": left if left >= 0 else round(income * save / 100), "income": income, "why": why}


def apply_plan(limits: dict[str, float], name: str = "", income: float = 0.0, save: float = 0.0):
    """Make these the monthly limits, replacing the ones there were."""
    import json
    _ensure()
    clean = {c: float(v) for c, v in limits.items() if c in BUDGET_CATEGORIES and v and v > 0}
    with _lock, store.db() as con:
        con.execute("DELETE FROM fin_budgets")
        con.executemany("INSERT INTO fin_budgets(category, amount) VALUES(?,?)", list(clean.items()))
    store.set_setting(_PLAN_KEY, json.dumps({"name": name, "income": float(income), "save": float(save),
                                             "applied": time.time()}))


def budget_plan() -> dict:
    """The plan the current limits came from ({} when they were added one by one)."""
    import json
    try:
        return json.loads(store.get_setting(_PLAN_KEY, "") or "{}")
    except ValueError:
        return {}


# ------------------------------------------------------------------ savings goals
def goals() -> list[dict]:
    """Savings goals with progress: saved_now (the linked account's balance, or what you've put aside), pct,
    to_go, and per_month (what it takes each month to get there by the date, when there is one)."""
    _ensure()
    with store.db() as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM fin_goals ORDER BY created")]
    if not rows:
        return []
    accs = {a["key"]: a for a in accounts(include_hidden=True)}
    now = time.time()
    for g in rows:
        acc = accs.get(g["account"] or "")
        g["account_name"] = acc["name"] if acc else ""
        g["saved_now"] = max(0.0, (acc["current"] or 0.0) if acc else (g["saved"] or 0.0))
        g["to_go"] = max(0.0, g["target"] - g["saved_now"])
        g["pct"] = min(1.0, g["saved_now"] / g["target"]) if g["target"] else 0.0
        g["done"] = g["to_go"] <= 0
        g["per_month"] = None
        if g["due"] and not g["done"]:
            months = max(1.0, (g["due"] - now) / (30.44 * 86400))
            g["per_month"] = g["to_go"] / months if g["due"] > now else None
    return rows


def save_goal(name: str, target: float, saved: float = 0.0, due: float | None = None, account: str = "",
              currency: str = "NGN", goal_id: int | None = None) -> int:
    _ensure()
    with _lock, store.db() as con:
        if goal_id:
            con.execute("UPDATE fin_goals SET name=?, target=?, saved=?, due=?, account=?, currency=? WHERE id=?",
                        (name, target, saved, due, account or "", currency, goal_id))
            return goal_id
        cur = con.execute("INSERT INTO fin_goals(name, target, saved, due, account, currency, created) "
                          "VALUES(?,?,?,?,?,?,?)", (name, target, saved, due, account or "", currency, time.time()))
        return cur.lastrowid


def add_to_goal(goal_id: int, amount: float):
    _ensure()
    with _lock, store.db() as con:
        con.execute("UPDATE fin_goals SET saved=MAX(0, COALESCE(saved, 0) + ?) WHERE id=?", (amount, goal_id))


def delete_goal(goal_id: int):
    _ensure()
    with _lock, store.db() as con:
        con.execute("DELETE FROM fin_goals WHERE id=?", (goal_id,))


# ------------------------------------------------------------------ subscriptions
def subscriptions(active_only: bool = True) -> list[dict]:
    _ensure()
    with store.db() as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM fin_subs" + (" WHERE active=1" if active_only else "")
                                             + " ORDER BY COALESCE(next_due, 9e18)")]
    now = time.time()
    for r in rows:     # roll a past due date forward by its cycle (it renewed)
        nd = r["next_due"]
        if nd:
            step = {"weekly": 7, "monthly": 30.44, "yearly": 365.25}.get(r["cycle"], 30.44) * 86400
            while nd < now - 86400:
                nd += step
            r["next_due"] = nd
            r["days_left"] = int((nd - now) // 86400) if nd >= now else 0
        else:
            r["days_left"] = None
    return sorted(rows, key=lambda r: r["next_due"] or 9e18)


def save_subscription(name: str, amount: float | None, currency: str = "NGN", cycle: str = "monthly",
                      next_due: float | None = None, source: str = "you", note: str = "", sub_id: int | None = None):
    _ensure()
    with _lock, store.db() as con:
        if sub_id:
            con.execute("UPDATE fin_subs SET name=?, amount=?, currency=?, cycle=?, next_due=?, note=?, active=1, "
                        "source=? WHERE id=?", (name, amount, currency, cycle, next_due, note, source, sub_id))
            return
        r = con.execute("SELECT * FROM fin_subs WHERE name=? COLLATE NOCASE", (name,)).fetchone()
        if r:
            if r["source"] == "you" and source != "you":       # your own entry wins over a guess
                con.execute("UPDATE fin_subs SET last_seen=? WHERE id=?", (time.time(), r["id"]))
                return
            if next_due and r["next_due"] and source != "you" and next_due < (r["next_due"] or 0):
                next_due = r["next_due"]                       # an older email arrived late
            con.execute("UPDATE fin_subs SET amount=COALESCE(?, amount), currency=?, cycle=?, "
                        "next_due=COALESCE(?, next_due), last_seen=?, source=? WHERE id=?",
                        (amount, currency, cycle, next_due, time.time(), source, r["id"]))
        else:
            con.execute("INSERT INTO fin_subs(name, amount, currency, cycle, next_due, source, last_seen, note) "
                        "VALUES(?,?,?,?,?,?,?,?)", (name, amount, currency, cycle, next_due, source, time.time(), note))


def delete_subscription(sub_id: int, forget: bool = True):
    """Remove it. With forget it stays switched off, so emails don't bring it back."""
    _ensure()
    with _lock, store.db() as con:
        if forget:
            con.execute("UPDATE fin_subs SET active=0 WHERE id=?", (sub_id,))
        else:
            con.execute("DELETE FROM fin_subs WHERE id=?", (sub_id,))


def detect_recurring():
    """Same place, similar amount, roughly a month apart, at least twice -> a subscription."""
    _ensure()
    since = time.time() - 200 * 86400
    rows = [r for r in transactions(since, direction="out", limit=100000) if not r["own"] and r["party"]]
    by: dict[str, list[dict]] = {}
    for r in rows:
        by.setdefault(_party_key(r["party"]), []).append(r)
    for _k, txs in by.items():
        if len(txs) < 2:
            continue
        txs.sort(key=lambda r: r["ts"])
        amts = [t["amount"] for t in txs]
        gaps = [(b["ts"] - a["ts"]) / 86400 for a, b in zip(txs, txs[1:])]
        monthly = [g for g in gaps if 26 <= g <= 35]
        if len(monthly) >= 1 and len(monthly) >= len(gaps) * 0.6 and max(amts) <= min(amts) * 1.25 \
                and txs[-1]["category"] in ("Subscriptions", "Bills & utilities", "Airtime & data", "Savings & investments",
                                            "Rent & home", "Other", "Transfers"):
            if txs[-1]["category"] in ("Transfers",) and len(monthly) < 2:
                continue
            save_subscription(txs[-1]["party"], txs[-1]["amount"], txs[-1]["currency"], "monthly",
                              txs[-1]["ts"] + 30.44 * 86400, source="pattern",
                              note=f"Paid {len(txs)} times from {txs[-1]['account'].title()}")


def due_soon(days: int = 3) -> list[dict]:
    return [s for s in subscriptions() if s["days_left"] is not None and s["days_left"] <= days]


# ------------------------------------------------------------------ Gmail scan (read-only)
def _domain_of(addr: str) -> str:
    return (addr or "").rsplit("@", 1)[-1].lower()


def _match_domain(dom: str, table: dict):
    for d, v in table.items():
        if dom == d or dom.endswith("." + d):
            return v
    return None


def mailboxes() -> list[dict]:
    """The Gmail accounts Delilah reads money emails from (every Google account in GNOME with Mail on)."""
    import google_account
    return google_account.accounts()


def sync(days: int = 3, on_new=None, since: float | None = None, progress=None) -> list[dict]:
    """Read finance emails (All Mail, read-only) from the last `days` days, or everything after `since`,
    in every mailbox. Returns the new transactions. progress(text) is told how far along it is."""
    import google_account
    _ensure()
    accts = google_account.accounts()
    if not accts:
        raise RuntimeError("No Google account with Mail is set up.")
    main = store.get_setting("fin_main_mailbox", "") or ""
    if not main:                       # the mailbox read so far keeps its record of what's been seen
        main = accts[0]["email"]
        store.set_setting("fin_main_mailbox", main)
    froms = sorted({d for d in BANKS} | {d for d in SUB_SENDERS} | {d for d in SPECIAL} | {x["sender"] for x in sources()})
    when = (f"after:{time.strftime('%Y/%m/%d', time.localtime(since - 86400))}" if since
            else f"newer_than:{int(days)}d")
    q = "{" + " ".join(f"from:{d}" for d in froms) + " subject:debit subject:credit subject:alert} " \
        f"{when} -category:promotions"
    new_tx, errors = [], []
    for acct in accts:
        try:
            new_tx += _sync_mailbox(acct, acct["email"] == main, q, progress)
        except Exception as e:
            errors.append(f"{acct['email']}: {e}")
            print(f"[money] couldn't read {acct['email']}: {e}", flush=True)
    if errors and len(errors) == len(accts):
        raise RuntimeError(errors[0])
    _drop_double_receipts()
    with store.db() as con:           # a receipt that turned out to be a double isn't new
        alive = {r[0] for r in con.execute("SELECT id FROM fin_tx")}
    new_tx = [t for t in new_tx if t.get("id") in alive]
    if new_tx:
        try:
            detect_recurring()
        except Exception as e:
            print(f"[money] recurring: {e}", flush=True)
    store.set_setting("fin_last_sync", str(time.time()))
    if on_new and new_tx:
        on_new(new_tx)
    return new_tx


def _sync_mailbox(acct: dict, is_main: bool, q: str, progress=None) -> list[dict]:
    import google_account
    from google_account import _dec
    who = acct["email"]
    m = google_account._imap(acct)
    new_tx = []
    try:
        typ, boxes = m.list()
        allmail = next((b.decode().split(' "/" ')[-1] for b in boxes or [] if b"\\All" in b), '"[Gmail]/All Mail"')
        m.select(allmail, readonly=True)
        typ, d = m.uid("SEARCH", None, f'X-GM-RAW "{q}"')
        uids = [int(x) for x in (d[0].split() if typ == "OK" and d and d[0] else [])]
        with store.db() as con:
            seen = {r[0] for r in (con.execute("SELECT uid FROM fin_seen") if is_main else
                                   con.execute("SELECT uid FROM fin_seen_more WHERE acct=?", (who,)))}
        todo = [u for u in uids if u not in seen]
        for i in range(0, len(todo), 40):
            if progress and len(todo) > 40:
                progress(f"reading {who}: {i} of {len(todo)} emails")
            chunk = todo[i:i + 40]
            typ, data = m.uid("FETCH", ",".join(map(str, chunk)), "(INTERNALDATE BODY.PEEK[])")
            for item in data or []:
                if not isinstance(item, tuple):
                    continue
                meta = item[0].decode("utf-8", "replace")
                mu = re.search(r"\bUID (\d+)", meta)
                if not mu:
                    continue
                uid = int(mu.group(1))
                msg = email.message_from_bytes(item[1])
                try:
                    ts = email.utils.parsedate_to_datetime(msg.get("Date")).timestamp()
                except Exception:
                    ts = time.time()
                frm = email.utils.parseaddr(_dec(msg.get("From")))[1].lower()
                subj = " ".join((_dec(msg.get("Subject")) or "").split())
                try:
                    got = _ingest(uid, _domain_of(frm), subj, _text(msg), ts, addr=frm,
                                  mail_ref=f"mail:{uid}" if is_main else f"mail:{who}:{uid}")
                    if got:
                        new_tx.append(got)
                except Exception as e:
                    print(f"[money] couldn't read an email ({subj[:40]}): {e}", flush=True)
                with store.db() as con:
                    if is_main:
                        con.execute("INSERT OR IGNORE INTO fin_seen(uid, ts) VALUES(?,?)", (uid, time.time()))
                    else:
                        con.execute("INSERT OR IGNORE INTO fin_seen_more(acct, uid, ts) VALUES(?,?,?)",
                                    (who, uid, time.time()))
    finally:
        try:
            m.logout()
        except Exception:
            pass
    return new_tx


def _record(key: str, name: str, p: dict, ts: float, ref: str, source: str = "email", own: bool | None = None,
            category: str = "") -> dict | None:
    """Save one parsed email as a transaction; None when it's already there."""
    cur = p["currency"]
    cat = category or categorise(p["direction"], p["party"], p["narration"])
    is_own = (cat == "Own accounts") if own is None else own
    with _lock, store.db() as con:
        _ensure_account(con, key, name, cur)
        try:
            c = con.execute(
                "INSERT INTO fin_tx(account, ts, direction, amount, currency, party, narration, category, "
                "balance_after, source, ref, own, created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (key, ts, p["direction"], p["amount"], cur, p["party"], p["narration"], cat,
                 p.get("balance_after"), source, ref, 1 if is_own else 0, time.time()))
        except Exception:
            return None
    return dict(p, id=c.lastrowid, account=key, account_name=name, category=cat, ts=ts)


def _ingest(uid: int, dom: str, subject: str, text: str, ts: float, addr: str = "", mail_ref: str = "") -> dict | None:
    mail_ref = mail_ref or f"mail:{uid}"
    special = _match_domain(dom, SPECIAL)
    if special and special[0] == "bamboo":
        p = parse_bamboo(subject, text)        # your own money moving in and out of investments
        return _record("bamboo", "Bamboo", p, ts, mail_ref, own=True, category="Own accounts") if p else None
    if special and special[0] == "paystack":
        p = parse_receipt(subject, text)
        if not p:
            return None
        with store.db() as con:                # the bank already told us about this payment
            twin = con.execute("SELECT 1 FROM fin_tx WHERE source!='receipt' AND direction='out' AND amount=? "
                               "AND currency=? AND ABS(ts-?)<=?", (p["amount"], p["currency"], ts, RECEIPT_WINDOW)).fetchone()
        if twin:
            return None
        return _record("paystack", "Paystack receipts", p, ts, f"paystack:{p['ref']}" if p.get("ref") else mail_ref,
                       source="receipt")
    mine = _source_for(addr, dom)
    if mine:
        words = [w for w in (mine["words"] or "").split(", ") if w]
        if _TX_SKIP.search(subject) or (words and not any(w in subject.lower() for w in words)):
            return None
        p = parse_generic(subject, text)
        if not p:
            return None
        key = re.sub(r"[^a-z0-9]+", "", mine["name"].lower()) or "other"
        cur = p["currency"]
        return _record(key if cur == "NGN" else f"{key}:{cur}", mine["name"] if cur == "NGN" else f"{mine['name']} ({cur})",
                       p, ts, f"{key}:{p['ref']}" if p.get("ref") else mail_ref)
    bank = _match_domain(dom, BANKS)
    if bank:
        _learn_owner(text)
        if _TX_SUBJ.search(subject) and not _TX_SKIP.search(subject):
            p = parse_alert(bank[0], subject, text)
            if p:
                cur = p["currency"]
                key = bank[0] if cur == "NGN" else f"{bank[0]}:{cur}"
                name = bank[1] if cur == "NGN" else f"{bank[1]} ({cur})"
                cat = categorise(p["direction"], p["party"], p["narration"])
                when = ts            # the email's own time is exact; the alert's text is in bank-local time
                with _lock, store.db() as con:
                    _ensure_account(con, key, name, cur)
                    ref = f"{bank[0]}:{p['ref']}" if p.get("ref") else mail_ref
                    try:
                        cur_ = con.execute(
                            "INSERT INTO fin_tx(account, ts, direction, amount, currency, party, narration, category, "
                            "balance_after, source, ref, own, created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (key, when, p["direction"], p["amount"], cur, p["party"], p["narration"], cat,
                             p["balance_after"], "email", ref, 1 if cat == "Own accounts" else 0, time.time()))
                    except Exception:
                        return None
                return dict(p, id=cur_.lastrowid, account=key, account_name=name, category=cat, ts=when)
        return None
    sub = _match_domain(dom, SUB_SENDERS)
    if sub:
        s = parse_subscription(sub, subject, text, ts)
        if s:
            save_subscription(s["name"], s["amount"], s["currency"], s["cycle"], s["next_due"], source="email")
    elif re.search(r"\b(debit|credit|transaction) alert\b", subject, re.I):
        # an alert from a bank we don't know by name: still try the common format
        p = parse_alert("other", subject, text)
        if p:
            name = re.sub(r"\.(com|ng|co)(\.ng)?$", "", dom.split("@")[-1]).split(".")[-1].title()
            add_transaction(name, p["direction"], p["amount"], p["party"], p["narration"], p.get("ts") or ts,
                            p["currency"], mail_ref, "email", p["balance_after"])
    return None


# ------------------------------------------------------------------ words
def fmt(amount: float | None, currency: str = "NGN", short: bool = False) -> str:
    if amount is None:
        return "—"
    sym = {"NGN": "₦", "USD": "$", "GBP": "£", "EUR": "€"}.get(currency, currency + " ")
    neg = amount < 0
    a = abs(amount)
    if short and a >= 1_000_000:
        s = f"{a / 1_000_000:.1f}m".replace(".0m", "m")
    elif short and a >= 10_000:
        s = f"{a / 1000:.0f}k"
    else:
        s = f"{a:,.2f}".rstrip("0").rstrip(".") if a % 1 else f"{a:,.0f}"
    return ("-" if neg else "") + sym + s


def say_amount(amount: float, currency: str = "NGN") -> str:
    """For speech: '₦4,050' reads fine; naira spelt out sounds better than the sign."""
    unit = {"NGN": "naira", "USD": "dollars", "GBP": "pounds", "EUR": "euros"}.get(currency, currency)
    a = round(amount) if amount >= 100 else round(amount, 2)
    return f"{a:,} {unit}" if isinstance(a, int) else f"{a:,.2f} {unit}"


def period(word: str) -> tuple[float, float, str]:
    """'today', 'yesterday', 'this week', 'last week', 'this month', 'last month', 'this year' -> (since, until, label)."""
    now = dt.datetime.now()
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    w = (word or "").lower()
    if "yesterday" in w:
        a = day0 - dt.timedelta(days=1)
        return a.timestamp(), day0.timestamp(), "yesterday"
    if "today" in w:
        return day0.timestamp(), 0, "today"
    if "last week" in w:
        a = day0 - dt.timedelta(days=day0.weekday() + 7)
        return a.timestamp(), (a + dt.timedelta(days=7)).timestamp(), "last week"
    if "week" in w:
        a = day0 - dt.timedelta(days=day0.weekday())
        return a.timestamp(), 0, "this week"
    if "last month" in w:
        first = day0.replace(day=1)
        prev = (first - dt.timedelta(days=1)).replace(day=1)
        return prev.timestamp(), first.timestamp(), "last month"
    if "year" in w:
        return day0.replace(month=1, day=1).timestamp(), 0, "this year"
    m = re.search(r"last (\d+) days", w)
    if m:
        return (day0 - dt.timedelta(days=int(m.group(1)) - 1)).timestamp(), 0, f"the last {m.group(1)} days"
    return day0.replace(day=1).timestamp(), 0, "this month"


BIG_ONE_OFF = 100_000


def snapshot() -> dict:
    """Everything a question about money might need, small enough for a local model."""
    accs = accounts()
    p0, _, _ = period("this month")
    lm0, lm1, _ = period("last month")
    now = time.time()
    day = dt.datetime.now().day
    this = totals(p0)
    last = totals(lm0, lm1)
    # last month up to the same day, for a fair comparison
    same_point = totals(lm0, lm0 + (now - p0))
    week = totals(period("this week")[0])
    today = totals(period("today")[0])
    # everyday spending (big one-offs like rent or a large transfer would distort a pace)
    month_rows = [r for r in transactions(p0, limit=100000) if r["direction"] == "out" and not r["own"]
                  and r["currency"] == "NGN"]
    big = sorted([r for r in month_rows if r["amount"] >= BIG_ONE_OFF], key=lambda r: -r["amount"])
    everyday = sum(r["amount"] for r in month_rows if r["amount"] < BIG_ONE_OFF)
    pace = everyday / max(1, day) * 30
    return {"everyday": everyday, "big_one_offs": big,"accounts": accs, "this_month": this, "last_month": last, "last_month_same_point": same_point,
            "this_week": week, "today": today, "projected_month_spend": pace,
            "subscriptions": subscriptions(), "recent": transactions(now - 14 * 86400, limit=25)}


def context_text() -> str:
    s = snapshot()
    lines = ["Accounts (current balance):"]
    total = 0.0
    for a in s["accounts"]:
        if a["current"] is None:
            lines.append(f"  {a['name']}: balance not set yet")
            continue
        if a["currency"] == "NGN":
            total += a["current"]
        lines.append(f"  {a['name']}: {fmt(a['current'], a['currency'])}")
    lines.append(f"  Total in naira: {fmt(total)}")
    for k, label in (("today", "Today"), ("this_week", "This week"), ("this_month", "This month"),
                     ("last_month_same_point", "Last month by this day"), ("last_month", "All of last month")):
        t = s[k]
        lines.append(f"{label}: spent {fmt(t['out'])}, received {fmt(t['in'])}")
    if s["this_month"]["by_category"]:
        lines.append("This month by category: " + ", ".join(f"{c} {fmt(v)}" for c, v in s["this_month"]["by_category"][:8]))
    if s["this_month"]["top_parties"]:
        lines.append("Paid most this month: " + ", ".join(f"{p} {fmt(v)}" for p, v in s["this_month"]["top_parties"][:6]))
    lines.append(f"Everyday spending this month (payments under {fmt(BIG_ONE_OFF)}): {fmt(s['everyday'])}; "
                 f"at that pace about {fmt(s['projected_month_spend'])} for the whole month")
    if s["big_one_offs"]:
        lines.append("Large one-off payments this month: " + ", ".join(
            f"{fmt(r['amount'])} to {r['party']} ({r['category']})" for r in s["big_one_offs"][:5]))
    if s["subscriptions"]:
        lines.append("Subscriptions: " + "; ".join(
            f"{x['name']} {fmt(x['amount'], x['currency']) if x['amount'] else ''} {x['cycle']}"
            + (f", due in {x['days_left']} days" if x["days_left"] is not None else "") for x in s["subscriptions"][:10]))
    try:
        bs = budgets()
        if bs:
            lines.append("Monthly budgets: " + "; ".join(
                f"{b['category']} {fmt(b['spent'])} spent of {fmt(b['amount'])}"
                + (f" (over by {fmt(-b['left'])})" if b["left"] < 0 else f" ({fmt(b['left'])} left)") for b in bs))
        gs = goals()
        if gs:
            lines.append("Savings goals: " + "; ".join(
                f"{g['name']} {fmt(g['saved_now'], g['currency'])} of {fmt(g['target'], g['currency'])}"
                + (f", by {time.strftime('%d %b %Y', time.localtime(g['due']))}" if g["due"] else "") for g in gs))
    except Exception:
        pass
    if s["recent"]:
        lines.append("Recent transactions:")
        for r in s["recent"][:15]:
            lines.append(f"  {time.strftime('%a %d %b', time.localtime(r['ts']))}: "
                         f"{'-' if r['direction'] == 'out' else '+'}{fmt(r['amount'], r['currency'])} "
                         f"{'to' if r['direction'] == 'out' else 'from'} {r['party'] or '?'} ({r['category']}, {r['account_name']})")
    return "\n".join(lines)


def answer(question: str, brain) -> str:
    """Free-form money questions, answered by the local model from your figures. Never a cloud model."""
    ctx = context_text()
    if brain is None:
        return ""
    msgs = [{"role": "system", "content":
             "You are Delilah, a calm, practical personal finance assistant. Answer the user's question using ONLY "
             "the figures below. Be brief (2-4 sentences, spoken aloud), use naira amounts like '45,000 naira', "
             "give one useful observation or suggestion when it helps, and say plainly when the data doesn't "
             "cover something. Own-account transfers are not spending.\n\n" + ctx},
            {"role": "user", "content": question}]
    with brain._acquire_lock(None, timeout=60):
        brain._ensure()
        out = brain.llm.create_chat_completion(messages=msgs, temperature=0.2, max_tokens=220)
        brain.last_used = time.time()
    raw = out["choices"][0]["message"]["content"] or ""
    ans = re.sub(r"<think>.*?</think>", "", raw, flags=re.S).strip()
    # spoken aloud: "₦7,106,571.43" -> "7,106,571 naira"
    ans = re.sub(r"(?:₦|NGN\s?)([\d,]+)(?:\.\d+)?", lambda m: f"{m.group(1)} naira", ans)
    return re.sub(r"\$([\d,]+)(?:\.\d+)?", lambda m: f"{m.group(1)} dollars", ans)


def parse_amount(s: str) -> float | None:
    """'50k', '50,000', '1.2m', '₦3,500.50', 'fifty thousand' -> number."""
    s = (s or "").lower().replace("naira", "").replace("₦", "").strip()
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(k|thousand|m|million|mil)?\b", s)
    if m:
        v = float(m.group(1).replace(",", ""))
        mult = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "mil": 1e6}.get(m.group(2) or "", 1)
        return v * mult
    words = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
             "eighty": 80, "ninety": 90, "hundred": 100}
    total, cur = 0.0, 0.0
    hit = False
    for w in re.findall(r"[a-z]+", s):
        if w in words:
            hit = True
            cur = cur * 100 if w == "hundred" and cur else cur + words[w] if w != "hundred" else 100
        elif w in ("thousand", "k"):
            total += max(cur, 1) * 1000
            cur = 0
        elif w in ("million", "m"):
            total += max(cur, 1) * 1e6
            cur = 0
    return total + cur if hit else None
