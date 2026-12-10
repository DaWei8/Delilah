"""32+ parameter Contact Knowledge Base, system/VCF/CSV importers, and KB indexing.

Each contact stores a structured JSON profile (32 standard fields across 5 groups
plus arbitrary user-added custom fields) in `store.contacts.profile_json` and is
synced to `~/.config/delilah/contacts_kb/<slug>.md` so `kb.py` indexes it for
semantic + full-text search.
"""
import paths
import csv
import json
import re
import sqlite3
from pathlib import Path

import store

CONTACTS_KB_DIR = paths.config("contacts_kb")
IGNORED_SENDERS_PATH = paths.config("ignored_senders.json")

# 32 standard parameters across 5 groups
CONTACT_SCHEMA: list[tuple[str, list[tuple[str, str, str]]]] = [
    ("Identity", [
        ("full_name", "Full name", "e.g. Sarah Johnson"),
        ("nickname", "Nickname / alias", "e.g. Sar"),
        ("pronouns", "Pronouns", "e.g. she/her, he/him, they/them"),
        ("gender", "Gender", "e.g. female, male, non-binary"),
        ("birthday", "Birthday", "e.g. May 14 or 1996-05-14"),
        ("age_group", "Age / generation", "e.g. late 20s"),
        ("languages", "Languages spoken", "e.g. English, Yoruba"),
    ]),
    ("Relationship", [
        ("relationship", "Relationship", "e.g. coworker, close friend, sister"),
        ("closeness", "Closeness", "e.g. inner circle, close, acquaintance"),
        ("how_we_met", "How we met", "e.g. university, work at Acme"),
        ("first_met_date", "Known since", "e.g. 2021"),
        ("family_ties", "Family / mutual ties", "e.g. married to Alex, sister of Tunde"),
        ("shared_groups", "Shared groups / teams", "e.g. Backend Team, Book Club"),
    ]),
    ("Contact & Location", [
        ("email", "Email", "e.g. sarah@example.com"),
        ("phone", "Phone", "e.g. +1 555 010 2030"),
        ("alt_phone", "Alt phone / handle", "e.g. @sarahj on Telegram"),
        ("city", "City", "e.g. Lagos, London"),
        ("country", "Country", "e.g. Nigeria, UK"),
        ("address", "Street address", "e.g. 14 Victoria Island"),
        ("timezone", "Timezone", "e.g. WAT (UTC+1)"),
    ]),
    ("Work & Background", [
        ("company", "Company / org", "e.g. Paystack"),
        ("job_title", "Job title / role", "e.g. Staff Engineer"),
        ("industry", "Industry", "e.g. Fintech, AI"),
        ("skills", "Expertise / skills", "e.g. distributed systems, Python"),
        ("education", "Education / alma mater", "e.g. University of Lagos"),
        ("website", "Website / LinkedIn", "e.g. https://linkedin.com/in/..."),
    ]),
    ("Personal & Preferences", [
        ("interests", "Interests & hobbies", "e.g. photography, chess, jazz"),
        ("likes", "Likes / favorites", "e.g. matcha, sci-fi books"),
        ("dislikes", "Dislikes / pet peeves", "e.g. late-night calls"),
        ("communication_style", "Communication style", "e.g. casual, direct, memes"),
        ("topics_to_avoid", "Topics to avoid", "e.g. politics"),
        ("gift_ideas", "Gift ideas", "e.g. mechanical keyboard switches"),
    ]),
]

ALL_FIELD_KEYS = [k for _, fields in CONTACT_SCHEMA for k, _, _ in fields]


def load_profile(row: dict) -> dict:
    """Return merged dict of standard fields + 'extra' dict from a contacts row."""
    raw = row.get("profile_json") or "{}"
    try:
        data = json.loads(raw) if isinstance(raw, str) else dict(raw)
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("full_name", row.get("name", ""))
    if row.get("relationship") and not data.get("relationship"):
        data["relationship"] = row["relationship"]
    if row.get("birthday") and not data.get("birthday"):
        data["birthday"] = row["birthday"]
    if row.get("notes") and not data.get("notes"):
        data["notes"] = row["notes"]
    if not isinstance(data.get("extra"), dict):
        data["extra"] = {}
    return data


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
    return s or "contact"


