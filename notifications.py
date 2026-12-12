"""Session D-Bus desktop notification watcher (org.freedesktop.Notifications).

Listens passively via `dbus-monitor --session` for incoming Notify calls,
keeps a recent history buffer, and invokes `on_message(notif)` for new
messages/notifications worth reading aloud.
"""
import hashlib
import re
import shutil
import subprocess
import threading
import time
from collections import deque

import config

_DBUS_MONITOR = shutil.which("dbus-monitor")
_STRING_RE = re.compile(r'^\s{3}string "(.*)"\s*$')
_SENDER_BUS_RE = re.compile(r"sender=(:[0-9.]+)")
_BUS_PID_CACHE: dict[str, tuple[int, list[int], str, float]] = {}


def _resolve_bus_sender(bus_name: str) -> tuple[int, list[int], str]:
    """Resolve a D-Bus unique sender name (e.g. ':1.184') to (pid, ancestor_pids, comm_name)."""
    if not bus_name:
        return 0, [], ""
    now = time.time()
    cached = _BUS_PID_CACHE.get(bus_name)
    if cached and (now - cached[3]) < 120.0:
        return cached[0], cached[1], cached[2]
    pid = 0
    if shutil.which("gdbus"):
        try:
            out = subprocess.run(
                [
                    "gdbus", "call", "--session",
                    "--dest", "org.freedesktop.DBus",
                    "--object-path", "/org/freedesktop/DBus",
                    "--method", "org.freedesktop.DBus.GetConnectionUnixProcessID",
                    bus_name,
                ],
                capture_output=True, text=True, timeout=0.5,
            ).stdout
            m = re.search(r"(\d+)", out)
            if m:
                pid = int(m.group(1))
        except Exception:
            pid = 0
    pids: list[int] = []
    comm = ""
    cur = pid
    for _ in range(6):
        if cur <= 1:
            break
        pids.append(cur)
        try:
            with open(f"/proc/{cur}/stat", "rb") as f:
                st = f.read(320)
            lp, rp = st.find(b"("), st.rfind(b")")
            if lp >= 0 and rp > lp:
                c_name = st[lp + 1:rp].decode("utf-8", "replace").strip()
                if c_name and c_name not in ("notify-send", "sh", "bash", "python", "python3", "gdbus") and not comm:
                    comm = c_name
                ppid = int(st[rp + 2:].split()[1])
                if ppid <= 1 or ppid == cur:
                    break
                cur = ppid
            else:
                break
        except Exception:
            break
    if len(_BUS_PID_CACHE) > 128:
        _BUS_PID_CACHE.clear()
    _BUS_PID_CACHE[bus_name] = (pid, pids, comm, now)
    return pid, pids, comm

_IGNORED_APPS = {
    "delilah",
    "gnome-settings-daemon",
    "gnome-shell",
    "notify-send",
    "osd",
    "power",
    "screenshot",
    "volume",
    "brightness",
    "networkmanager",
    "update-notifier",
}


class NotificationWatcher:
    """Watches org.freedesktop.Notifications.Notify on the session D-Bus."""

    def __init__(self, on_notification, maxlen: int = 30):
        self.on_notification = on_notification
        self.recent: deque[dict] = deque(maxlen=maxlen)
        self._stop = threading.Event()
        self._proc = None
        self._thread = None
        self._seen: dict[tuple[str, str, str], float] = {}

    def start(self):
        if not _DBUS_MONITOR:
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def clear(self) -> int:
        count = len(self.recent)
        self.recent.clear()
        self._seen.clear()
        return count

    def stop(self):
        self._stop.set()
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except Exception:
                pass

    def _loop(self):
        cmd = [
            _DBUS_MONITOR,
            "--session",
            "type='method_call',interface='org.freedesktop.Notifications',member='Notify'",
        ]
        while not self._stop.is_set():
            try:
                self._proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    bufsize=1,
                )
                in_call = False
                sender_bus = ""
                top_strings: list[str] = []
                cur_str: list[str] | None = None
                for raw in self._proc.stdout:
                    if self._stop.is_set():
                        break
                    line = raw.rstrip("\r\n")
                    if line.startswith("method call ") and "member=Notify" in line:
                        in_call = True
                        m_sb = _SENDER_BUS_RE.search(line)
                        sender_bus = m_sb.group(1) if m_sb else ""
                        top_strings = []
                        cur_str = None
                        continue
                    if not in_call:
                        continue
                    if cur_str is not None:
                        if line.endswith('"') and not line.endswith('\\"'):
                            cur_str.append(line[:-1])
                            top_strings.append("\n".join(cur_str))
                            cur_str = None
                            if len(top_strings) == 4:
                                in_call = False
                                self._handle(
                                    app=top_strings[0],
                                    summary=top_strings[2],
                                    body=top_strings[3],
                                    sender_bus=sender_bus,
                                )
                        else:
                            cur_str.append(line)
                        continue
                    if line.startswith('   string "'):
                        rest = line[11:]
                        if rest.endswith('"') and not rest.endswith('\\"'):
                            top_strings.append(rest[:-1])
                            if len(top_strings) == 4:
                                in_call = False
                                self._handle(
                                    app=top_strings[0],
                                    summary=top_strings[2],
                                    body=top_strings[3],
                                    sender_bus=sender_bus,
                                )
                        else:
                            cur_str = [rest]
                    elif line.startswith(("method ", "signal ", "error ")):
                        in_call = False
                        cur_str = None
            except Exception:
                pass
            if not self._stop.is_set():
                time.sleep(2.0)

    def _handle(self, app: str, summary: str, body: str, sender_bus: str = ""):
        app_clean = app.strip()
        summary_clean = summary.strip()
        body_clean = body.strip()
        if not summary_clean and not body_clean:
            return
        if app_clean.lower() in _IGNORED_APPS:
            return

        now = time.time()
        key = (app_clean.lower(), summary_clean, body_clean)
        if (now - self._seen.get(key, 0.0)) < 10.0:
            return
        self._seen[key] = now
        # Prune old dedup keys periodically
        if len(self._seen) > 100:
            self._seen = {k: ts for k, ts in self._seen.items() if now - ts < 60.0}

        pid, pids, source_comm = _resolve_bus_sender(sender_bus)
        item = {
            "ts": now,
            "app": app_clean,
            "summary": summary_clean,
            "body": body_clean,
            "pid": pid,
            "pids": pids,
            "source_comm": source_comm,
        }
        self.recent.append(item)
        print(f"[notif] app={app_clean!r} summary={summary_clean!r} body={body_clean[:80]!r}", flush=True)
        if self.on_notification:
            try:
                self.on_notification(item)
            except Exception as e:
                print(f"[notif] on_notification error: {e}", flush=True)


_URL_RE = re.compile(r"https?://[^\s<>\"')]+", re.I)
_URGENT_RE = re.compile(
    r"\b(?:urgent|asap|emergency|deadline|call me|important|immediately|right now|hurry|"
    r"interview|offer|payment|invoice|overdue|due today|failed|outage|critical|"
    r"please reply|please respond|need(?:s)? your response|get back to me|"
    r"help me|need help|need a favou?r|stranded|stuck|locked out|hospital|accident|"
    r"broke down|where are you|waiting for you|pick up|answer your phone|missed call|"
    r"running late|reschedule|cancell?ed)\b",
    re.I,
)
_SOCIAL_APP_HINTS = (
    "whatsapp", "telegram", "signal", "discord", "slack", "instagram",
    "messenger", "facebook", "twitter", "x", "linkedin", "thunderbird",
    "gmail", "mail", "email", "sms", "messages", "viber", "wechat", "teams",
)
_NON_PERSON_SUMMARY_RE = re.compile(
    r"^(?:\d+\s+new\s+messages?|checking for new messages|whatsapp|telegram|"
    r"new message|missed calls?|ongoing call|backup|syncing|connected|disconnected|"
    r"notification|notifications|web\.whatsapp\.com)$",
    re.I,
)
_VIP_RELATIONSHIPS = (
    "family", "mom", "mother", "dad", "father", "wife", "husband",
    "girlfriend", "boyfriend", "partner", "fiance", "fiancé", "fiancée",
    "boss", "manager", "client", "close friend", "best friend",
)
_MEETING_DOMAINS = (
    "meet.google.com", "zoom.us", "teams.microsoft.com", "calendly.com",
    "cal.com", "whereby.com", "webex.com", "meet.jit.si",
)
_USEFUL_DOMAINS = _MEETING_DOMAINS + (
    "docs.google.com", "drive.google.com", "sheets.google.com", "slides.google.com",
    "github.com", "gitlab.com", "notion.so", "figma.com", "linear.app",
    "trello.com", "asana.com", "slack.com", "discord.com",
)
_IGNORE_URL_RE = re.compile(r"(?:unsubscribe|tracking|pixel|beacon|\.png|\.jpg|\.gif|\.svg)(?:\b|$)", re.I)


def is_social_app(app: str, summary: str = "", body: str = "") -> bool:
    """True when a notification comes from a social/messaging/email app."""
    blob = f"{app} {summary} {body[:120]}".lower()
    return any(h in blob for h in _SOCIAL_APP_HINTS)


def infer_platform(app: str, body: str = "") -> str:
    blob = f"{app} {body[:120]}".lower()
    for p in ("whatsapp", "telegram", "signal", "discord", "slack", "instagram",
              "messenger", "linkedin", "twitter", "teams", "email", "gmail"):
        if p in blob:
            return "email" if p == "gmail" else p
    return (app or "social").strip().lower()


def extract_sender_name(item: dict) -> str:
    """Extract a clean sender display name from a social notification, or '' if generic/system."""
    summary = (item.get("summary") or "").strip()
    if not summary:
        return ""
    # Strip trailing message counts like "David. S (3 messages)"
    name = re.sub(r"\s*\(\d+\s+(?:new\s+)?messages?\)\s*$", "", summary, flags=re.I).strip()
    # Handle "Group: Sender" or "Sender @ Group"
    if " @ " in name:
        name = name.split(" @ ", 1)[0].strip()
    elif ": " in name and len(name.split(": ", 1)[1].strip()) >= 2:
        # e.g. "WhatsApp: David. S" or "GroupName: David. S" -> take right side if left is app/group
        left, right = name.split(": ", 1)
        if any(h in left.lower() for h in _SOCIAL_APP_HINTS) or len(right.split()) <= 3:
            name = right.strip()
    if len(name) < 2 or len(name) > 60:
        return ""
    if _NON_PERSON_SUMMARY_RE.match(name):
        return ""
    # Ignore pure numbers/timestamps unless phone-like? Phone numbers can be identified too!
    return name


_VERY_URGENT_RE = re.compile(
    r"\b(?:emergency|911|hospital|accident|ambulance|police|suicide|kill\s+my\s?self|"
    r"hurt\s+my\s?self|dying|help\s+me|stranded|locked\s+out|urgent|asap|right\s+now|"
    r"immediately|critical|outage|call\s+me\s+now|answer\s+your\s+phone|blood|bleeding|fire)\b",
    re.I,
)