def index_contact(row: dict) -> Path:
    """Write a contact's structured KB markdown file and register CONTACTS_KB_DIR in kb.py."""
    CONTACTS_KB_DIR.mkdir(parents=True, exist_ok=True)
    prof = load_profile(row)
    name = (prof.get("full_name") or row.get("name") or "Unknown").strip()
    lines = [f"# Contact: {name}"]
    for group, fields in CONTACT_SCHEMA:
        g_lines = []
        for key, label, _ in fields:
            val = str(prof.get(key) or "").strip()
            if val:
                g_lines.append(f"- {label}: {val}")
        if g_lines:
            lines.append(f"\n## {group}")
            lines.extend(g_lines)
    if prof.get("notes"):
        lines.append(f"\n## Notes\n{prof['notes']}")
    extra = prof.get("extra") or {}
    if extra:
        lines.append("\n## Custom Fields")
        for k, v in extra.items():
            if str(v).strip():
                lines.append(f"- {k}: {v}")

    out_path = CONTACTS_KB_DIR / f"{_slug(name)}.md"
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _ensure_kb_indexed()
    return out_path


def _ensure_kb_indexed():
    try:
        import kb
        CONTACTS_KB_DIR.mkdir(parents=True, exist_ok=True)
        sources = {s["path"]: s["id"] for s in kb.list_sources()}
        p_str = str(CONTACTS_KB_DIR)
        if p_str not in sources:
            kb.add_source(p_str)
        else:
            kb.reindex_source(sources[p_str])
    except Exception:
        pass


def remove_contact_kb(name: str):
    p = CONTACTS_KB_DIR / f"{_slug(name)}.md"
    if p.exists():
        p.unlink(missing_ok=True)
        _ensure_kb_indexed()