NOTIFICATION_MODES: tuple[tuple[str, str, str], ...] = (
    ("read_only", "Read Only (Default)",
     "Read incoming notifications aloud (1–3 full, 4+ summarized); do not auto-draft replies."),
    ("only_read_urgent", "Only Read Urgent Messages",
     "Only read urgent & very urgent messages aloud; ignore reading all other notifications."),
    ("answer_very_urgent", "Answer Very Urgent",
     "Read notifications aloud and auto-draft cached replies only for emergencies & very urgent messages."),
    ("answer_urgent", "Answer Urgent",
     "Read notifications aloud and auto-draft cached replies for urgent and VIP messages."),
    ("read_and_respond", "Read and Respond",
     "Read notifications aloud and auto-draft cached replies for top 3 actionable social messages."),
    ("answer_all", "Answer All Messages",
     "Read notifications aloud and auto-draft cached replies for every incoming message (up to 3 queued)."),
    ("ignore_all", "Ignore Notifications",
     "Silently index notifications in history only; never read aloud or draft replies."),
)
VALID_NOTIFICATION_MODES = {k for k, _, _ in NOTIFICATION_MODES}


def get_notification_mode() -> str:
    """Return active notification handling mode from SQLite settings or config."""
    try:
        import store
        val = (store.get_setting("notification_mode", "") or "").strip().lower()
        if val in VALID_NOTIFICATION_MODES:
            return val
    except Exception:
        pass
    if not getattr(config, "READ_NOTIFICATIONS", True):
        return "ignore_all"
    cfg_val = (getattr(config, "NOTIFICATION_MODE", "read_only") or "read_only").strip().lower()
    return cfg_val if cfg_val in VALID_NOTIFICATION_MODES else "read_only"


def set_notification_mode(mode: str) -> str:
    """Validate, persist, and apply the active notification handling mode immediately."""
    m = (mode or "read_only").strip().lower()
    if m not in VALID_NOTIFICATION_MODES:
        m = "read_only"
    config.NOTIFICATION_MODE = m
    config.READ_NOTIFICATIONS = (m != "ignore_all")
    try:
        import store
        store.set_setting("notification_mode", m)
    except Exception:
        pass
    try:
        import quiet
        threading.Thread(target=quiet.sync_banners, daemon=True).start()
    except Exception:
        pass
    return m


def classify_notification_urgency(item: dict, llm_judge=None, allow_llm: bool = True) -> str:
    """Return 3-tier urgency: 'very_urgent' | 'urgent' | 'normal'."""
    text = f"{item.get('summary', '')} {item.get('body', '')}"
    if _VERY_URGENT_RE.search(text):
        return "very_urgent"
    if is_urgent(item):
        return "urgent"
    if allow_llm and llm_judge:
        ok, _ = is_urgent_dynamic(item, llm_judge=llm_judge)
        if ok:
            return "urgent"
    return "normal"


def should_read_notification(mode: str, urgency: str) -> bool:
    if mode == "ignore_all":
        return False
    if mode == "only_read_urgent":
        return urgency in ("urgent", "very_urgent")
    return True


def should_draft_notification(mode: str, urgency: str, is_social: bool) -> bool:
    if mode in ("read_only", "only_read_urgent", "ignore_all"):
        return False
    if mode == "answer_very_urgent":
        return urgency == "very_urgent"
    if mode == "answer_urgent":
        return urgency in ("urgent", "very_urgent")
    if mode == "read_and_respond":
        return bool(is_social)
    if mode == "answer_all":
        return True
    return False


def format_overflow_summary(items: list[dict], summarize_fn=None) -> str:
    """Summarize notifications 4..N cleanly by sender/app (urgent items first)."""
    if not items:
        return ""
    rank = {"very_urgent": 0, "urgent": 1, "normal": 2}
    groups: dict[tuple[str, str], dict] = {}
    for it in items:
        app = (it.get("app") or "App").strip()
        who = (it.get("sender") or extract_sender_name(it) or it.get("summary") or app).strip()
        key = (app.lower(), who.lower())
        g = groups.setdefault(key, {
            "app": app,
            "who": who,
            "count": 0,
            "bodies": [],
            "urgency": "normal",
        })
        g["count"] += 1
        b = " ".join((it.get("body") or "").split())
        if b:
            g["bodies"].append(b)
        u = it.get("urgency", "normal")
        if rank.get(u, 2) < rank.get(g["urgency"], 2):
            g["urgency"] = u

    ordered = sorted(groups.values(), key=lambda g: (rank.get(g["urgency"], 2), -g["count"]))
    if summarize_fn:
        try:
            bullets = []
            for g in ordered[:6]:
                sample = (g["bodies"][-1][:90] if g["bodies"] else "")
                tag = "[URGENT] " if g["urgency"] != "normal" else ""
                bullets.append(f"- {tag}{g['app']} / {g['who']} ({g['count']}x): {sample}")
            ans = (summarize_fn(
                f"Summarize these {len(items)} queued desktop notifications in 1 to 2 crisp spoken sentences:\n"
                + "\n".join(bullets)
            ) or "").strip()
            if ans:
                return ans
        except Exception:
            pass

    parts = []
    for g in ordered[:4]:
        cnt = g["count"]
        who, app = g["who"], g["app"]
        u_pre = "urgent " if g["urgency"] != "normal" else ""
        if cnt == 1:
            snip = g["bodies"][-1][:75] if g["bodies"] else ""
            if app and app.lower() not in who.lower():
                desc = f"{u_pre}{who} on {app}"
            else:
                desc = f"{u_pre}{who}"
            if snip:
                desc += f" saying {snip}"
        else:
            desc = f"{cnt} {u_pre}messages from {who}" + (f" on {app}" if app and app.lower() not in who.lower() else "")
            if g["bodies"]:
                desc += f" (latest: {g['bodies'][-1][:65]})"
        parts.append(desc)
    extra = f", plus {len(ordered) - 4} more chats" if len(ordered) > 4 else ""
    if len(parts) == 1:
        return f"You also have {len(items)} more notifications: {parts[0]}."
    return f"You also have {len(items)} more notifications: " + ", ".join(parts[:-1]) + f", and {parts[-1]}{extra}."


_TRIVIAL_NOTIF_RE = re.compile(
    r"^(?:sticker|photo|video|gif|audio|image|document|voice message(?:\s*\([\d:]+\))?|"
    r"ok(?:ay)?|yes|yeah|yep|yup|no|nope|hmm+|uh+|oh+|ah+|lol+|lmao+|haha+|nice|cool|seen|thank(?:s|\s+you)|"
    r"good\s+(?:morning|afternoon|evening|night)(?:\s+\w+){0,3})[\s.!?,]*$",
    re.I,
)
_IMPLICIT_URGENCY_CUE_RE = re.compile(
    r"\?|\b(?:need|help|please|can|could|wait|waiting|send|sent|check|call|calling|pay|paid|money|"
    r"stranded|broke|sick|hospital|issue|error|fail|failed|due|deadline|link|apply|today|tonight|now|"
    r"when|where|asap|quick|fast|reply|respond|meeting|acct|account|transfer|urgent|important)\b",
    re.I,
)


def _worth_llm_urgency_triage(body: str) -> bool:
    """Fast <0.05ms pre-filter so casual 1-3 word / sticker / emoji chats never wake up the 1.1 GB LLM."""
    b = (body or "").strip()
    if len(b) < 18 or _TRIVIAL_NOTIF_RE.match(b):
        return False
    words = re.findall(r"[a-zA-Z]{2,}", b)
    if len(words) < 4:
        return False
    return bool(_IMPLICIT_URGENCY_CUE_RE.search(b))