def _norm_key(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def _contact_aliases(row: dict, prof: dict) -> list[str]:
    """Return all known names/aliases/handles for a contact."""
    vals: list[str] = []
    for raw in (
        row.get("name"),
        prof.get("full_name"),
        prof.get("alt_phone"),
    ):
        if raw and str(raw).strip():
            vals.append(str(raw).strip())
    nick = str(prof.get("nickname") or "").strip()
    if nick:
        for part in re.split(r"[,;/|]+", nick):
            if part.strip():
                vals.append(part.strip())
    for a in (prof.get("aliases") or []):
        if str(a).strip():
            vals.append(str(a).strip())
    for h in (prof.get("social_handles") or {}).values():
        if str(h).strip():
            vals.append(str(h).strip())
    return vals


def resolve_contact(query: str) -> dict | None:
    """Resolve a person by name, full_name, nickname, alias, or social handle (case/punctuation-insensitive)."""
    q = (query or "").strip()
    if not q:
        return None
    row = store.get_contact(q)
    if row:
        return row
    q_low = q.lower()
    q_norm = _norm_key(q)
    if not q_norm:
        return None
    contacts = store.list_contacts(500)
    # 1) Exact match on any alias / handle (raw or normalized)
    for c in contacts:
        prof = load_profile(c)
        for cand in _contact_aliases(c, prof):
            if cand.lower() == q_low or _norm_key(cand) == q_norm:
                return c
    # 2) Initials / prefix match like "David. S" -> "David Smith"
    q_tokens = q_norm.split()
    if len(q_tokens) >= 2:
        first, rest = q_tokens[0], q_tokens[1]
        matches = []
        for c in contacts:
            prof = load_profile(c)
            for cand in _contact_aliases(c, prof):
                ct = _norm_key(cand).split()
                if len(ct) >= 2 and ct[0] == first and ct[1].startswith(rest):
                    matches.append(c)
                    break
        if len(matches) == 1:
            return matches[0]
    return None


def link_alias(existing_name: str, alias: str, platform: str = "") -> dict | None:
    """Attach a new social display name / alias to an existing contact and re-index KB."""
    row = resolve_contact(existing_name)
    if not row:
        return None
    clean_alias = (alias or "").strip()
    if not clean_alias:
        return row
    prof = load_profile(row)
    aliases = [str(a).strip() for a in (prof.get("aliases") or []) if str(a).strip()]
    if not any(a.lower() == clean_alias.lower() for a in aliases):
        aliases.append(clean_alias)
    prof["aliases"] = aliases

    # Mirror into nickname field so it's immediately visible in Hub ContactsPage
    nicks = [p.strip() for p in re.split(r"[,;/|]+", str(prof.get("nickname") or "")) if p.strip()]
    if clean_alias.lower() != (row.get("name") or "").lower() and not any(n.lower() == clean_alias.lower() for n in nicks):
        nicks.append(clean_alias)
        prof["nickname"] = ", ".join(nicks)

    if platform:
        handles = dict(prof.get("social_handles") or {})
        handles[platform.strip().lower()] = clean_alias
        prof["social_handles"] = handles

    saved = store.save_contact_profile(
        row["name"],
        prof,
        relationship=prof.get("relationship", row.get("relationship", "")),
        birthday=prof.get("birthday", row.get("birthday", "")),
        notes=prof.get("notes", row.get("notes", "")),
    )
    index_contact(saved)
    return saved


def _load_ignored_senders() -> set[str]:
    try:
        if IGNORED_SENDERS_PATH.exists():
            data = json.loads(IGNORED_SENDERS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return {str(x).strip().lower() for x in data if str(x).strip()}
    except Exception:
        pass
    return set()


def is_ignored_sender(name: str) -> bool:
    return (name or "").strip().lower() in _load_ignored_senders()


def ignore_sender(name: str):
    clean = (name or "").strip().lower()
    if not clean:
        return
    cur = _load_ignored_senders()
    cur.add(clean)
    IGNORED_SENDERS_PATH.parent.mkdir(parents=True, exist_ok=True)
    IGNORED_SENDERS_PATH.write_text(json.dumps(sorted(cur), indent=2), encoding="utf-8")


def format_contact_context(name: str) -> str:
    """Return a compact multi-field summary of a contact for LLM drafting/answering."""
    row = resolve_contact(name)
    if not row:
        return ""
    prof = load_profile(row)
    bits = []
    for _, fields in CONTACT_SCHEMA:
        for key, label, _ in fields:
            val = str(prof.get(key) or "").strip()
            if val:
                bits.append(f"{label}: {val}")
    if prof.get("aliases"):
        bits.append(f"Known aliases: {', '.join(str(a) for a in prof['aliases'])}")
    if prof.get("social_handles"):
        hstr = ", ".join(f"{k}: {v}" for k, v in prof["social_handles"].items())
        bits.append(f"Social handles: {hstr}")
    for k, v in (prof.get("extra") or {}).items():
        if str(v).strip():
            bits.append(f"{k}: {v}")
    if prof.get("notes"):
        bits.append(f"Notes: {prof['notes']}")
    return "\n".join(bits)


# ------------------------------------------------------------------ Importers
def _parse_vcard_blocks(text: str) -> list[dict]:
    """Parse vCard 2.1/3.0/4.0 text into contact dicts."""
    # Unfold RFC 6350 folded lines
    unfolded = re.sub(r"\r?\n[ \t]", "", text)
    cards = []
    cur = None
    for raw in unfolded.splitlines():
        line = raw.strip()
        up = line.upper()
        if up == "BEGIN:VCARD":
            cur = {"extra": {}}
            continue
        if up == "END:VCARD":
            if cur and (cur.get("full_name") or cur.get("email") or cur.get("phone")):
                if not cur.get("full_name"):
                    cur["full_name"] = cur.get("email") or cur.get("phone")
                cards.append(cur)
            cur = None
            continue
        if cur is None or ":" not in line:
            continue
        key_part, val = line.split(":", 1)
        prop = key_part.split(";", 1)[0].upper()
        val = val.replace("\\n", " ").replace("\\,", ",").strip()
        if not val:
            continue
        if prop == "FN":
            cur["full_name"] = val
        elif prop == "NICKNAME":
            cur["nickname"] = val
        elif prop == "BDAY":
            cur["birthday"] = val
        elif prop == "EMAIL" and not cur.get("email"):
            cur["email"] = val
        elif prop == "TEL":
            if not cur.get("phone"):
                cur["phone"] = val
            elif not cur.get("alt_phone"):
                cur["alt_phone"] = val
        elif prop == "ORG":
            cur["company"] = val.split(";")[0].strip()
        elif prop == "TITLE":
            cur["job_title"] = val
        elif prop == "URL" and not cur.get("website"):
            cur["website"] = val
        elif prop == "NOTE":
            cur["notes"] = val
        elif prop in ("X-GENDER", "GENDER"):
            cur["gender"] = val.split(";")[0].strip()
        elif prop == "ADR":
            parts = [p.strip() for p in val.split(";") if p.strip()]
            if parts:
                cur["address"] = ", ".join(parts)
                if len(parts) >= 2 and not cur.get("city"):
                    cur["city"] = parts[-2] if len(parts) >= 3 else parts[-1]
        elif prop == "CATEGORIES":
            cur["shared_groups"] = val
    return cards


def import_vcf_file(path: Path) -> int:
    cards = _parse_vcard_blocks(path.read_text(encoding="utf-8", errors="replace"))
    count = 0
    for c in cards:
        saved = store.save_contact_profile(c["full_name"], c)
        index_contact(saved)
        count += 1
    return count


def import_csv_file(path: Path) -> int:
    count = 0
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
        reader = csv.DictReader(f)
        for raw in reader:
            row = {k.strip().lower(): (v or "").strip() for k, v in raw.items() if k}
            name = (
                row.get("name")
                or row.get("full name")
                or f"{row.get('first name', '')} {row.get('last name', '')}".strip()
                or f"{row.get('given name', '')} {row.get('family name', '')}".strip()
            )
            if not name:
                continue
            prof = {
                "full_name": name,
                "nickname": row.get("nickname", ""),
                "email": row.get("email") or row.get("e-mail 1 - value") or row.get("primary email", ""),
                "phone": row.get("phone") or row.get("phone 1 - value") or row.get("mobile phone", ""),
                "birthday": row.get("birthday", ""),
                "company": row.get("company") or row.get("organization") or row.get("organization 1 - name", ""),
                "job_title": row.get("job title") or row.get("title") or row.get("organization 1 - title", ""),
                "city": row.get("city", ""),
                "country": row.get("country", ""),
                "address": row.get("address") or row.get("address 1 - formatted", ""),
                "relationship": row.get("relationship", ""),
                "gender": row.get("gender", ""),
                "notes": row.get("notes", ""),
                "extra": {},
            }
            prof = {k: v for k, v in prof.items() if v or k == "extra"}
            saved = store.save_contact_profile(name, prof)
            index_contact(saved)
            count += 1
    return count


def import_system_contacts() -> tuple[int, list[str]]:
    """Import contacts from Evolution Data Server / GNOME Contacts SQLite DBs & local VCFs."""
    imported = 0
    sources_used = []
    eds_root = Path.home() / ".local" / "share" / "evolution" / "addressbook"
    for db_path in sorted(eds_root.glob("*/contacts.db")):
        try:
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            con.row_factory = sqlite3.Row
            emails = {}
            for r in con.execute("SELECT uid, value FROM folder_id_email_list"):
                emails.setdefault(r["uid"], r["value"])
            phones = {}
            for r in con.execute("SELECT uid, value FROM folder_id_phone_list"):
                phones.setdefault(r["uid"], r["value"])
            rows = list(con.execute("SELECT uid, full_name, nickname, vcard FROM folder_id"))
            con.close()
            if rows:
                sources_used.append(db_path.parent.name)
            for r in rows:
                vcard_text = r["vcard"] or ""
                parsed = _parse_vcard_blocks(vcard_text)
                prof = parsed[0] if parsed else {"extra": {}}
                name = (r["full_name"] or prof.get("full_name") or "").strip()
                if not name:
                    continue
                prof["full_name"] = name
                if r["nickname"] and not prof.get("nickname"):
                    prof["nickname"] = r["nickname"]
                if emails.get(r["uid"]) and not prof.get("email"):
                    prof["email"] = emails[r["uid"]]
                if phones.get(r["uid"]) and not prof.get("phone"):
                    prof["phone"] = phones[r["uid"]]
                saved = store.save_contact_profile(name, prof)
                index_contact(saved)
                imported += 1
        except Exception:
            continue
    return imported, sources_used