class NotificationCoordinator:
    """Single-worker queue for reading 1..3 notifications full, 4..N summarized, and smart 3-slot draft cache."""

    def __init__(self, speak_fn, draft_fn, offer_draft_fn=None, identify_cb=None,
                 llm_judge=None, summarize_fn=None, user_busy_fn=None, on_status=None,
                 offer_notif_fn=None, urgent_task_fn=None):
        self.urgent_task_fn = urgent_task_fn   # urgent_task_fn(item, urgency): turn it into a timed task
        self.speak_fn = speak_fn
        self.draft_fn = draft_fn
        self.offer_draft_fn = offer_draft_fn
        self.offer_notif_fn = offer_notif_fn
        self.identify_cb = identify_cb
        self.llm_judge = llm_judge
        self.summarize_fn = summarize_fn
        self.user_busy_fn = user_busy_fn or (lambda: False)
        self.hold_normal_fn = lambda: False     # True during a focus session: only urgent ones get through
        self.on_status = on_status or (lambda s, t: None)

        self._lock = threading.Lock()
        self._wake_ev = threading.Event()
        self._stop_ev = threading.Event()
        self._draft_cancel_ev = threading.Event()
        self._pending_read: list[dict] = []
        self._pending_drafts: list[dict] = []
        self._mem_draft_cache: dict[tuple[str, str, str], tuple[float, str]] = {}
        self._prompted_senders: set[str] = set()
        self._muted_until = 0.0
        self._thread = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="delilah-notif-coord")
        self._thread.start()

    def stop(self):
        self._stop_ev.set()
        self._draft_cancel_ev.set()
        self._wake_ev.set()

    def preempt_draft(self):
        """Cancel any in-flight background auto-draft immediately when the user speaks."""
        self._draft_cancel_ev.set()

    def mute_for(self, seconds: float = 3600.0):
        """Mute proactive notification reading & popups for `seconds` (default 1 hour)."""
        self._muted_until = time.time() + max(0.0, float(seconds))

    def is_muted(self) -> bool:
        return time.time() < self._muted_until

    def _dedup_hash(self, platform: str, sender: str, body: str) -> str:
        norm = f"{platform.lower()}|{sender.lower()}|{' '.join((body or '').split()).lower()}"
        return hashlib.md5(norm.encode("utf-8")).hexdigest()[:24]

    def enqueue(self, item: dict):
        app_name = (item.get("app") or "").strip()
        summary = (item.get("summary") or "").strip()
        body = (item.get("body") or "").strip()
        mode = get_notification_mode()

        pool_useful_links(item)
        social = is_social_app(app_name, summary, body)
        platform = infer_platform(app_name, body)
        sender = extract_sender_name(item) or summary or app_name or "sender"

        focus = bool(self.hold_normal_fn())
        if mode != "ignore_all" and self.identify_cb and social and not focus:
            s_raw = extract_sender_name(item)
            if s_raw and s_raw.lower() not in self._prompted_senders:
                try:
                    import contacts_kb
                    if not contacts_kb.resolve_contact(s_raw) and not contacts_kb.is_ignored_sender(s_raw):
                        self._prompted_senders.add(s_raw.lower())
                        self.identify_cb({
                            "sender": s_raw,
                            "platform": platform,
                            "snippet": body,
                        })
                except Exception as e:
                    print(f"[notif] identify_contact check error: {e}", flush=True)

        fast_urgency = classify_notification_urgency(item, allow_llm=False)
        if fast_urgency != "normal" and self.urgent_task_fn and content_urgent(item):
            self._task_for(item, fast_urgency)
        dedup_hash = self._dedup_hash(platform, sender, body)
        if self.is_muted():
            mode = "ignore_all"
        read_ok = should_read_notification(mode, fast_urgency)
        if focus and fast_urgency == "normal":
            read_ok = False                     # focus session: kept in the list, not read out or shown
        needs_urgent_triage = (
            (mode == "only_read_urgent" or (focus and mode != "ignore_all"))   # focus: let the AI spot real urgency
            and fast_urgency == "normal"
            and social
            and _worth_llm_urgency_triage(body)
            and self.llm_judge is not None
        )
        init_state = "triage" if needs_urgent_triage else ("queued" if read_ok else "ignored")

        nid = 0
        try:
            import store
            nid = store.index_notification(
                app=app_name,
                platform=platform,
                sender=sender,
                summary=summary,
                body=body,
                urgency=fast_urgency,
                read_state=init_state,
                dedup_hash=dedup_hash,
            )
        except Exception:
            pass

        if not read_ok and not needs_urgent_triage:
            return

        rec = dict(item)
        rec.update({
            "notif_id": nid,
            "platform": platform,
            "sender": sender,
            "social": social,
            "urgency": fast_urgency,
            "dedup_hash": dedup_hash,
            "needs_urgent_triage": needs_urgent_triage,
        })
        with self._lock:
            self._pending_read.append(rec)
        if self.offer_notif_fn and mode != "ignore_all" and not (focus and fast_urgency == "normal"):
            try:
                import quiet
                if quiet.pill_owns_banners():
                    quiet.dismiss_active_banner()
                self.offer_notif_fn({
                    "id": nid,
                    "app": app_name,
                    "platform": platform,
                    "sender": sender,
                    "summary": summary,
                    "body": body,
                    "urgency": fast_urgency,
                    "pid": item.get("pid", 0),
                    "pids": item.get("pids") or [],
                    "source_comm": item.get("source_comm", ""),
                })
            except Exception:
                pass
        self._wake_ev.set()

    def _task_for(self, item: dict, urgency: str):
        def _go():
            try:
                self.urgent_task_fn(item, urgency)
            except Exception as e:
                print(f"[notif] urgent task error: {e}", flush=True)
        threading.Thread(target=_go, daemon=True).start()

    def _stage_draft_candidate(self, rec: dict):
        """Coalesce & bound queued draft candidates to max 3 smart slots."""
        rank = {"very_urgent": 0, "urgent": 1, "normal": 2}
        key = ((rec.get("platform") or "").lower(), (rec.get("sender") or "").lower())
        with self._lock:
            existing = next(
                (d for d in self._pending_drafts
                 if ((d.get("platform") or "").lower(), (d.get("sender") or "").lower()) == key),
                None,
            )
            if existing is not None:
                bodies = existing.setdefault("bodies", [existing.get("body", "")])
                b = (rec.get("body") or "").strip()
                if b and b not in bodies:
                    bodies.append(b)
                existing["body"] = " / ".join(bodies[-3:])
                existing["notif_id"] = rec.get("notif_id", existing.get("notif_id", 0))
                existing["dedup_hash"] = self._dedup_hash(
                    existing.get("platform", ""), existing.get("sender", ""), existing["body"]
                )
                if rank.get(rec.get("urgency", "normal"), 2) < rank.get(existing.get("urgency", "normal"), 2):
                    existing["urgency"] = rec["urgency"]
                return

            cand = dict(rec)
            cand["bodies"] = [rec.get("body", "")] if rec.get("body") else []
            if len(self._pending_drafts) >= 3:
                # Replace lowest-priority item if this candidate is more urgent, else keep top 3
                cand_r = rank.get(cand.get("urgency", "normal"), 2)
                worst_idx = max(
                    range(len(self._pending_drafts)),
                    key=lambda i: rank.get(self._pending_drafts[i].get("urgency", "normal"), 2),
                )
                worst_r = rank.get(self._pending_drafts[worst_idx].get("urgency", "normal"), 2)
                if cand_r < worst_r:
                    self._pending_drafts.pop(worst_idx)
                else:
                    return
            self._pending_drafts.append(cand)

    def _lookup_cache(self, platform: str, sender: str, dedup_hash: str) -> str:
        now = time.time()
        ck = (platform.lower(), sender.lower(), dedup_hash)
        hit = self._mem_draft_cache.get(ck)
        if hit and (now - hit[0]) < 1800.0 and hit[1]:
            return hit[1]
        try:
            import store
            db_hit = store.find_cached_draft(platform, sender, dedup_hash, max_age_sec=1800.0)
            if db_hit:
                self._mem_draft_cache[ck] = (now, db_hit)
                return db_hit
        except Exception:
            pass
        return ""

    def _save_cache(self, nid: int, platform: str, sender: str, dedup_hash: str, draft: str):
        now = time.time()
        ck = (platform.lower(), sender.lower(), dedup_hash)
        self._mem_draft_cache[ck] = (now, draft)
        if len(self._mem_draft_cache) > 64:
            self._mem_draft_cache = {k: v for k, v in self._mem_draft_cache.items() if now - v[0] < 1800.0}
        try:
            import store
            store.update_notification_index(nid, draft_text=draft, draft_status="cached")
        except Exception:
            pass

    def _mark_state(self, nid: int, read_state: str, urgency: str | None = None):
        if not nid:
            return
        try:
            import store
            store.update_notification_index(nid, read_state=read_state, urgency=urgency)
        except Exception:
            pass

    def _wait_if_user_busy(self):
        while not self._stop_ev.is_set() and self.user_busy_fn():
            self._stop_ev.wait(0.25)

    def _loop(self):
        burst_read_count = 0
        while not self._stop_ev.is_set():
            with self._lock:
                has_read = bool(self._pending_read)
                has_draft = bool(self._pending_drafts)
            if not has_read and not has_draft:
                burst_read_count = 0
                self._wake_ev.wait(1.0)
                self._wake_ev.clear()
                continue

            self._wait_if_user_busy()
            if self._stop_ev.is_set():
                break

            # Phase A: Drain read queue (1..3 full individual reads, 4..N combined summary)
            mode = get_notification_mode()
            cur = None
            overflow = None
            with self._lock:
                if self._pending_read:
                    if burst_read_count >= 3:
                        overflow = list(self._pending_read)
                        self._pending_read.clear()
                    else:
                        cur = self._pending_read.pop(0)

            if overflow is not None:
                # Re-check mode for each overflow item in case "only_read_urgent" is active
                filtered = [x for x in overflow if should_read_notification(mode, x.get("urgency", "normal"))]
                ignored = [x for x in overflow if x not in filtered]
                for x in ignored:
                    self._mark_state(x.get("notif_id", 0), "ignored")
                if filtered:
                    summary_txt = format_overflow_summary(filtered, summarize_fn=self.summarize_fn)
                    label = f"📩 {len(filtered)} more notifications"
                    urg = any(x.get("urgency", "normal") != "normal" for x in filtered)
                    self.speak_fn(summary_txt, label, urgent=urg)
                    for x in filtered:
                        self._mark_state(x.get("notif_id", 0), "summarized")
                burst_read_count = 0
                continue

            if cur is not None:
                nid = cur.get("notif_id", 0)
                urg = cur.get("urgency", "normal")
                if cur.get("needs_urgent_triage") and self.llm_judge:
                    self._draft_cancel_ev.clear()
                    try:
                        urg = classify_notification_urgency(cur, llm_judge=self.llm_judge, allow_llm=True)
                        cur["urgency"] = urg
                        if urg != "normal" and self.urgent_task_fn:
                            self._task_for(cur, urg)
                    except Exception:
                        urg = "normal"
                if not should_read_notification(mode, urg) or (urg == "normal" and self.hold_normal_fn()):
                    self._mark_state(nid, "ignored", urgency=urg)
                    continue

                burst_read_count += 1
                self._mark_state(nid, "reading", urgency=urg)
                spoken = format_for_speech(cur)
                if pool_useful_links(cur):
                    spoken += " I also saved the link to your tasks."
                label = f"📩 {cur.get('app') or 'Notification'}: {cur.get('summary') or ''}".strip()
                if self.offer_notif_fn:
                    try:
                        self.offer_notif_fn(cur)
                    except Exception:
                        pass
                self.speak_fn(spoken, label, urgent=(urg != "normal"))
                self._mark_state(nid, "read", urgency=urg)
                continue

            # Phase B: Smart draft caching for the up to 3 staged messages (only after reading queue is clear)
            cand = None
            with self._lock:
                if self._pending_drafts:
                    cand = self._pending_drafts.pop(0)
            if cand is None:
                continue

            nid = cand.get("notif_id", 0)
            urg = cand.get("urgency", "normal")
            mode = get_notification_mode()
            self._draft_cancel_ev.clear()

            if (mode in ("answer_urgent",) and urg == "normal" and cand.get("social")
                    and self.llm_judge and _worth_llm_urgency_triage(cand.get("body", ""))):
                try:
                    urg = classify_notification_urgency(cand, llm_judge=self.llm_judge, allow_llm=True)
                    cand["urgency"] = urg
                    self._mark_state(nid, "read", urgency=urg)
                except Exception as e:
                    if type(e).__name__ == "TaskCancelled":
                        with self._lock:
                            if len(self._pending_drafts) < 3:
                                self._pending_drafts.insert(0, cand)
                        continue

            if not should_draft_notification(mode, urg, bool(cand.get("social"))):
                continue

            platform = cand.get("platform", "")
            sender = cand.get("sender", "sender")
            dhash = cand.get("dedup_hash") or self._dedup_hash(platform, sender, cand.get("body", ""))
            cached = self._lookup_cache(platform, sender, dhash)
            draft_body = cached
            if not draft_body:
                try:
                    draft_body = (self.draft_fn(cand, cancel_ev=self._draft_cancel_ev) or "").strip()
                except Exception as e:
                    if type(e).__name__ == "TaskCancelled":
                        with self._lock:
                            if len(self._pending_drafts) < 3:
                                self._pending_drafts.insert(0, cand)
                        continue
                    print(f"[notif] auto-draft error: {e}", flush=True)
                    draft_body = ""
            else:
                print(f"[notif] cache hit draft for {sender!r}", flush=True)

            if not draft_body or self._draft_cancel_ev.is_set():
                continue

            self._save_cache(nid, platform, sender, dhash, draft_body)
            info = {
                "recipient": sender,
                "channel": platform if platform in ("email", "telegram", "whatsapp") else "whatsapp",
                "subject": f"Re: {sender}",
                "topic": f"{cand.get('summary', '')}: {cand.get('body', '')}",
                "kind": "reply",
                "draft": draft_body,
                "auto_cached": True,
                "urgency": urg,
                "notif_id": nid,
            }
            if self.offer_draft_fn:
                self.offer_draft_fn(info)


def content_urgent(item: dict) -> bool:
    """Urgent because of what the message says (not just because a close contact sent it)."""
    text = f"{item.get('summary', '')} {item.get('body', '')}"
    return bool(_URGENT_RE.search(text) or _VERY_URGENT_RE.search(text))


def is_urgent(item: dict) -> bool:
    """Fast-path urgency check: keywords/phrases OR VIP/close contact in Contact KB."""
    text = f"{item.get('summary', '')} {item.get('body', '')}"
    if _URGENT_RE.search(text):
        return True
    try:
        import contacts_kb
        sender = extract_sender_name(item)
        row = contacts_kb.resolve_contact(sender) if sender else None
        if row:
            prof = contacts_kb.load_profile(row)
            rel = (prof.get("relationship") or row.get("relationship") or "").lower()
            closeness = (prof.get("closeness") or "").lower()
            if "inner circle" in closeness or any(r in rel for r in _VIP_RELATIONSHIPS):
                return True
    except Exception:
        pass
    try:
        import store
        low = text.lower()
        for c in store.list_contacts(50):
            name = (c.get("name") or "").strip().lower()
            rel = (c.get("relationship") or "").lower()
            if name and len(name) >= 3 and name in low and any(r in rel for r in _VIP_RELATIONSHIPS):
                return True
    except Exception:
        pass
    return False


def is_urgent_dynamic(item: dict, llm_judge=None) -> tuple[bool, str]:
    """Two-stage urgency check: fast rules first, then dynamic local LLM judge for implicit urgency/help.

    Returns (is_urgent: bool, reason: str).
    """
    if is_urgent(item):
        return True, "rule_or_vip"
    if not llm_judge:
        return False, "none"
    app = (item.get("app") or "").strip()
    summary = (item.get("summary") or "").strip()
    body = (item.get("body") or "").strip()
    if not is_social_app(app, summary, body):
        return False, "non_social"
    if len(body) < 6:
        return False, "short"
    contact_ctx = ""
    try:
        import contacts_kb
        sender = extract_sender_name(item)
        if sender:
            contact_ctx = contacts_kb.format_contact_context(sender)
    except Exception:
        pass
    try:
        if llm_judge(app, summary, body, contact_ctx):
            return True, "llm_dynamic"
    except Exception as e:
        print(f"[notif] llm_judge error: {e}", flush=True)
    return False, "none"


def extract_useful_links(item: dict) -> list[tuple[str, str, bool]]:
    """Return [(url, label, is_meeting)] for useful/meeting links in a notification."""
    text = f"{item.get('summary', '')} {item.get('body', '')}"
    urls = _URL_RE.findall(text)
    out = []
    seen = set()
    who = (item.get("summary") or item.get("app") or "notification").strip()
    for raw in urls:
        url = raw.rstrip(".,;:!?")
        if url in seen or _IGNORE_URL_RE.search(url):
            continue
        low = url.lower()
        is_meeting = any(d in low for d in _MEETING_DOMAINS)
        is_useful = is_meeting or any(d in low for d in _USEFUL_DOMAINS)
        if not is_useful:
            continue
        seen.add(url)
        kind = "Meeting link" if is_meeting else "Link"
        out.append((url, f"{kind} ({who}): {url}", is_meeting))
    return out


def pool_useful_links(item: dict) -> int:
    """Add any meeting or useful links from a notification into the todo task pool."""
    links = extract_useful_links(item)
    if not links:
        return 0
    added = 0
    try:
        import store
        for url, label, is_meeting in links:
            tid = store.add_todo_unique(
                title=label,
                priority="high" if is_meeting else "normal",
                source="notification",
                remote_id=url,
            )
            if tid is not None:
                added += 1
    except Exception:
        pass
    return added


def clear_gnome_notifications() -> int | None:
    """Clear GNOME Shell's message tray via org.delilah.Context.ClearNotifications."""
    try:
        r = subprocess.run(
            [
                "gdbus", "call", "--session",
                "--dest", "org.delilah.Context",
                "--object-path", "/org/delilah/Context",
                "--method", "org.delilah.Context.ClearNotifications",
            ],
            capture_output=True, text=True, timeout=2.0, check=False,
        )
        if r.returncode == 0:
            m = re.search(r"(\d+)", r.stdout)
            return int(m.group(1)) if m else 0
    except Exception:
        pass
    return None


def open_notification_source(info: dict, open_hub_fn=None) -> tuple[bool, str]:
    """Activate or launch the exact app, window, or URL that generated `info`."""
    import os
    import sys
    if not isinstance(info, dict):
        return False, ""

    if info.get("kind") == "money" and callable(open_hub_fn):
        open_hub_fn("money")
        return True, "Finance"

    gmail_url = (info.get("gmail_url") or "").strip()
    if gmail_url:
        if sys.platform == "win32" and hasattr(os, "startfile"):
            os.startfile(gmail_url)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", gmail_url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(["xdg-open", gmail_url], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True, "Mail"

    app_name = (info.get("app") or "").strip()
    summary = (info.get("summary") or "").strip()
    body = (info.get("body") or "").strip()
    sender = (info.get("sender") or "").strip()
    platform = (info.get("platform") or "").strip()
    source_comm = (info.get("source_comm") or "").strip()
    pids = [int(p) for p in (info.get("pids") or []) if int(p or 0) > 1]
    if not pids and int(info.get("pid") or 0) > 1:
        pids = [int(info["pid"])]

    # Prefer specific workspace/chat hint (e.g. "Agent finished: Make Voice Assistant Better" -> "Make Voice Assistant Better")
    title_hint = body.split(":", 1)[1].strip() if (":" in body and len(body.split(":", 1)[1].strip()) >= 3) else (sender or summary or body[:40])

    candidates: list[str] = []
    for raw in (source_comm, app_name, summary, platform, sender):
        c = (raw or "").strip()
        if c and c.lower() not in ("notification", "message", "social", "unknown app") and c not in candidates:
            candidates.append(c)

    if sys.platform == "win32":
        try:
            import win_platform
            for c in candidates:
                if win_platform.focus_window_by_name(c):
                    return True, c
        except Exception:
            pass
    elif sys.platform == "darwin":
        try:
            import mac_platform
            for c in candidates:
                if mac_platform.focus_app(c):
                    return True, c
        except Exception:
            pass
    else:
        # 1) Try native GNOME Shell notification activation if available
        if shutil.which("gdbus"):
            try:
                r = subprocess.run(
                    [
                        "gdbus", "call", "--session",
                        "--dest", "org.delilah.Context",
                        "--object-path", "/org/delilah/Context",
                        "--method", "org.delilah.Context.ActivateNotification",
                        app_name, summary[:120], body[:160],
                    ],
                    capture_output=True, text=True, timeout=0.8,
                )
                if r.returncode == 0 and "true" in r.stdout.lower():
                    return True, app_name or summary or "app"
            except Exception:
                pass

        # 2) Raise exact open window by D-Bus sender PID chain and/or WM_CLASS + title hint
        try:
            import apps as _apps
            for p in pids:
                if _apps._raise_window(pid=p, wm_class=source_comm or app_name or summary, hint=title_hint):
                    return True, app_name or summary or source_comm
            for c in candidates:
                low_c = c.lower()
                variants = [low_c, low_c.split()[0]]
                if "whatsapp" in low_c:
                    variants.insert(0, "whatsapp")
                elif "telegram" in low_c:
                    variants.insert(0, "telegram")
                elif "chrome" in low_c:
                    variants.insert(0, "chrome")
                elif "brave" in low_c:
                    variants.insert(0, "brave")
                for v in dict.fromkeys(v for v in variants if len(v) >= 2):
                    if _apps._raise_window(pid=0, wm_class=v, hint=title_hint):
                        return True, c
        except Exception:
            pass

    # 3) If no open window matched and notification carries a URL, open the URL
    url = (info.get("url") or "").strip()
    if url:
        if sys.platform == "win32" and hasattr(os, "startfile"):
            os.startfile(url)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(["xdg-open", url], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True, url

    # 4) Launch or focus via Delilah's AppIndex
    try:
        import apps as _apps
        idx = _apps.AppIndex()
        for c in candidates:
            hit, score = idx.find(c)
            if hit and score >= 82:
                if not _apps.focus_running_app(hit):
                    hit.launch()
                return True, hit.name
    except Exception:
        pass

    if platform == "email" and callable(open_hub_fn):
        open_hub_fn("inbox")
        return True, "Inbox"
    return False, ""


def format_for_speech(item: dict, max_chars: int = 200) -> str:
    """Format a notification dict into a concise spoken sentence."""
    app = item.get("app", "").strip()
    summary = item.get("summary", "").strip()
    body = " ".join(item.get("body", "").split())
    if len(body) > max_chars:
        body = body[:max_chars].rsplit(" ", 1)[0] + "…"

    if app and app.lower() not in summary.lower():
        head = f"New message from {app}: {summary}." if summary else f"New message from {app}."
    else:
        head = f"{summary}." if summary else "New notification."
    return f"{head} {body}".strip() if body else head


def format_recent_list(items: list[dict], limit: int = 5) -> str:
    """Format recent notifications as a bulleted list for the overlay."""
    if not items:
        return "No recent notifications."
    lines = ["Recent notifications:"]
    for it in reversed(items[-limit:]):
        app = it.get("app") or "App"
        summary = it.get("summary") or ""
        body = " ".join((it.get("body") or "").split())
        if len(body) > 70:
            body = body[:70].rsplit(" ", 1)[0] + "…"
        text = f"{summary} — {body}" if (summary and body) else (summary or body)
        lines.append(f"• {app}: {text}")
    return "\n".join(lines)


# ---- grouping for review (Hub → Notifications) ----------------------------------------------
_URG_RANK = {"very_urgent": 3, "urgent": 2, "normal": 1}


def group_notifications(rows: list[dict]) -> list[dict]:
    """Pack notifications into one entry per conversation (same app + same sender or group).

    Inside a conversation, notifications an app re-posted as it grew ("A Father: 11 photos" ...
    "A Father: 15 photos") and exact repeats collapse into the newest one. Groups come back
    newest-first; each has: key, app, name, items (newest first), raw_count, latest_ts,
    urgency, draft_row, read_states.
    """
    groups: dict[tuple, dict] = {}
    for r in sorted(rows, key=lambda x: -float(x.get("ts") or 0)):
        app = (r.get("app") or "App").strip()
        name = (r.get("sender") or r.get("summary") or app).strip()
        key = (re.sub(r"\W+", "", app.lower()), re.sub(r"\s+", " ", name.lower()))
        g = groups.get(key)
        if g is None:
            g = groups[key] = {"key": key, "app": app, "name": name, "items": [], "raw_count": 0,
                               "latest_ts": float(r.get("ts") or 0), "urgency": "normal",
                               "draft_row": None, "read_states": set(), "_seen": set()}
        g["raw_count"] += 1
        body = " ".join((r.get("body") or "").split())
        shape = re.sub(r"\d+", "#", body.lower())      # "15 photos" ~ "11 photos": same message, growing
        if _URG_RANK.get(r.get("urgency"), 1) > _URG_RANK.get(g["urgency"], 1):
            g["urgency"] = r.get("urgency")
        if g["draft_row"] is None and (r.get("draft_text") or r.get("draft_status") == "cached"):
            g["draft_row"] = r
        g["read_states"].add(r.get("read_state") or "queued")
        if shape in g["_seen"]:
            continue                                   # an older copy of a message we already have
        g["_seen"].add(shape)
        g["items"].append(r)
    out = []
    for g in groups.values():
        g.pop("_seen", None)
        out.append(g)
    out.sort(key=lambda g: -g["latest_ts"])
    return out
