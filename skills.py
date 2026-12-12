"""Built-in skills: alarms, timers, reminders, calendar, schedule, weather, memory, Hub.

Each skill is a plain function taking string slots. If a slot is missing or ambiguous it
raises NeedInfo(question, slot); Skills.run() asks the user out loud, merges the answer
into that slot and retries. The same functions back both the instant regex fast-path
(Skills.try_handle) and the local LLM agent's tool calls (agent.py).
"""
from __future__ import annotations

import datetime as dt
import random
import re
import subprocess
import sys
import time
import threading
from dataclasses import dataclass, field

import config
import context
import gcal
import store
from when import When, extract_when, fmt_duration, parse_duration, clock

CANCEL_ANSWERS = re.compile(r"^(?:no|nope|nah|cancel|never ?mind|forget it|stop|nothing)\b", re.I)


def _name() -> str:
    """The first name of the person using Delilah, or "" when they haven't given one."""
    try:
        import persona
        return persona.user_name()
    except Exception:
        return ""


def _who() -> str:
    return _name() or "the user"


@dataclass
class Result:
    text: str
    sound: str = "success"      # ui sound to play (sounds/ui/<name>.wav) or ""
    state: str = "done"         # overlay state
    data: dict = field(default_factory=dict)
    spoken: bool = False        # True when text was already streamed to voice.speak_stream


class NeedInfo(Exception):
    def __init__(self, question: str, slot: str, mode: str = "replace"):
        super().__init__(question)
        self.question, self.slot, self.mode = question, slot, mode  # mode: replace | append


def _confirm() -> str:
    return random.choice(config.CONFIRM_REPLIES)


def _clean_label(text: str, patterns) -> str:
    t = text
    for p in patterns:
        t = re.sub(p, " ", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip(" ,.?!")
    t = re.sub(r"^(?:to|for|about|that|called|named|titled)\s+", "", t, flags=re.I)
    t = re.sub(r"\s+(?:to|for|on|at)$", "", t, flags=re.I)
    return t.strip(" ,.?!")


_MEDIA_ONLY = re.compile(r"^(?:[^:]{1,40}:\s*)?(?:sticker|photo|video|gif|audio|voice message|document|"
                         r"\d+ (?:photos?|videos?)(?:, \d+ (?:photos?|videos?))?)\W*$", re.I)


def _no_emoji(s: str) -> str:
    return " ".join("".join(ch for ch in s if ord(ch) < 0x2190 or ch.isalpha()).split())


def _speakable_snippet(snip: str, subject: str = "", max_words: int = 30) -> str:
    """The first sentence or two of an email preview, cleaned up for reading aloud."""
    t = " ".join(snip.split())
    t = re.sub(r"\[(?:image|cid)[^\]]*\]", " ", t, flags=re.I)
    t = re.split(r"\bOn (?:\w{3}, )?\w{3,9} \d{1,2},? \d{4}.{0,80}?wrote:|-{2,}\s*Original Message|\bFrom: .{0,80}Sent:", t)[0]
    t = re.sub(r"<?([\w.+-]+)@[\w-]+(?:\.[\w-]+)+>?", lambda m: re.sub(r"[._+-]+|\d+$", " ", m.group(1)).strip(), t)
    t = re.sub(r"\s+([,.;:!?])", r"\1", " ".join(t.split())).strip(" -|·")
    if not t or t.lower().startswith(subject.lower()[:30]) and len(t) <= len(subject) + 5:
        return ""
    if subject and t.lower().startswith(subject.lower()):
        t = t[len(subject):].strip(" -:|·")
    sents = re.split(r"(?<=[.!?])\s+", t)
    out = ""
    for sn in sents:
        if len((out + " " + sn).split()) > max_words:
            break
        out = (out + " " + sn).strip()
    if not out:
        words = t.split()
        out = " ".join(words[:max_words]).rstrip(",;:") + ("…" if len(words) > max_words else "")
    return out if out.endswith((".", "!", "?", "…")) else out + "."


_URGENT_WORDS = re.compile(r"\s*(?:!urgent|!u\b|\burgent(?:ly)?\b|\basap\b|\bas soon as possible\b|\bright away\b)\s*",
                           re.I)
_HIGH_WORDS = re.compile(r"\s*(?:!high|!h\b|\bhigh priority\b|\bimportant\b|\bpriority\b)\s*", re.I)


def _task_priority(title: str) -> tuple[str, str]:
    """('Pay rent', 'urgent') from 'urgent pay rent'. Priority words leave the title."""
    if _URGENT_WORDS.search(title):
        return " ".join(_URGENT_WORDS.sub(" ", title).split()).strip(" ,.-:") or title, "urgent"
    if _HIGH_WORDS.search(title):
        return " ".join(_HIGH_WORDS.sub(" ", title).split()).strip(" ,.-:") or title, "high"
    return title, "normal"


def _when_or_ask(text: str, question: str, slot: str = "when", need_time: bool = True,
                 allow_past: bool = False) -> When:
    w, _ = extract_when(text or "")
    if not w:
        raise NeedInfo(question, slot)
    if need_time and not w.has_time:
        raise NeedInfo(f"What time {w.spoken()}?", slot, "append")
    if not allow_past and w.dt <= dt.datetime.now():
        raise NeedInfo("That time has already passed. When should it be?", slot)
    return w


class Skills:
    def __init__(self, timers, ask=None, open_hub=None, summarize=None, draft=None,
                 emit=None, cancel_ev=None, stream_speak=None):
        self.timers = timers
        self.ask = ask              # ask(question) -> answer text ("" = no answer)
        self.open_hub_cb = open_hub
        self.summarize_cb = summarize
        self.draft_cb = draft
        self.inbox_cb = None
        self.meeting_cb = None      # set by the GUI: meeting_cb(info|None) drives the pill's meeting view
        self.memo_cb = None         # set by the GUI: memo_cb(info|None) drives the pill's voice memo view
        self.memo_done_cb = None
        self.meeting_done_cb = None # called with the meeting id when its notes are ready
        self.news_cb = None         # set by the GUI: news_cb(info|None) shows headline cards on the overlay
        self.brain = None           # set by the Commander; the evening recap can use the local AI
        self.automation_cb = None   # set by the GUI: automation_cb(info|None) shows the builder steps on the overlay
        self.automation_engine = None        # set by the GUI: inbox_cb(info) updates the overlay's Inbox view
        self.emit_cb = emit
        self.cancel_ev_cb = cancel_ev
        self.stream_speak_cb = stream_speak  # stream_speak(prompt, mode) -> full_text (speaks live)
        self.clipboard_fallback_cb = None
        self.avatar_vis_cb = None
        self.notif_watcher = None
        self.work_tracker = None

    # ------------------------------------------------------------------ clarification loop
    def run(self, fn, **slots) -> Result:
        asked = 0
        while True:
            try:
                return fn(**slots)
            except NeedInfo as e:
                if not self.ask or asked >= config.AGENT_MAX_QUESTIONS + 1:
                    return Result(e.question, "question", "error")
                asked += 1
                ans = (self.ask(e.question) or "").strip()
                if not ans or CANCEL_ANSWERS.match(ans):
                    return Result("Okay, never mind.", "dismiss", "idle")
                old = slots.get(e.slot) or ""
                slots[e.slot] = f"{old} {ans}".strip() if e.mode == "append" else ans

    # ------------------------------------------------------------------ alarms
    def set_alarm(self, time: str = "", label: str = "", repeat: str = "") -> Result:
        if not time.strip():
            raise NeedInfo("What time should I set the alarm for?", "time")
        w, _ = extract_when(f"{time} {repeat}".strip())
        if not w or (not w.has_time and not w.duration):
            raise NeedInfo("What time should I set the alarm for?", "time")
        if w.ambiguous:
            hm = f"{w.dt.hour % 12 or 12}:{w.dt:%M}".replace(":00", "")
            raise NeedInfo(f"{hm} in the morning, or in the evening?", "time", "append")
        self.timers.add("alarm", w.dt, label or "Alarm", w.repeat)
        mins = (w.dt - dt.datetime.now()).total_seconds() / 60
        extra = f" That's in {fmt_duration(mins * 60)}." if 0 < mins < 24 * 60 and not w.repeat else ""
        store.log_event("alarm_set", f"{w.spoken()} {label}")
        return Result(f"Alarm set for {w.spoken()}{f' — {label}' if label else ''}.{extra}", "success")

    def set_timer(self, duration: str = "", label: str = "") -> Result:
        secs = parse_duration(duration or "")
        if not secs:
            raise NeedInfo("For how long?", "duration")
        if secs > 24 * 3600:
            raise NeedInfo("Timers can be up to 24 hours. How long should it be?", "duration")
        return Result(self.timers.add_in(secs, label or "", kind="timer"), "success")

    # ------------------------------------------------------------------ reminders
    def set_reminder(self, when: str = "", text: str = "") -> Result:
        if not text.strip():
            raise NeedInfo("What should I remind you about?", "text")
        w = _when_or_ask(when, "When should I remind you?", "when")
        self.timers.add("reminder", w.dt, text.strip(), w.repeat)
        return Result(f"Okay, I'll remind you {w.spoken()} to {text.strip()}."
                      if not text.lower().startswith(("to ", "about ")) else
                      f"Okay, I'll remind you {w.spoken()} {text.strip()}.", "success")

    # ------------------------------------------------------------------ calendar
    def add_event(self, title: str = "", when: str = "", duration: str = "", location: str = "") -> Result:
        if not title.strip():
            raise NeedInfo("What should I call the event?", "title")
        generic = re.fullmatch(r"(?:an? |the |my )?(meeting|event|appointment|call|session)", title.strip(), re.I)
        if generic:
            raise NeedInfo(f"Sure. What's the {generic.group(1).lower()} about?", "title")
        w, _ = extract_when(when or "")
        if not w:
            raise NeedInfo(f"When is {title}?", "when")
        all_day = False
        if not w.has_time:
            if re.search(r"\ball[- ]day\b", when, re.I):
                all_day = True
            else:
                raise NeedInfo(f"What time {w.spoken()}? Or say all day.", "when", "append")
        if all_day:
            start = dt.datetime.combine(w.dt.date(), dt.time())
            end = start + dt.timedelta(days=1)
        else:
            start = w.dt
            secs = parse_duration(duration or "") or config.CALENDAR_DEFAULT_DURATION_MIN * 60
            end = start + dt.timedelta(seconds=secs)
        clash = [e for e in gcal.list_events(start.timestamp(), end.timestamp()) if not e.get("all_day")]
        res = gcal.add_event(title.strip(), start.timestamp(), end.timestamp(), location.strip(), all_day=all_day)
        if not res.get("ok"):
            return Result(f"I couldn't add that to your calendar: {res.get('error', 'unknown error')}", "error", "error")
        where = " (saved offline; it'll sync when GNOME Calendar is reachable)" if res.get("local") else ""
        dest = "your Google Calendar" if self._is_google(res.get("calendar", "")) else "your calendar"
        msg = f"Added {title.strip()} to {dest} for {w.spoken() if not all_day else w.spoken() + ', all day'}{where}."
        if clash:
            msg += f" Heads up, it overlaps with {clash[0]['title']}."
        return Result(msg, "calendar")

    # ---- connected apps (Hub → Apps): read inboxes, fill in posts; the user presses Post -------
    def read_app_messages(self, app: str = "", category: str = "") -> Result:
        import browser_client
        import connected_apps as ca
        a = ca.find(app)
        if not a:
            raise NeedInfo("Which app? Gmail, LinkedIn, Instagram, Facebook, X, Pinterest or WhatsApp?", "app")
        if a["key"] == "gmail":
            r = self._gmail_from_gnome(category if category in ("urgent", "important", "updates", "casual",
                                                                  "nonsense") else "")
            if r is not None:
                return r
        if ca.signed_in(a["key"]) is False:
            return Result(f"You're not signed in to {a['name']} in my browser yet. Open Apps in the Hub and "
                          f"press Sign in, then ask me again.", "error", "error")
        if self.emit_cb:
            self.emit_cb("searching", f"Opening {a['name']}…")
        if a["key"] == "gmail":
            res = browser_client.open_url(a["inbox"])
            if "accounts.google.com" in (res.get("url") or ""):
                return Result("You're not signed in to Gmail in my browser yet. Open Apps in the Hub and press "
                              "Sign in.", "error", "error")
            js = ("(() => { const x = new XMLHttpRequest(); x.open('GET', '/mail/feed/atom', false); "
                  "x.send(); return x.responseText; })()")
            mails = ca.parse_gmail_atom(str(browser_client.eval_in_browser(js, 8000).get("result") or ""))
            if not mails:
                return Result("No unread email in your Gmail inbox.", "success")
            parts = [f"{m['from'] or 'someone'} about {m['subject'] or 'no subject'}" for m in mails[:4]]
            more = len(mails) > 4
            return Result(f"You have {len(mails)}{'+' if more else ''} unread email{'s' if len(mails) != 1 else ''}. "
                          "Latest: " + "; ".join(parts) + ".", "success", data={"mails": mails})
        res = browser_client.open_url(a["inbox"])
        if not res.get("ok"):
            return Result(f"I couldn't open {a['name']}: {res.get('error', 'browser unavailable')}", "error", "error")
        time.sleep(3.0)                       # these apps keep loading after the page says it's done
        again = browser_client.read_current_page()
        txt = max((res.get("text") or ""), (again.get("text") or ""), key=len)
        url = (again.get("url") or res.get("url") or "").lower()
        if re.search(r"/login|/signin|accounts/login|i/flow/login", url) or \
                (len(txt) < 400 and re.search(r"\b(?:log ?in|sign ?in)\b", txt, re.I)):
            return Result(f"{a['name']} wants you to sign in first. I've left the sign-in page open in the Hub.",
                          "error", "error")
        if a["key"] == "whatsapp" and re.search(r"scan|qr code|link with phone", txt, re.I):
            return Result("WhatsApp needs linking first: scan the QR code shown in the Hub with your phone.",
                          "error", "error")
        if self.summarize_cb:
            ans = (self.summarize_cb(f"{a['name']} page:\n{txt[:3500]}", "inbox") or "").strip()
            if ans:
                return Result(ans, "success")
        return Result(f"I opened your {a['name']} inbox in the Hub, but I couldn't summarize it.", "success")

    def read_inbox(self) -> Result:
        """'What did I miss?': chats that need you plus unread email, in one read-out."""
        r = self._gmail_from_gnome(with_messages=True)
        if r is not None:
            return r
        return self.read_notifications()

    def _gmail_from_gnome(self, category: str = "", with_messages: bool = False) -> Result | None:
        """Unread Gmail through the Google account in GNOME Online Accounts (no browser sign-in),
        sorted into Urgent / Important / Updates / Casual / Nonsense and read out one by one while
        the overlay's Inbox view highlights each email. None when there's no such account, so the
        caller falls back to Delilah's browser."""
        import google_account
        import mail_triage as mt
        if not google_account.account():
            return None
        if self.emit_cb:
            self.emit_cb("searching", "Checking your Gmail…")
        err = ""
        try:
            mt.sync()
        except Exception as e:
            err = str(e)
        rows = mt.inbox()
        msgs = []
        if with_messages and not category:
            try:
                msgs = [g for g in mt.recent_messages(12) if g["category"] in ("urgent", "important")][:4]
            except Exception:
                msgs = []
        if not rows and not msgs:
            if err:
                return Result(f"I couldn't reach Gmail: {err}", "error", "error")
            return Result(f"No unread email from the last {mt.WINDOW_DAYS} days.", "success")
        c = mt.counts(rows)
        order = {k: i for i, k in enumerate(mt.CATEGORIES)}
        if not rows:
            pick, intro = [], ""
        elif category:
            pool = [r for r in rows if r["category"] == category]
            pick = sorted(pool, key=lambda r: (r["read_out"], -r["ts"]))[:5]
            if not pick:
                return Result(f"Nothing {mt.LABELS[category].lower()} in your unread email right now.", "success")
            intro = f"{len(pool)} {mt.LABELS[category].lower()} email{'s' if len(pool) != 1 else ''}."
        else:
            pick = sorted([r for r in rows if r["category"] in ("urgent", "important") and not r["read_out"]],
                          key=lambda r: (order[r["category"]], -r["ts"]))[:5]
            if not pick and not (c["urgent"] or c["important"]):
                pick = sorted([r for r in rows if r["category"] == "casual" and not r["read_out"]],
                              key=lambda r: -r["ts"])[:2]
            names = {k: ("I'd call nonsense" if k == "nonsense" else mt.LABELS[k].lower()) for k in mt.CATEGORIES}
            parts = [f"{c[k]} {names[k]}" for k in mt.CATEGORIES if c.get(k)]
            breakdown = (", ".join(parts[:-1]) + ", and " + parts[-1]) if len(parts) > 1 else parts[0]
            n = len(rows)
            intro = (f"You have {n} unread email{'s' if n != 1 else ''} from the last {mt.WINDOW_DAYS} days: "
                     f"{breakdown}.")
            if not any(r["category"] in ("urgent", "important") and not r["read_out"] for r in rows):
                intro += " Nothing new needs your attention since I last read them." if (c["urgent"] or c["important"]) else \
                    " Nothing urgent or important."
        if msgs:
            people = [_no_emoji(g["name"]) or g["app"] for g in msgs]
            who = (", ".join(people[:-1]) + " and " + people[-1]) if len(people) > 1 else people[0]
            n = len(msgs)
            intro = (f"{n} chat{'s' if n != 1 else ''} worth a look, from {who}. "
                     + (intro if rows else "And no unread email."))
        segs = [(intro, None)]
        queue = []      # (category rank, -time, line, uid): chats and email in one order of need
        for g in msgs:
            name = _no_emoji(g["name"]) or g["app"]
            app = g["app"].split()[0]
            bodies = [" ".join((x.get("body") or x.get("summary") or "").replace("\u200e", "").split())
                      for x in g["items"][:3]]
            if any(re.search(r"\b(?:voice|video) call\b", b, re.I) for b in bodies[:1]):
                line = f"{name} tried to call you on {app}."
            else:
                words = [b for b in bodies if b and not _MEDIA_ONLY.match(b)][:2]
                said = _speakable_snippet(". ".join(reversed(words)), "", max_words=25).rstrip(" .")
                line = f"{name} on {app}: {said}." if said else f"{name} sent you something on {app}."
            queue.append((order[g["category"]], -g["latest_ts"], f"{mt.LABELS[g['category']]}. {line}",
                          f"m{g['items'][0].get('id')}"))
        for r in pick:
            line = f"{mt.LABELS[r['category']]}. From {r['from_name']}: {r['subject']}."
            short = _speakable_snippet(r.get("snippet") or "", r["subject"])
            if short:
                line += f" {short}"
            queue.append((order[r["category"]], -r["ts"], line, r["uid"]))
        segs += [(line, uid) for _, _, line, uid in sorted(queue, key=lambda q: (q[0], q[1]))]
        if not category and c.get("updates"):
            from collections import Counter
            top = [n for n, _ in Counter(r["from_name"] for r in rows if r["category"] == "updates").most_common(3)]
            who = (", ".join(top[:-1]) + " and " + top[-1]) if len(top) > 1 else top[0]
            segs.append((f"The updates are mostly from {who}.", None))
        return self._read_out_mail(segs, rows, with_messages=bool(msgs))

    def _read_out_mail(self, segs: list, rows: list, with_messages: bool = False) -> Result:
        """Speak each segment in order; the overlay highlights the email being read."""
        import mail_triage as mt
        import voice
        n_items = sum(1 for _, u in segs if u is not None)
        idx = {"i": 0}

        def show(uid, reading=True):
            if not self.inbox_cb:
                return
            title = f"Reading {idx['i']} of {n_items}" if (reading and uid is not None) else \
                ("Reading your inbox" if reading else "")
            try:
                self.inbox_cb(mt.overlay_info(rows, current=uid, reading=reading, title=title,
                                              with_messages=with_messages))
            except Exception:
                pass

        def started(uid):
            if uid is not None:
                idx["i"] += 1
                if isinstance(uid, int):
                    mt.mark([uid], read_out=1)
            show(uid)

        show(None)
        # queued, not awaited: the speech queue carries on after this task ends (tasks time out
        # at 60 s, and a long inbox can take longer to read). Stop / "stop" clears the queue.
        last = len(segs) - 1
        for i, (line, uid) in enumerate(segs):
            voice.queue_speak(line, priority=2, on_start=lambda u=uid: started(u),
                              on_done=(lambda: show(None, reading=False)) if i == last else None)
        return Result(segs[0][0], "", "done", spoken=True)

    # ---- meeting notes ---------------------------------------------------------------------
    def _meeting_push(self, info):
        if self.meeting_cb:
            try:
                self.meeting_cb(dict(info, state="recording") if info else None)
            except Exception:
                pass

    def start_meeting_notes(self, mode: str = "online", title: str = "", attendees: str = "") -> Result:
        """Start taking notes: an online call (your mic + the call audio) or an in-person meeting (mic)."""
        import meetings
        if meetings.recording():
            return Result("I'm already taking notes.", "success")
        if not title:
            try:
                ev = meetings.MeetingWatcher(None, None)._calendar_now(time.time())
                if ev:
                    title = ev.get("title") or ""
                    if isinstance(ev.get("attendees"), list):
                        attendees = attendees or ", ".join(ev["attendees"])
            except Exception:
                pass
        mode = "in_person" if mode in ("in_person", "in person", "room") else "online"
        tpl = store.get_setting("meeting_default_template", "") or "general"
        if tpl != "general":
            store.set_setting("meeting_default_template", "general")
        try:
            meetings.start(title, mode, attendees, on_update=self._meeting_push, template=tpl)
        except Exception as e:
            return Result(f"I couldn't start recording: {e}", "error", "error")
        self._meeting_push(meetings.status_info())
        where = "the room" if mode == "in_person" else "the call"
        return Result(
            f"Taking notes from {where}. Keyword listening is muted during the meeting — use the Pill or Hub to mark moments or stop recording.",
            "success",
        )

    # ---- money ---------------------------------------------------------------
    def money_balance(self, account: str = "") -> Result:
        import finance
        accs = finance.accounts()
        if account:
            a = finance.find_account(account)
            if a is None:
                return Result(f"I don't have an account called {account} yet. Say \"I have 50k in {account}\" "
                              "to add it.", "success")
            if a["current"] is None:
                return Result(f"I don't know your {a['name']} balance yet. Tell me what's in it, like "
                              f"\"I have 20k in {a['name']}\", and I'll keep it up to date.", "success")
            return Result(f"{a['name']}: about {finance.say_amount(a['current'], a['currency'])}.", "success")
        known = [a for a in accs if a["current"] is not None]
        if not known:
            return Result("I haven't got any balances yet. Tell me what's in an account, like \"I have 50k in OPay\".",
                          "success")
        ngn = sum(a["current"] for a in known if a["currency"] == "NGN")
        parts = [f"{a['name']} {finance.say_amount(a['current'], a['currency'])}" for a in known]
        missing = [a["name"] for a in accs if a["current"] is None]
        tail = f" I don't know the balance on {', '.join(missing)} yet." if missing else ""
        return Result(f"You have about {finance.say_amount(ngn)} in total: {'; '.join(parts)}.{tail}", "success")

    def money_set_balance(self, account: str, amount: str) -> Result:
        import finance
        val = finance.parse_amount(amount)
        if val is None:
            return Result("I didn't catch the amount. Try \"set my Kuda balance to 25,000\".", "error", "error")
        cur = "USD" if re.search(r"\$|dollar|usd", amount, re.I) else ""
        a = finance.set_balance(account, val, cur)
        return Result(f"Got it: {a['name']} has {finance.say_amount(val, a['currency'])}. I'll keep it updated from "
                      "your bank alerts.", "success")

    def time_spent(self, when: str = "today", activity: str = "") -> Result:
        """Where your computer time went (or how long on one activity), from the work tracker."""
        import activity as act
        return Result(act.time_report(when or "today", activity or ""), "success", "done")

    def money_spent(self, direction: str = "out", when: str = "this month", target: str = "") -> Result:
        import finance
        since, until, label = finance.period(when)
        rows = [r for r in finance.transactions(since, until, direction=direction, limit=100000)
                if not r["own"] and r["currency"] == "NGN"]
        verb = "spent" if direction == "out" else "received"
        if target:
            t = target.lower().strip()
            cat = next((c for c in finance.CATEGORIES if t in c.lower() or c.lower().split()[0].startswith(t[:4])), None)
            hit = [r for r in rows if t in (r["party"] or "").lower() or t in (r["narration"] or "").lower()
                   or (cat and r["category"] == cat)]
            total = sum(r["amount"] for r in hit)
            if not hit:
                return Result(f"Nothing {verb} {'on' if direction == 'out' else 'from'} {target} {label}.", "success")
            if cat:
                return Result(f"You spent {finance.say_amount(total)} on {cat.lower()} {label}, in {len(hit)} "
                              f"payment{'s' if len(hit) != 1 else ''}.", "success")
            who = next((r["party"] for r in hit if t in (r["party"] or "").lower()), target.title())
            return Result(f"You {'sent' if direction == 'out' else 'received'} {finance.say_amount(total)} "
                          f"{'to' if direction == 'out' else 'from'} {who} {label}, in {len(hit)} "
                          f"payment{'s' if len(hit) != 1 else ''}.", "success")
        total = sum(r["amount"] for r in rows)
        if not rows:
            return Result(f"I don't see anything {verb} {label}.", "success")
        msg = f"You {verb} {finance.say_amount(total)} {label}"
        if direction == "out":
            t = finance.totals(since, until)
            top = [f"{c.lower()} {finance.say_amount(v)}" for c, v in t["by_category"][:3]]
            if top:
                msg += ". Most went on " + ", ".join(top)
        return Result(msg + ".", "success")

    def money_subscriptions(self) -> Result:
        import finance
        subs = finance.subscriptions()
        if not subs:
            return Result("I haven't found any subscriptions yet. You can add them on the Finance page.", "success")
        parts = []
        for x in subs[:6]:
            amt = f" {finance.say_amount(x['amount'], x['currency'])}" if x["amount"] else ""
            due = "" if x["days_left"] is None else (" due today" if x["days_left"] == 0 else
                                                      f" due tomorrow" if x["days_left"] == 1 else f" due in {x['days_left']} days")
            parts.append(f"{x['name']}{amt}{due}")
        return Result(f"You have {len(subs)} subscription{'s' if len(subs) != 1 else ''}: " + "; ".join(parts) + ".",
                      "success")

    def money_goals_status(self) -> Result:
        """Report how much the user needs to make per day, per week, and per month, and whether this week's financial goal is met."""
        import finance
        ep = finance.earnings_plan()
        if not ep["has_goals"]:
            return Result(
                "You haven't added any saving plans or financial goals yet. Open the Finance Hub and press New goal or plan to set one up.",
                "success",
            )
        targets = (
            f"To stay on track across your goals, you need to make {finance.say_amount(ep['need_day'])} per day, "
            f"{finance.say_amount(ep['need_week'])} per week, and {finance.say_amount(ep['need_month'])} per month."
        )
        return Result(f"{ep['spoken']} {targets}", "success")

    def money_add_goal(self, name: str, amount: str, kind: str = "saving", cycle: str = "target") -> Result:
        import finance
        val = finance.parse_amount(amount)
        if not val or val <= 0:
            return Result("How much is the target amount for that goal?", "error", "error")
        cur = "USD" if ("$" in amount or "dollar" in amount.lower() or "usd" in amount.lower()) else "NGN"
        clean_name = (name or ("Income goal" if kind == "income" else "Saving plan")).strip().capitalize()
        finance.save_goal(clean_name, val, 0.0, None, "", cur, kind=kind, cycle=cycle)
        pace = finance.goal_pace_preview(val, 0.0, None, cycle)
        kind_lbl = "financial goal" if kind == "income" else "saving plan"
        return Result(
            f"Added your {kind_lbl} for {clean_name} at {finance.say_amount(val, cur)}. "
            f"That works out to {finance.say_amount(pace['per_day'], cur)} a day, "
            f"{finance.say_amount(pace['per_week'], cur)} a week, and "
            f"{finance.say_amount(pace['per_month'], cur)} a month.",
            "success",
        )

    def money_ask(self, question: str) -> Result:
        """Open questions about your money: the local model answers from your figures (never a cloud model)."""
        import finance
        try:
            ans = finance.answer(question, self.brain)
        except Exception as e:
            return Result(f"I couldn't work that out: {e}", "error", "error")
        return Result(ans or "I don't have enough to answer that yet.", "success")

    # ---- voice memos ------------------------------------------------------
    def start_voice_memo(self) -> Result:
        """Record a voice memo; saved with its transcript in Music/memo/<title>/."""
        import meetings
        import memos
        if memos.recording():
            return Result("I'm already recording a memo. Say \"save memo\" when you're done.", "success")
        if meetings.recording():
            return Result("I'm taking meeting notes right now, so I can't record a memo at the same time.", "success")
        try:
            memos.start(on_update=self.memo_cb)
        except Exception as e:
            return Result(f"I couldn't start recording: {e}", "error", "error")
        return Result("Recording. Say \"save memo\" when you're done.", "success")

    def stop_voice_memo(self) -> Result:
        import memos
        if not memos.recording():
            return Result("I'm not recording a memo.", "success")
        memos.stop(self.brain, self.memo_done_cb)
        return Result("Saving your memo.", "success")

    def discard_voice_memo(self) -> Result:
        import memos
        if not memos.recording():
            return Result("I'm not recording a memo.", "success")
        memos.discard()
        return Result("Memo discarded.", "success")

    def pause_voice_memo(self, on: bool = True) -> Result:
        import memos
        if not memos.recording():
            return Result("I'm not recording a memo.", "success")
        memos.pause(on)
        return Result("Memo paused." if on else "Recording again.", "success")

    def stop_meeting_notes(self) -> Result:
        import meetings
        if not meetings.recording():
            return Result("I'm not taking notes right now.", "success")
        rec = meetings.current()
        mins = max(1, int(rec.elapsed() // 60))
        meetings.stop(self.brain, self.meeting_done_cb)
        return Result(f"Stopped after {mins} minute{'s' if mins != 1 else ''}. I'll write the transcript and notes "
                      "now and tell you when they're ready.", "success")

    def mark_meeting(self, note: str = "") -> Result:
        import meetings
        if not meetings.recording():
            return Result("I'm not taking notes right now. Say \"take notes\" to start.", "success")
        meetings.mark(note)
        return Result("Marked.", "success")

    def pause_meeting_notes(self, on: bool = True) -> Result:
        import meetings
        if not meetings.recording():
            return Result("I'm not taking notes right now.", "success")
        meetings.pause(on)
        return Result("Paused the notes. Nothing is recorded until you say resume." if on else "Recording again.",
                      "success")

    def last_meeting(self) -> Result:
        """Read out the overview, decisions and your action items from the latest meeting."""
        import meetings
        ms = [m for m in meetings.all_meetings(10) if m["status"] == "ready"]
        if not ms:
            busy = [m for m in meetings.all_meetings(3) if m["status"] in ("transcribing", "writing")]
            if busy:
                return Result(f"I'm still writing the notes for {busy[0]['title']}: "
                              f"{int(100 * (busy[0]['progress'] or 0))} percent done.", "success")
            return Result("You don't have any meeting notes yet.", "success")
        m = meetings.get(ms[0]["id"])
        n = m["notes"] or {}
        parts = [f"{m['title']}. {n.get('overview', '')}"]
        mine = [a for a in n.get("actions", []) if meetings._is_mine(a.get("owner", ""))]
        if n.get("decisions"):
            parts.append("Decisions: " + "; ".join(d["text"].rstrip(".") for d in n["decisions"][:5]) + ".")
        if mine:
            parts.append("Your action items: " + "; ".join(
                a["task"].rstrip(".") + (f", {a['due']}" if a.get("due") else "") for a in mine[:5]) + ".")
        return Result(" ".join(parts)[:1600], "success")

    def jot_meeting(self, note: str = "") -> Result:
        """Add a human jot bullet to the active (or latest) meeting's Granola notepad."""
        import meetings
        clean = (note or "").strip()
        if not clean:
            return Result("Tell me what you'd like me to jot down.", "question")
        ok = meetings.append_jot(clean)
        if not ok:
            return Result("There's no active or recent meeting to jot into yet.", "dismiss")
        return Result(f"Jotted down: {clean}.", "success")

    def ask_meetings_skill(self, question: str = "") -> Result:
        """Search and answer questions across all past meeting notes & transcripts with citations."""
        import meetings
        q = (question or "").strip()
        if not q:
            return Result("What would you like to ask your meeting history?", "question")
        res = meetings.ask_meetings(q, mid=None, brain=getattr(self, "brain", None))
        ans = re.sub(r"\[#\d+\s*@\s*(\d{1,2}:\d{2}(?::\d{2})?)\]", r"at \1", (res.get("answer") or "")).strip()
        return Result(ans[:1400] or "I couldn't find anything matching that in your meetings.", "success")

    def prep_meeting(self, topic: str = "") -> Result:
        """Spoken pre-call cheat sheet from past meeting decisions, open questions & tasks."""
        import meetings
        info = meetings.prep_brief(topic)
        parts = []
        up = info.get("upcoming")
        if up:
            parts.append(f"Up next: {up.get('title', 'your meeting')}.")
        if info.get("open_tasks"):
            parts.append("Open meeting tasks: " + "; ".join(t["title"] for t in info["open_tasks"][:3]) + ".")
        if info.get("questions"):
            parts.append("Unresolved questions: " + "; ".join(q["text"] for q in info["questions"][:2]) + ".")
        if info.get("decisions") and not parts:
            parts.append("Last decisions: " + "; ".join(d["text"] for d in info["decisions"][:3]) + ".")
        if not parts:
            return Result("You're all clear — no open meeting tasks or unresolved call questions.", "success")
        return Result(" ".join(parts)[:1200], "success")

    # ---- news ------------------------------------------------------------------------------
    def read_news(self, kind: str = "", topic: str = "", auto: bool = False) -> Result:
        """Read an edition (morning / noon / evening + recap), optionally one topic only. The overlay
        stacks each headline card as it's read."""
        import tasks
        import news
        kind = kind if kind in news.EDITIONS else news.current_kind()
        topic = {"finance": "business", "money": "business", "politics": "politics", "technology": "tech",
                 "sport": "sports", "football": "sports", "drama": "celebrity", "gossip": "celebrity",
                 "celebrities": "celebrity", "global": "world", "international": "world"}.get(topic, topic)
        topic = topic if topic in news.TOPICS and topic != "top" else ""
        ed = news.edition(kind)
        if not auto and (not ed or time.time() - ed.get("created", 0) > 30 * 60):
            if self.emit_cb:
                self.emit_cb("searching", "Getting the latest news…")
            if self.news_cb:
                self.news_cb({"title": news.EDITION_LABELS[kind], "show": True, "reading": True, "cards": [],
                              "shown": 0, "intro": "Getting the latest headlines…"})
            tasks.keep_alive()
            try:
                ed = news.build(kind, brain=self.brain)
            except Exception as e:
                return Result(f"I couldn't get the news right now: {e}", "error", "error")
            tasks.keep_alive()
        if not ed:
            return Result("I couldn't get the news right now.", "error", "error")
        if topic:
            # one topic: a fresh list from the last day, your country first, then the world
            cands = [st for st in news.stories(time.time() - 20 * 3600, None, [topic]) if st["topic"] == topic]
            loc = [st for st in cands if st["region"] == "local"][:4]
            glob = [st for st in cands if st["region"] != "local"][:3]
            if loc or glob:
                ed = dict(ed, local=loc, recap="", **{"global": glob})
        segs = news.script(ed, topic)
        if not topic:
            news.mark_delivered(kind)
        return self._read_out_news(segs, ed, topic)

    def _read_out_news(self, segs: list, ed: dict, topic: str = "") -> Result:
        import news
        import voice
        cards = []
        for _, st in segs:
            if st is not None and not any(c["key"] == (news.overlay_card(st)["key"]) for c in cards):
                cards.append(news.overlay_card(st))
        label = news.EDITION_LABELS[ed["kind"]] + (f" · {news.TOPIC_LABELS[topic]}" if topic else "")
        state = {"shown": 0}

        def show(key=None, reading=True):
            if not self.news_cb:
                return
            n = len(cards)
            title = f"{label} · {state['shown']} of {n}" if (reading and state["shown"]) else label
            try:
                self.news_cb({"title": title, "reading": reading, "show": reading, "cards": cards,
                              "shown": state["shown"] if reading else n, "current": key, "kind": ed["kind"]})
            except Exception:
                pass

        def started(st):
            key = None
            if st is not None:
                key = news.overlay_card(st)["key"]
                i = next((j for j, c in enumerate(cards) if c["key"] == key), None)
                if i is not None:
                    state["shown"] = max(state["shown"], i + 1)
            show(key)

        show(None)
        last = len(segs) - 1
        for i, (line, st) in enumerate(segs):
            voice.queue_speak(line, priority=2, on_start=lambda x=st: started(x),
                              on_done=(lambda: show(None, reading=False)) if i == last else None)
        return Result(segs[0][0], "", "done", spoken=True)

    def news_topics(self, add: str = "", remove: str = "") -> Result:
        """Change which news topics Delilah covers."""
        import news
        s = news.settings()
        topics = list(s["topics"])
        alias = {"finance": "business", "technology": "tech", "sport": "sports", "drama": "celebrity",
                 "gossip": "celebrity", "celebrities": "celebrity", "global": "world", "international": "world"}
        def norm(t):
            t = alias.get(t.strip().lower(), t.strip().lower())
            return t if t in news.TOPICS else ""
        a, r = norm(add), norm(remove)
        if a and a not in topics:
            topics.append(a)
        if r in topics:
            topics.remove(r)
        news.save_settings(topics=topics)
        names = [news.TOPIC_LABELS[t].lower() for t in topics]
        listed = (", ".join(names[:-1]) + " and " + names[-1]) if len(names) > 1 else (names[0] if names else "just top stories")
        return Result(f"Your news now covers {listed}.", "success")

    # ---- automations ---------------------------------------------------------------------
    _YES = re.compile(r"^(?:yes|yeah|yep|yup|sure|ok(?:ay)?|save(?: it)?|do it|go ahead|sounds good|perfect|correct|"
                      r"that'?s (?:right|correct|good|it)|please|absolutely|of course)\b", re.I)
    _NO = re.compile(r"^(?:no|nope|nah|not (?:yet|really)|wait|change|actually)\b", re.I)
    _DONE = re.compile(r"^(?:no|nope|nah|nothing(?: else)?|that'?s (?:it|all|everything)|done|i'?m done|finish|"
                       r"that will do|no more|nothing more)\b", re.I)
    _CANCEL = re.compile(r"^(?:cancel|stop|never ?mind|forget (?:it|about it)|quit|exit|abort)\b", re.I)
    _BACK = re.compile(r"^(?:go back|back|previous|undo)\b", re.I)

    def create_automation(self, text: str = "") -> Result:
        """Build an automation by talking: about -> trigger -> what happens -> save.
        The overlay shows the steps and fills each one in as you answer."""
        import automations as au
        import tasks
        st = {"name": "", "about": "", "trigger": None, "actions": []}
        labels = [("about", "About"), ("trigger", "Trigger"), ("actions", "Then"), ("save", "Save")]

        def value(k):
            if k == "about":
                return st["name"]
            if k == "trigger":
                return au.describe_trigger(st["trigger"]) if st["trigger"] else ""
            if k == "actions":
                return ", then ".join(au.describe_action(x) for x in st["actions"])
            return ""

        def show(cur, question="", done=False, saved=False, note=""):
            if not self.automation_cb:
                return
            order = [k for k, _ in labels]
            ci = order.index(cur) if cur in order else len(order)
            self.automation_cb({
                "title": "New automation" if not saved else "Automation saved",
                "question": question, "done": done, "saved": saved, "note": note,
                "steps": [{"key": k, "label": lb, "value": value(k),
                           "state": "done" if ((i < ci and (value(k) or k == "save")) or (done and saved))
                           else ("current" if i == ci and not done else "todo")}
                          for i, (k, lb) in enumerate(labels)],
            })

        def ask(step, q):
            show(step, q)
            tasks.keep_alive()
            a = (self.ask(q) if self.ask else "") or ""
            tasks.keep_alive()
            a = a.strip()
            if not a:
                show(step, q)
                tasks.keep_alive()
                a = ((self.ask("Sorry, I didn't catch that. " + q) if self.ask else "") or "").strip()
                tasks.keep_alive()
            return a

        def finish_draft(msg: str) -> Result:
            if st["trigger"] or st["actions"]:
                try:
                    acts = st["actions"] or [{"type": "say", "text": st["name"] or "Automation"}]
                    au.save({"name": st["name"] or "Draft automation", "about": st["about"], "enabled": 0,
                             "trigger": st["trigger"] or {"type": "voice", "phrase": (st["name"] or "draft").lower()},
                             "actions": acts})
                    msg += " I kept what we have as a draft, switched off, on the Automations page in the Hub."
                except Exception:
                    pass
            show("save", done=True, note=msg)
            if self.automation_cb:
                threading.Timer(6.0 if (st["trigger"] or st["actions"]) else 2.5, lambda: self.automation_cb(None)).start()
            return Result(msg, "dismiss", "idle")

        def name_from(txt: str) -> str:
            n = re.sub(r"^(?:it'?s |it is |this is |the automation is |i want )?(?:about |for |to |one (?:for|to) )?"
                       r"(?:my |a |an |the )?", "", txt.strip(), flags=re.I)
            n = re.split(r"\b(?:when(?:ever)?|every|each|at \d|that|which|so that|then)\b|,", n, flags=re.I)[0].strip(" .")
            n = " ".join(n.split()[:6])
            return (n[:1].upper() + n[1:]) if n else ""

        def absorb(txt: str):
            r = au.parse_sentence(txt)
            if r["trigger"] and not st["trigger"]:
                st["trigger"] = r["trigger"]
            if r["actions"] and not st["actions"]:
                if r["trigger"] or len(r["actions"]) > 1 or st["trigger"]:
                    st["actions"] = r["actions"]
            return r

        # 0. anything already said ("create an automation that opens Slack every weekday at 9")
        first = au.parse_sentence(text)
        rest = first["about"]
        if rest and len(rest.split()) >= 2:
            st["about"] = rest
            absorb(rest)
            st["name"] = name_from(rest) if not st["trigger"] or len(rest.split()) < 7 else ""

        # 1. about
        if not st["name"]:
            if st["actions"]:
                st["name"] = name_from(au.describe_action(st["actions"][0]))
            else:
                a = ask("about", "Sure! What is the automation about?")
                if not a or self._CANCEL.match(a):
                    return finish_draft("Okay, no automation.")
                st["about"] = a
                absorb(a)
                st["name"] = name_from(a) or "My automation"

        # 2. trigger, 3. actions, 4. confirm (with back / change)
        step, tries, asked_more = "trigger", 0, False
        for _ in range(14):
            if step == "trigger":
                if st["trigger"]:
                    step = "actions"
                    continue
                q = ("What should start it? For example: every weekday at 9, when I get an urgent email, "
                     "when I say good morning, or 10 minutes before meetings.") if tries == 0 else \
                    "I didn't get a trigger from that. Try something like: every morning at 8, or when I open Spotify."
                a = ask("trigger", q)
                if not a or self._CANCEL.match(a):
                    return finish_draft("Okay, I've stopped.")
                r = au.parse_sentence(a if re.match(r"^(?:when|whenever|every|each|at|if|on|daily|\d)", a, re.I)
                                      else f"when {a}")
                if not r["trigger"] and re.match(r"^(?:say|when i say)\b", a, re.I) is None and len(a.split()) <= 4 \
                        and not re.search(r"\d", a):
                    r = {"trigger": None, "actions": []}
                if r["trigger"]:
                    st["trigger"] = r["trigger"]
                    if r["actions"] and not st["actions"]:
                        st["actions"] = r["actions"]
                    tries = 0
                    step = "actions"
                else:
                    tries += 1
                    if tries >= 3:
                        return finish_draft("I couldn't work out the trigger.")
                continue
            if step == "actions":
                if not st["actions"]:
                    a = ask("actions", "And what should happen next?")
                    if not a or self._CANCEL.match(a):
                        return finish_draft("Okay, I've stopped.")
                    if self._BACK.match(a):
                        st["trigger"] = None
                        step = "trigger"
                        continue
                    st["actions"] = au.parse_actions(a, st["trigger"]["type"])
                    if not st["actions"]:
                        continue
                    asked_more = False
                for _more in range(0 if asked_more else 4):
                    problem = au.validate({"trigger": st["trigger"], "actions": st["actions"]})
                    if problem and "send" in problem:
                        st["actions"] = [x for x in st["actions"] if not (x["type"] == "command" and
                                                                          au._NEVER_SEND.search(x["text"]))]
                        a = ask("actions", problem + " What should I do instead?")
                        if not a or self._CANCEL.match(a):
                            return finish_draft("Okay, I've stopped.")
                        st["actions"] += au.parse_actions(a, st["trigger"]["type"])
                        continue
                    if any(x["type"] == "shell" for x in st["actions"]):
                        st["actions"] = [x for x in st["actions"] if x["type"] != "shell"]
                        a = ask("actions", "Terminal commands can only be added in the Hub, to be safe. "
                                           "Anything else for me to do?")
                    else:
                        a = ask("actions", "Got it. Anything else after that?")
                    if not a or self._DONE.match(a) or self._YES.match(a) and len(a.split()) <= 2 and not st["actions"]:
                        break
                    if self._CANCEL.match(a):
                        return finish_draft("Okay, I've stopped.")
                    if self._YES.match(a) and len(a.split()) <= 2:
                        a = ask("actions", "What else should happen?")
                        if not a or self._DONE.match(a):
                            break
                    st["actions"] += au.parse_actions(a, st["trigger"]["type"])
                if not st["actions"]:
                    continue
                asked_more = True
                step = "save"
                continue
            if step == "save":
                draft = {"name": st["name"], "about": st["about"], "trigger": st["trigger"], "actions": st["actions"]}
                a = ask("save", f"Here it is. {au.spoken(draft)} Shall I save it?")
                if self._CANCEL.match(a or ""):
                    return finish_draft("Okay, I've dropped it.")
                if a and self._YES.match(a) and not re.search(r"\bbut\b|\bchange\b", a, re.I):
                    try:
                        aid = au.save(draft)
                    except ValueError as e:
                        return finish_draft(str(e))
                    saved = au.get(aid) or draft
                    tail = ""
                    tr = st["trigger"]
                    if tr["type"] == "voice":
                        tail = f" Just say “{tr['phrase']}” to run it."
                    elif tr["type"] == "webhook":
                        tail = " Its webhook address is on the Automations page in the Hub."
                    msg = f"Saved “{saved['name']}”. It's on.{tail}"
                    show("save", done=True, saved=True, note=au.describe(saved))
                    if self.automation_cb:
                        threading.Timer(9.0, lambda: self.automation_cb(None)).start()
                    return Result(msg, "success")
                if not a:
                    return finish_draft("I'll leave it for now.")
                low_a = a.lower()
                r = au.parse_sentence(re.sub(r"^(?:no|nope|actually|change it|wait)[,.]?\s*(?:to\s+)?", "", a, flags=re.I))
                if r["trigger"]:
                    st["trigger"] = r["trigger"]
                if r["actions"] and (r["trigger"] or not re.search(r"\b(?:trigger|start|when)\b", low_a)):
                    st["actions"] = r["actions"]
                if not r["trigger"] and not r["actions"] or re.fullmatch(r"(?:no|nope|change it)", low_a.strip(" .")):
                    a2 = ask("save", "What should I change: what starts it, or what happens?")
                    if re.search(r"\b(?:start|trigger|when|time)\b", a2 or "", re.I):
                        st["trigger"] = None
                        step = "trigger"
                    elif re.search(r"\b(?:happen|do|action|then)\b", a2 or "", re.I):
                        st["actions"] = []
                        step = "actions"
                    elif not a2 or self._CANCEL.match(a2):
                        return finish_draft("Okay, I'll leave it.")
                continue
        return finish_draft("Let's finish this one in the Hub.")

    def run_automation(self, name: str = "") -> Result:
        import automations as au
        a = au.find(name)
        if not a:
            return Result(f"I don't have an automation called {name}.", "error", "error")
        eng = getattr(self, "automation_engine", None)
        if eng is None:
            return Result("Automations aren't running right now.", "error", "error")
        eng.run(a, {"text": f"run {a['name']}"}, manual=True)
        return Result(f"Running {a['name']}.", "", "done", spoken=True)

    def list_automations(self) -> Result:
        import automations as au
        autos = au.all_automations()
        if not autos:
            return Result("You don't have any automations yet. Say: create an automation.", "success")
        on = [a for a in autos if a["enabled"]]
        parts = [f"{a['name']}: {au.describe_trigger(a['trigger']).lower()}" for a in on[:5]]
        off = len(autos) - len(on)
        return Result(f"You have {len(on)} automation{'s' if len(on) != 1 else ''} on. " + "; ".join(parts) + "."
                      + (f" {off} more are switched off." if off else ""), "success")

    def toggle_automation(self, name: str = "", on: bool = True) -> Result:
        import automations as au
        a = au.find(name)
        if not a:
            return Result(f"I don't have an automation called {name}.", "error", "error")
        au.set_enabled(a["id"], on)
        return Result(f"{a['name']} is {'on' if on else 'off'}.", "success")

    def sort_mail_sender(self, sender: str = "", category: str = "") -> Result:
        """'Put emails from Indeed in updates': remember a category for a sender."""
        import mail_triage as mt
        cat = {"update": "updates", "spam": "nonsense", "junk": "nonsense", "rubbish": "nonsense",
               "useless": "nonsense"}.get(category.lower().strip(), category.lower().strip())
        if cat not in mt.CATEGORIES:
            raise NeedInfo("Which category? Urgent, important, updates, casual or nonsense?", "category")
        who = sender.strip().strip(".").lower()
        if not who:
            raise NeedInfo("Emails from whom?", "sender")
        rows = mt.inbox(limit=2000, unread_only=False)
        if "@" in who:
            target = who if not who.startswith("@") else who
        else:
            hits = [r for r in rows if who in r["from_name"].lower() or who in r["from_addr"]]
            addrs = sorted({r["from_addr"] for r in hits})
            if not addrs:
                return Result(f"I haven't seen any email from {sender} yet, so I can't tell which address that is.",
                              "error", "error")
            doms = {a.split("@")[-1] for a in addrs}
            target = addrs[0] if len(addrs) == 1 else ("@" + doms.pop() if len(doms) == 1 else addrs[0])
            sender = hits[0]["from_name"] if len({h["from_name"] for h in hits}) == 1 else sender.strip()
        mt.set_rule(target, cat)
        if self.inbox_cb:
            try:
                self.inbox_cb(mt.overlay_info())
            except Exception:
                pass
        return Result(f"Okay, emails from {sender.strip()} will go under {mt.LABELS[cat]} from now on.", "success")

    def post_to_app(self, app: str = "", text: str = "", topic: str = "") -> Result:
        import browser_client
        import connected_apps as ca
        import persona
        a = ca.find(app)
        if not a:
            raise NeedInfo("Where should I post it? LinkedIn, X, Facebook, Instagram or Pinterest?", "app")
        text = (text or "").strip().strip('"“”')
        if not text and topic and self.draft_cb:
            kind = "caption" if a["key"] in ("instagram", "pinterest") else ("email" if a["key"] == "gmail" else "post")
            text = (self.draft_cb(f"Write a short {a['name']} {kind} about: {topic}. Plain text, friendly, "
                                  f"under 500 characters, at most 3 hashtags.") or "").strip().strip('"')
        if not text:
            raise NeedInfo("What should the post say?", "text")
        if a["key"] == "gmail":
            import google_account
            if google_account.account():
                subject = (topic or text.split(".")[0])[:70].strip()
                try:
                    acct = google_account.gmail_save_draft(text, subject=subject[:1].upper() + subject[1:])
                except Exception as e:
                    return Result(f"I couldn't save the draft to Gmail: {e}", "error", "error")
                return Result(f"I've saved it to your Gmail drafts ({acct}). Add who it's to, check it, and "
                              "press Send yourself.", "success", data={"text": text})
        if ca.signed_in(a["key"]) is False:
            browser_client.open_url(a["login"])
            persona.copy_to_clipboard(text)
            return Result(f"You're not signed in to {a['name']} yet, so I've opened the sign-in page in the Hub. "
                          "Your post is on the clipboard for when you're in.", "success")
        url, prefilled = ca.compose_url(a, text)
        persona.copy_to_clipboard(text)
        browser_client.open_url(url)
        if prefilled:
            msg = f"I've opened {a['name']} with your post filled in. Check it, then press Post yourself."
        else:
            msg = (f"I've opened {a['name']} and put your post on the clipboard. Open the composer, paste it with "
                   "Control V, and press Post when you're happy.")
        if a["key"] in ("instagram", "pinterest"):
            msg += " You'll need to add the image."
        return Result(msg, "success", data={"text": text})

    # ---- disk space (read-only: Delilah reports, the user decides what to delete) -------------
    def analyze_disk(self, focus: str = "") -> Result:
        import disk_usage
        data = disk_usage.cached()
        if data is None:
            if self.emit_cb:
                self.emit_cb("thinking", "Measuring what's using your disk… about half a minute")
            ev = self.cancel_ev_cb() if self.cancel_ev_cb else None
            data = disk_usage.scan(cancel_ev=ev)
            if data.get("partial"):
                return Result("Okay, I stopped the disk check.", "dismiss", "idle")
        msg = disk_usage.spoken_summary(data)
        if re.search(r"\b(?:delete|remove|clean|clear|free up)\b", focus, re.I):
            msg = "I can only look, not delete, so you stay in control of your files. " + msg
        return Result(msg, "success", data={"usage": data.get("usage")})

    # ---- Google Calendar link + planning --------------------------------------------------
    def connect_calendar(self, check_only: bool = False) -> Result:
        st = gcal.status(max_age=0)
        if st.get("google"):
            acct = ", ".join(st.get("accounts") or []) or "your Google account"
            tgt = (st.get("write_target") or {}).get("name", "your main calendar")
            return Result(f"Google Calendar is already connected through {acct}. I read all its calendars, "
                          f"and new events go to {tgt}.", "success")
        if check_only:
            return Result("No, Google Calendar isn't connected yet. Say \"connect my Google Calendar\" "
                          "and I'll open the sign-in.", "success")
        gcal.connect_google()
        return Result("I've opened Google sign-in. Sign in, and leave Calendar switched on. "
                      "After that I can read your Google events and add new ones there.", "success")

    @staticmethod
    def _day_window(d: dt.date) -> tuple[dt.datetime, dt.datetime] | None:
        """Planning hours on day d; for today, from now (rounded up to the next quarter hour)."""
        start = dt.datetime.combine(d, dt.time(config.PLAN_DAY_START_HOUR))
        end = dt.datetime.combine(d, dt.time()) + dt.timedelta(hours=config.PLAN_DAY_END_HOUR)
        if d == dt.date.today():
            now = dt.datetime.now().replace(second=0, microsecond=0)
            now += dt.timedelta(minutes=(-now.minute) % 15)
            start = max(start, now)
        return (start, end) if end > start else None

    @staticmethod
    def _split_duration(text: str) -> tuple[float | None, str]:
        """Pull "for 2 hours"/"a 30 minute"/"90 minutes" out of text; returns (seconds, rest)."""
        pat = (r"\b(?:for\s+)?((?:\d+(?:\.\d+)?|an?|one|two|three|four|five|six|half an?)\s*[- ]?"
               r"(?:hours?|hrs?|minutes?|mins?))\b")
        m = re.search(pat, text, re.I)
        if not m:
            return None, text
        secs = parse_duration(m.group(1).replace("-", " "))
        return secs, re.sub(r"\s{2,}", " ", re.sub(pat, " ", text, flags=re.I)).strip()

    @staticmethod
    def _span(a: dt.datetime, b: dt.datetime) -> str:
        """'9 to 11 AM', '11 AM to 1 PM'."""
        sa, sb = clock(a, short=True), clock(b, short=True)
        if sa[-2:] == sb[-2:]:
            sa = sa[:-3]
        return f"{sa} to {sb}"

    @staticmethod
    def _day_name(d: dt.date) -> str:
        today = dt.date.today()
        return "today" if d == today else "tomorrow" if d == today + dt.timedelta(days=1) else \
            d.strftime("%A") if 0 < (d - today).days < 7 else d.strftime("%A, %B ") + str(d.day)

    def find_free_time(self, day: str = "", duration: str = "") -> Result:
        secs, rest = self._split_duration(f"{duration} {day}".strip())
        if re.search(r"\b(?:week|next few days)\b", rest, re.I):
            return self._free_week()
        w, _ = extract_when(rest or "today")
        d = w.dt.date() if w else dt.date.today()
        win = self._day_window(d)
        if not win:
            d = d + dt.timedelta(days=1)
            win = self._day_window(d)
        need_min = int((secs or 30 * 60) // 60)
        start, end = win
        slots = gcal.free_slots(start.timestamp(), end.timestamp(), need_min)
        busy = [e for e in gcal.list_events(start.timestamp(), end.timestamp()) if not e.get("all_day")]
        name = self._day_name(d)
        lead = f"You have {len(busy)} event{'s' if len(busy) != 1 else ''} {name}. " if busy else ""
        if not slots:
            return Result(f"{lead}You're booked up {name}; there's no free {fmt_duration(need_min * 60)} "
                          f"between {self._span(start, end)}.", "success", data={"slots": []})
        parts = []
        for a, b in slots[:4]:
            da, db = dt.datetime.fromtimestamp(a), dt.datetime.fromtimestamp(b)
            parts.append(f"from {clock(da, short=True)} on" if b >= end.timestamp() and len(slots) > 1
                         else self._span(da, db))
        if len(parts) > 1:
            parts[-1] = "and " + parts[-1]
        free = "the whole day, " + self._span(start, end) if len(slots) == 1 and slots[0] == (start.timestamp(), end.timestamp()) \
            else (", " if len(parts) > 2 else " ").join(parts)
        return Result(f"{lead}You're free {name} {free}.", "success", data={"slots": slots})

    def _free_week(self) -> Result:
        rows = []
        for i in range(7):
            d = dt.date.today() + dt.timedelta(days=i)
            win = self._day_window(d)
            if not win:
                continue
            free = sum(b - a for a, b in gcal.free_slots(win[0].timestamp(), win[1].timestamp(), 30))
            n = len([e for e in gcal.list_events(win[0].timestamp(), win[1].timestamp()) if not e.get("all_day")])
            rows.append((d, free / 3600, n))
        if not rows:
            return Result("I couldn't read your week.", "error", "error")
        busiest = max(rows, key=lambda r: r[2])
        freest = sorted(rows, key=lambda r: -r[1])[:2]
        total = sum(r[2] for r in rows)
        msg = f"You have {total} event{'s' if total != 1 else ''} in the next 7 days. "
        if busiest[2]:
            msg += f"{self._day_name(busiest[0]).capitalize()} is busiest with {busiest[2]}. "
        msg += "Most free time: " + " and ".join(
            f"{self._day_name(d)} ({round(h)} hour{'s' if round(h) != 1 else ''})" for d, h, _ in freest) + "."
        return Result(msg, "success", data={"days": [(d.isoformat(), h, n) for d, h, n in rows]})

    def plan_event(self, title: str = "", day: str = "", duration: str = "") -> Result:
        """Book `title` into the first free slot that fits: on `day`, else over the next 7 days."""
        secs, rest = self._split_duration(f"{duration} {day}".strip())
        t_secs, title = self._split_duration(title or "")
        secs = secs or t_secs
        title = re.sub(r"^(?:an?|some|my)\s+", "", (title or "").strip(" ,."), flags=re.I)
        if not title:
            raise NeedInfo("What should I plan?", "title")
        w, _ = extract_when(rest) if rest else (None, "")
        if w and w.has_time:          # an exact time was given: that's just an event
            return self.add_event(title, rest, duration=f"{int((secs or 0) // 60)} minutes" if secs else "")
        secs = secs or config.CALENDAR_DEFAULT_DURATION_MIN * 60
        days = [w.dt.date()] if w else [dt.date.today() + dt.timedelta(days=i) for i in range(7)]
        for d in days:
            win = self._day_window(d)
            if not win:
                continue
            for a, b in gcal.free_slots(win[0].timestamp(), win[1].timestamp(), int(secs // 60)):
                st = dt.datetime.fromtimestamp(a)
                st += dt.timedelta(minutes=(-st.minute) % 15)
                if st.timestamp() + secs > b:
                    continue
                en = st + dt.timedelta(seconds=secs)
                res = gcal.add_event(title[:1].upper() + title[1:], st.timestamp(), en.timestamp())
                if not res.get("ok"):
                    return Result(f"I couldn't add that: {res.get('error', 'unknown error')}", "error", "error")
                cal = " in your Google Calendar" if self._is_google(res.get("calendar", "")) else ""
                return Result(f"Planned {title} {self._day_name(d)} from {self._span(st, en)}{cal}, "
                              f"the first free {fmt_duration(secs)}.", "calendar")
        span = self._day_name(days[0]) if w else "in the next week"
        return Result(f"I couldn't find a free {fmt_duration(secs)} {span} between "
                      f"{config.PLAN_DAY_START_HOUR}:00 and {config.PLAN_DAY_END_HOUR}:00.", "error", "error")

    @staticmethod
    def _is_google(cal_name: str) -> bool:
        st = gcal.status()
        return any(c["name"] == cal_name and c.get("provider") == "google" for c in st.get("calendars", []))

    def get_schedule(self, day: str = "today") -> Result:
        w, _ = extract_when(day or "today")
        d = (w.dt.date() if w else dt.date.today())
        start = dt.datetime.combine(d, dt.time())
        end = start + dt.timedelta(days=1)
        if d == dt.date.today():
            start = max(start, dt.datetime.now() - dt.timedelta(minutes=30))
        events = gcal.list_events(start.timestamp(), end.timestamp())
        items = [(e["start"], e["title"] + (" (all day)" if e.get("all_day") else "")) for e in events]
        for r in self.timers.upcoming():
            if start.timestamp() <= r["fire_at"] < end.timestamp():
                items.append((r["fire_at"], f"{r['kind']}: {r['label']}"))
        items.sort()
        name = "today" if d == dt.date.today() else ("tomorrow" if d == dt.date.today() + dt.timedelta(days=1)
                                                     else d.strftime("%A"))
        if not items:
            return Result(f"Nothing on your schedule {name}.", "success", data={"items": []})
        spoken = []
        for ts, title in items[:6]:
            t = clock(dt.datetime.fromtimestamp(ts), short=True)
            spoken.append(f"{title} at {t}" if "(all day)" not in title else title)
        more = f", and {len(items) - 6} more" if len(items) > 6 else ""
        head = f"You have {len(items)} thing{'s' if len(items) != 1 else ''} {name}: "
        return Result(head + "; ".join(spoken) + more + ".", "success", data={"items": items})

    # ------------------------------------------------------------------ list / cancel
    def list_alarms(self, kind: str = "") -> Result:
        kinds = (kind,) if kind in ("alarm", "timer", "reminder") else ("alarm", "timer", "reminder")
        rows = self.timers.upcoming(kinds)
        if not rows:
            return Result(f"You don't have any {kind or 'alarms, timers or reminders'} set.", "success")
        parts = []
        for r in rows[:6]:
            w = When(dt.datetime.fromtimestamp(r["fire_at"]), True, repeat=r["repeat"] or "")
            if r["kind"] == "timer":
                left = r["fire_at"] - dt.datetime.now().timestamp()
                parts.append(f"a timer with {fmt_duration(max(0, left))} left")
            else:
                art = "an" if r["kind"] == "alarm" else "a"
                parts.append(f"{art} {r['kind']} {w.spoken()}" + (f" for {r['label']}" if r["label"] not in ("Alarm", "") else ""))
        if len(parts) > 1:
            parts[-1] = "and " + parts[-1]
        return Result("You have " + (", " if len(parts) > 2 else " ").join(parts) + ".", "success")

    def cancel(self, kind: str = "", what: str = "") -> Result:
        kind = kind.rstrip("s") if kind else ""
        if kind in ("event", "meeting", "appointment"):
            return self._cancel_event(what)
        kinds = (kind,) if kind in ("alarm", "timer", "reminder") else ("alarm", "timer", "reminder")
        rows = self.timers.upcoming(kinds)
        if not rows:
            return Result(f"There's no {kind or 'alarm, timer or reminder'} to cancel.", "error", "error")
        if what and re.search(r"\b(all|every|both)\b", what, re.I):
            for r in rows:
                self.timers.cancel(r["id"])
            return Result(f"Cancelled {len(rows)} {kind or 'item'}{'s' if len(rows) != 1 else ''}.", "dismiss")
        pick = rows
        if what:
            w, rest = extract_when(what)
            if w:
                pick = [r for r in rows if abs(r["fire_at"] - w.dt.timestamp()) < 90] or \
                       [r for r in rows if dt.datetime.fromtimestamp(r["fire_at"]).strftime("%H:%M") == w.dt.strftime("%H:%M")]
            if rest and (not w or not pick):
                from rapidfuzz import fuzz
                pick = [r for r in rows if fuzz.partial_ratio(rest.lower(), r["label"].lower()) >= 70]
        if len(pick) == 1:
            r = pick[0]
            self.timers.cancel(r["id"])
            when = When(dt.datetime.fromtimestamp(r["fire_at"]), True).spoken()
            return Result(f"Cancelled the {r['kind']} for {when}.", "dismiss")
        if not pick:
            return Result(f"I couldn't find that {kind or 'item'}.", "error", "error")
        opts = ", ".join(When(dt.datetime.fromtimestamp(r["fire_at"]), True).spoken() for r in pick[:4])
        raise NeedInfo(f"You have {len(pick)}: {opts}. Which one, or all of them?", "what")

    def _cancel_event(self, what: str) -> Result:
        now = dt.datetime.now()
        events = gcal.list_events(now.timestamp(), (now + dt.timedelta(days=30)).timestamp())
        if not events:
            return Result("You don't have any upcoming events.", "error", "error")
        if not what:
            raise NeedInfo("Which event should I remove?", "what")
        from rapidfuzz import fuzz
        scored = sorted(((fuzz.partial_ratio(what.lower(), e["title"].lower()), e) for e in events),
                        key=lambda x: -x[0])
        if scored[0][0] < 65:
            return Result(f"I couldn't find an event like {what}.", "error", "error")
        e = scored[0][1]
        if self.ask:
            when = When(dt.datetime.fromtimestamp(e["start"]), True).spoken()
            q = f"Remove {e['title']} on {when}?"
            ans = self.ask(q) or ""
            import decisions
            if not decisions.is_yes(q, ans):
                return Result("Okay, I left it.", "dismiss", "idle")
        ok = gcal.delete_event(e["uid"], e.get("calendar", ""))
        return Result(f"Removed {e['title']}." if ok else "I couldn't remove that event.",
                      "dismiss" if ok else "error", "done" if ok else "error")

    # ------------------------------------------------------------------ weather
    def get_weather(self, day: str = "today") -> Result:
        off = 0
        if re.search(r"\btomorrow\b", day or "", re.I):
            off = 1
        else:
            w, _ = extract_when(day or "")
            if w:
                off = max(0, (w.dt.date() - dt.date.today()).days)
        return Result(context.weather_sentence(off), "success")

    # ------------------------------------------------------------------ memory
    def remember(self, fact: str = "") -> Result:
        fact = fact.strip().rstrip(".")
        if not fact:
            raise NeedInfo("What should I remember?", "fact")
        m = re.match(r"^(?:that )?(.+?)\s+(?:is|are|=)\s+(.+)$", fact, re.I)
        key, value = (m.group(1), m.group(2)) if m else (fact, fact)
        key = re.sub(r"^(?:my|the)\s+", "", key, flags=re.I)
        store.remember(key, value)
        return Result(f"Got it. I'll remember your {key} is {value}." if m else "Got it, I'll remember that.", "success")

    def recall(self, key: str = "") -> Result:
        from rapidfuzz import fuzz
        mem = store.recall_all()
        if not mem:
            return Result("I haven't been asked to remember anything yet.", "error", "error")
        k = re.sub(r"^(?:my|the)\s+", "", key.strip().lower())
        best = max(mem, key=lambda m: fuzz.token_set_ratio(k, m))
        if fuzz.token_set_ratio(k, best) < 70:
            return Result(f"I don't know your {k} yet. Say: remember my {k} is ...", "error", "error")
        return Result(f"Your {best} is {mem[best]}." if mem[best] != best else f"You told me: {best}.", "success")

    def forget(self, key: str = "") -> Result:
        k = re.sub(r"^(?:that |my |the )+", "", key.strip().lower())
        return Result(f"Forgot {k}." if store.forget(k) else f"I didn't have anything saved for {k}.", "dismiss")

    # ------------------------------------------------------------------ hub
    def open_hub(self, page: str = "") -> Result:
        if self.open_hub_cb:
            self.open_hub_cb(page)
        else:
            subprocess.Popen([sys.executable, str(config.BASE / "hub.py")] + ([f"--page={page}"] if page else []),
                             start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return Result("Opening Delilah Hub.", "success")

    # ------------------------------------------------------------------ to-do list
    def add_todo(self, title: str = "", due: str = "", priority: str = "normal") -> Result:
        t = title.strip()
        if not t:
            raise NeedInfo("What task should I add to your to-do list?", "title")
        t, guessed = _task_priority(t)
        if (priority or "normal") == "normal":
            priority = guessed
        due_ts = 0.0
        due_spoken = ""
        if due and due.strip():
            w, _ = extract_when(due)
            if w:
                due_ts = w.dt.timestamp()
                due_spoken = f" for {w.spoken()}"
        import google_sync
        remote_id = google_sync.push_google_task(t, due_ts) if google_sync.is_connected() else ""
        store.add_todo(t, due_ts, priority or "normal",
                       source="Google Tasks" if remote_id else "local", remote_id=remote_id)
        store.log_event("todo_added", t)
        extra = " and synced to Google Tasks" if remote_id else ""
        nudge = ""
        if priority == "urgent" and due_ts:
            nudge = " It's urgent, so I'll remind you an hour before, 15 minutes before and when it's due."
        elif priority == "urgent":
            nudge = " It's marked urgent. Give it a time and I'll keep reminding you."
        elif priority == "high" and due_ts:
            nudge = " I'll remind you half an hour before."
        elif due_ts and dt.datetime.fromtimestamp(due_ts).strftime("%H:%M") != "00:00":
            nudge = " I'll remind you when it's due."
        return Result(f"Added {t} to your to-do list{due_spoken}{extra}.{nudge}", "success")

    def move_todo(self, what: str = "", when_text: str = "") -> Result:
        """'Move the invoice task to tomorrow 3pm': change a task's due time (restarts its reminders)."""
        from rapidfuzz import fuzz
        rows = store.list_todos(include_done=False)
        q = re.sub(r"\b(?:the|my|task|to-?do)\b", " ", what.lower()).strip()
        best = max(rows, key=lambda r: fuzz.partial_ratio(q, r["title"].lower()), default=None) if q else None
        if not best or fuzz.partial_ratio(q, best["title"].lower()) < 70:
            return Result(f"I couldn't find a task like {what}.", "error", "error")
        w, _ = extract_when(when_text)
        if not w:
            raise NeedInfo(f"When should “{best['title']}” be done?", "when_text")
        store.update_todo(best["id"], due=w.dt.timestamp(), auto_due=0,
                          reason="you moved it")
        return Result(f"Moved {best['title']} to {w.spoken()}.", "success")

    def list_todos(self, when: str = "today") -> Result:
        import google_sync
        local = store.list_todos(include_done=False)
        eds = []
        try:
            eds = gcal.list_eds_tasks()
        except Exception:
            pass
        gtasks = google_sync.fetch_google_tasks() if google_sync.is_connected() else []

        seen = set()
        todo_items = []
        for r in local + eds + gtasks:
            key = r["title"].strip().lower()
            if key in seen:
                continue
            seen.add(key)
            due = r.get("due") or 0.0
            if due and due > 0:
                due_txt = dt.datetime.fromtimestamp(due).strftime("%a ") + clock(dt.datetime.fromtimestamp(due), short=True)
                todo_items.append(f"{r['title']} ({due_txt})")
            else:
                todo_items.append(r["title"])

        # Also pull today's calendar events + reminders
        now = dt.datetime.now()
        day_start = max(now - dt.timedelta(minutes=30), dt.datetime.combine(dt.date.today(), dt.time()))
        day_end = dt.datetime.combine(dt.date.today() + dt.timedelta(days=1), dt.time())
        cal_items = []
        try:
            for e in gcal.list_events(day_start.timestamp(), day_end.timestamp()):
                t = clock(dt.datetime.fromtimestamp(e["start"]), short=True)
                cal_items.append(f"{e['title']}" if e.get("all_day") else f"{e['title']} at {t}")
        except Exception:
            pass
        for r in self.timers.upcoming(("reminder", "alarm")):
            if day_start.timestamp() <= r["fire_at"] < day_end.timestamp():
                t = clock(dt.datetime.fromtimestamp(r["fire_at"]), short=True)
                cal_items.append(f"{r['label']} at {t}")

        if not todo_items and not cal_items:
            return Result("Your to-do list and today's calendar are clear.", "success")

        parts = []
        if todo_items:
            shown = todo_items[:5]
            more = f", and {len(todo_items) - 5} more" if len(todo_items) > 5 else ""
            parts.append(f"On your to-do list, you have {len(todo_items)} task{'s' if len(todo_items) != 1 else ''}: " +
                         "; ".join(shown) + more + ".")
        else:
            parts.append("Your to-do list is empty.")
        if cal_items:
            shown_c = cal_items[:4]
            parts.append("On your calendar today: " + "; ".join(shown_c) + ".")
        return Result(" ".join(parts), "success")

    def complete_todo(self, what: str = "") -> Result:
        if not what.strip():
            raise NeedInfo("Which task did you finish?", "what")
        done = store.complete_todo(query=what.strip())
        if not done:
            return Result(f"I couldn't find an open task matching {what}.", "error", "error")
        if done.get("remote_id"):
            import google_sync
            google_sync.complete_google_task(done["remote_id"])
        return Result(f"Marked {done['title']} as done.", "success")

    # ------------------------------------------------------------------ in-app browser
    def _summarize_text(self, title: str, text: str) -> tuple[str, bool]:
        clean = re.sub(r"\s+", " ", text or "").strip()
        if not clean:
            return f"Opened {title}, but the page looks empty.", False
        prompt = f"Title: {title}\n\n{clean[:1400]}"
        if self.stream_speak_cb:
            try:
                ans = (self.stream_speak_cb(prompt, "summarize") or "").strip()
                if ans:
                    return ans, True
            except Exception:
                pass
        if self.summarize_cb:
            try:
                ans = (self.summarize_cb(prompt, "summarize") or "").strip()
                if ans:
                    return ans, False
            except Exception:
                pass
        sents = re.split(r"(?<=[.!?])\s+", clean)
        out = " ".join(sents[:2]).strip()
        return (out[:280] if len(out) > 280 else out), False

    def summarize_clipboard(self, mode: str = "summarize") -> Result:
        from clipboard import read_clipboard
        clip = (read_clipboard(3500) or (self.clipboard_fallback_cb() if self.clipboard_fallback_cb else "") or "").strip()
        if not clip:
            return Result("Your clipboard is empty.", "dismiss", "done")
        return self.summarize_inline(clip, mode=mode)

    def summarize_inline(self, text: str, mode: str = "summarize") -> Result:
        clean = (text or "").strip()
        if not clean:
            return Result("There is nothing to summarize.", "dismiss", "done")
        prompt = clean[:3500]
        if (
            mode == "explain"
            and len(clean) <= 140
            and "\n" not in clean
            and len(clean.split()) <= 16
            and not re.search(r"https?://|[{}();=]|password|secret|token|api[_-]?key", clean, re.I)
        ):
            try:
                import cloud_llm
                import web_summary
                if not cloud_llm._blocked_for_privacy(clean):
                    ref = (web_summary.fetch_summary(clean.strip(" \"'“”.,;:!?")) or "").strip()
                    if ref:
                        prompt = f"Topic: {clean}\nReference context: {ref}"
            except Exception:
                pass
        if self.stream_speak_cb:
            try:
                ans = (self.stream_speak_cb(prompt, mode) or "").strip()
                if ans:
                    return Result(ans, "success", "done", spoken=True)
            except Exception:
                pass
        if self.summarize_cb:
            try:
                ans = (self.summarize_cb(prompt, mode) or "").strip()
                if ans:
                    return Result(ans, "success", "done", spoken=False)
            except Exception:
                pass
        if mode == "explain" and prompt.startswith("Topic:") and "Reference context:" in prompt:
            return Result(prompt.split("Reference context:", 1)[1].strip(), "success", "done", spoken=False)
        return Result(
            "I couldn't generate an explanation right now." if mode == "explain" else clean[:280],
            "success",
            "done",
            spoken=False,
        )

    def browse_web(self, query_or_url: str = "") -> Result:
        import browser_client
        import web_router
        q = query_or_url.strip()
        if not q:
            browser_client.ensure_hub_browser()
            return Result("Opened Delilah's browser.", "success")
        res = web_router.smart_browse(q)
        if not res.get("ok"):
            return Result(f"Couldn't load that page: {res.get('error', 'unknown error')}", "error", "error")
        msg, spoken = self._summarize_text(res.get("title", q), res.get("text", ""))
        return Result(msg, "success", "done", spoken=spoken)

    def read_browser_page(self) -> Result:
        import browser_client
        res = browser_client.read_current_page()
        if not res.get("ok"):
            return Result(res.get("error", "No page is open in Delilah's browser."), "error", "error")
        msg, spoken = self._summarize_text(res.get("title", "this page"), res.get("text", ""))
        return Result(msg, "success", "done", spoken=spoken)

    # ------------------------------------------------------------------ screen & mouse control
    def screen_click(self, target: str = "", button: str = "left", double: bool = False) -> Result:
        import screen_control
        if not target.strip():
            raise NeedInfo("What should I click on?", "target")
        ok, msg = screen_control.click_target(target.strip(), button=button, double=double)
        return Result(msg, "success" if ok else "error", "done" if ok else "error")

    def screen_scroll(self, direction: str = "down") -> Result:
        import screen_control
        return Result(screen_control.scroll(direction), "success")

    def screen_drag(self, start_target: str = "", end_target: str = "") -> Result:
        import screen_control
        ok, msg = screen_control.drag_between(start_target, end_target)
        return Result(msg, "success" if ok else "error", "done" if ok else "error")

    def read_screen(self) -> Result:
        import screen_control
        vlm = screen_control.describe_screen_vlm()
        if vlm:
            return Result(vlm, "success")
        txt = screen_control.read_screen_text()
        if not txt.strip():
            return Result("I couldn't read any text on the screen.", "error", "error")
        if self.stream_speak_cb:
            try:
                ans = (self.stream_speak_cb(txt, "summarize") or "").strip()
                if ans:
                    return Result(ans, "success", "done", spoken=True)
            except Exception:
                pass
        if self.summarize_cb:
            try:
                return Result(self.summarize_cb(txt, "summarize"), "success")
            except Exception:
                pass
        return Result(txt[:280], "success")

    # ------------------------------------------------------------------ knowledge base & hub UI control
    def search_kb(self, query: str = "") -> Result:
        import kb
        if not query.strip():
            raise NeedInfo("What should I look up in your knowledge base?", "query")
        q = query.strip()
        try:
            import browser_client
            browser_client.hub_command({"cmd": "ui_kb_search", "query": q, "raise": False}, ensure_open=False, timeout_ms=400)
        except Exception:
            pass
        sum_fn = self.stream_speak_cb or self.summarize_cb
        ok, ans, _ = kb.answer(q, summarize_fn=sum_fn)
        return Result(ans, "success" if ok else "error", "done" if ok else "error",
                      spoken=bool(ok and self.stream_speak_cb and (ans or "").strip()))

    def add_kb_note(self, text: str = "", title: str = "") -> Result:
        import kb
        if not text.strip():
            raise NeedInfo("What should I save to your knowledge base?", "text")
        clean_title = (title.strip() or text.strip()[:48]).rstrip(".,?!")
        kb.add_note(clean_title, text.strip())
        store.log_event("kb_note_added", clean_title)
        try:
            import browser_client
            browser_client.ui_toast(f"Saved note to Knowledge Base: {clean_title}")
        except Exception:
            pass
        return Result(f"Saved to your knowledge base: {clean_title}.", "success")

    def control_hub(self, page: str = "", query: str = "", tab: str = "") -> Result:
        import browser_client
        p = (page or "overview").strip().lower()
        p = {"knowledge": "kb", "knowledge base": "kb", "tasks": "todo", "to-do": "todo",
             "to do": "todo", "timers": "alarms", "reminders": "alarms"}.get(p, p)
        if p == "kb" and query.strip():
            browser_client.ui_kb_search(query.strip(), raise_window=True)
            return Result(f"Showing Knowledge Base results for {query.strip()}.", "success")
        if query.strip() or tab.strip():
            browser_client.ui_filter(p, query=query.strip(), tab=tab.strip(), raise_window=True)
            desc = f" ({tab})" if tab.strip() else ""
            if query.strip():
                desc += f" filtered for {query.strip()}"
            return Result(f"Updated {p}{desc} in Delilah Hub.", "success")
        browser_client.ui_navigate(p, raise_window=True)
        return Result(f"Switched Delilah Hub to {p}.", "success")

    def set_theme(self, theme: str = "") -> Result:
        import json as _json
        import os as _os
        import browser_client
        t = (theme or "").strip().lower()
        t = {"light": "white", "daylight": "white", "dark": "black", "oled": "black",
             "emerald": "green", "purple": "violet", "indigo": "violet",
             "teal": "cyan", "gold": "amber", "orange": "amber", "yellow": "amber"}.get(t, t)
        if t not in ("blue", "green", "black", "white", "cyan", "violet", "amber"):
            raise NeedInfo("Which theme would you like: blue, green, black, white, cyan, violet, or amber?", "theme")
        p = config.USER_CONFIG
        p.parent.mkdir(parents=True, exist_ok=True)
        lines = p.read_text().splitlines() if p.exists() else []
        out, seen, in_table = [], False, False
        for ln in lines:
            st = ln.strip()
            if st.startswith("["):
                if not in_table and not seen:
                    out.append(f"theme = {_json.dumps(t)}")
                    seen = True
                in_table = True
            if not in_table and re.match(r"^#?\s*theme\s*=", st, re.I):
                if not seen:
                    out.append(f"theme = {_json.dumps(t)}")
                    seen = True
                continue
            out.append(ln)
        if not seen:
            out.append(f"theme = {_json.dumps(t)}")
        p.write_text("\n".join(out).rstrip() + "\n")
        _os.chmod(p, 0o600)
        config.THEME = t
        browser_client.ui_set_theme(t)
        store.log_event("theme_changed", t)
        return Result(f"Switched Delilah's theme to {t}.", "success")

    # ------------------------------------------------------------------ WhatsApp Web messaging
    def send_whatsapp(self, contact: str = "", message: str = "") -> Result:
        import browser_client
        if not contact.strip():
            raise NeedInfo("Who do you want to message on WhatsApp?", "contact")
        if not message.strip():
            raise NeedInfo(f"What should I say to {contact.strip()}?", "message")
        res = browser_client.wa_draft(contact.strip(), message.strip())
        if not res.get("ok"):
            if res.get("needs_login"):
                return Result("I opened WhatsApp Web in Delilah Hub. Scan the QR code to link it, then ask me again.", "question", "done")
            return Result(res.get("error", "Couldn't open that WhatsApp chat."), "error", "error")
        matched = res.get("contact") or contact.strip()
        if not self.ask:
            return Result(f"Drafted “{message.strip()}” to {matched} in WhatsApp Web. Click Send when ready.", "success")
        ans = (self.ask(f"I drafted “{message.strip()}” to {matched} on WhatsApp. Should I send it?") or "").strip().lower()
        if re.match(r"^(?:yes|yeah|yep|yup|sure|send(?: it)?|go ahead|do it|ok|okay|please)\b", ans):
            sres = browser_client.wa_send()
            if sres.get("ok"):
                store.log_event("whatsapp_sent", f"{matched}: {message.strip()[:80]}")
                return Result(f"Message sent to {matched}.", "success")
            return Result(sres.get("error", "Couldn't click Send."), "error", "error")
        return Result(f"Okay, I left the draft for {matched} open without sending.", "dismiss")

    # ------------------------------------------------------------------ window, form-fill, browser chain, briefing
    def manage_window(self, action: str = "") -> Result:
        import clipboard
        if not action.strip():
            raise NeedInfo("What should I do with the window?", "action")
        ok, msg = clipboard.window_action(action)
        return Result(msg, "success" if ok else "error", "done" if ok else "error")

    def _lookup_memory(self, field: str) -> tuple[str, str] | None:
        from rapidfuzz import fuzz
        q = re.sub(r"^(?:my|the)\s+", "", (field or "").strip().lower()).strip()
        if not q:
            return None
        mem = store.recall_all()
        if not mem:
            return None
        if q in mem:
            return q, mem[q]
        q_words = {w for w in re.findall(r"[a-z0-9]+", q) if len(w) >= 3 and w not in ("number", "address")}
        best_k, best_s = None, 0.0
        for k in mem:
            kl = re.sub(r"[_\-]+", " ", k.lower()).strip()
            k_words = set(re.findall(r"[a-z0-9]+", kl))
            s = max(fuzz.ratio(q, kl), fuzz.token_set_ratio(q, kl))
            if q in kl or kl in q or (q_words and (q_words & k_words)):
                s = max(s, 85.0)
            if s > best_s:
                best_k, best_s = k, s
        if best_k and best_s >= 72.0:
            return best_k, mem[best_k]
        return None

    def fill_from_memory(self, field: str = "") -> Result:
        import clipboard
        if not field.strip():
            raise NeedInfo("Which saved fact should I type?", "field")
        hit = self._lookup_memory(field)
        if not hit:
            return Result(
                f"I don't have your {field.strip()} saved in memory yet. Say 'remember my {field.strip()} is ...' first.",
                "error", "error",
            )
        best_key, val = hit
        if clipboard.type_text(val):
            return Result(f"Typed your {best_key}.", "success")
        return Result(f"Couldn't type your {best_key} into the window.", "error", "error")

    def browser_click_el(self, target: str = "") -> Result:
        import browser_client
        import chrome_cdp
        if not target.strip():
            raise NeedInfo("What should I click in the browser?", "target")
        t = target.strip()
        if chrome_cdp.is_cdp_available():
            res = chrome_cdp.cdp_click(t)
            if res.get("ok"):
                return Result(f"Clicked {res.get('clicked') or t} in Chrome.", "success")
        res = browser_client.click_in_browser(t)
        if res.get("ok"):
            return Result(f"Clicked {res.get('clicked') or t} in browser.", "success")
        return Result(res.get("error", f"Couldn't find {t} in the browser."), "error", "error")

    def browser_type_el(self, target: str = "", text: str = "", submit: bool = False) -> Result:
        import chrome_cdp
        if not text:
            raise NeedInfo("What should I type?", "text")
        if chrome_cdp.is_cdp_available():
            res = chrome_cdp.cdp_type(target.strip(), text, submit=bool(submit))
            if res.get("ok"):
                return Result(f"Typed into {res.get('target') or 'page'} in Chrome.", "success")
            return Result(res.get("error", "Couldn't type into Chrome."), "error", "error")
        return Result("Chrome CDP is not running (launch Chrome with --remote-debugging-port=9222).", "error", "error")

    def browser_scroll_page(self, direction: str = "down") -> Result:
        import browser_client
        import chrome_cdp
        d = "up" if "up" in (direction or "").lower() else "down"
        if chrome_cdp.is_cdp_available():
            res = chrome_cdp.cdp_scroll(d)
            if res.get("ok"):
                return Result(f"Scrolled {d} in Chrome.", "success")
        res = browser_client.scroll_browser(d)
        if res.get("ok"):
            return Result(f"Scrolled {d} in browser.", "success")
        return Result(res.get("error", "Delilah Browser is not open."), "error", "error")

    def save_clipboard_to_kb(self, title: str = "") -> Result:
        import clipboard
        import kb
        clip = clipboard.read_clipboard(max_chars=6000)
        if not clip:
            return Result("Your clipboard is empty.", "error", "error")
        first = next((ln.strip() for ln in clip.splitlines() if ln.strip()), "")
        clean_title = (title.strip() or first[:48] or "Clipboard Note").rstrip(".,?!")
        kb.add_note(clean_title, clip)
        store.log_event("kb_note_added", f"clipboard: {clean_title}")
        try:
            import browser_client
            browser_client.ui_toast(f"Saved clipboard note to Knowledge Base: {clean_title}")
        except Exception:
            pass
        return Result(f"Saved clipboard note to your knowledge base: {clean_title}.", "success")

    def clipboard_to_todo(self) -> Result:
        import clipboard
        clip = clipboard.read_clipboard(max_chars=300)
        if not clip:
            return Result("Your clipboard is empty.", "error", "error")
        line = next((ln.strip() for ln in clip.splitlines() if ln.strip()), "")[:140]
        if not line:
            return Result("Your clipboard is empty.", "error", "error")
        store.add_todo(line)
        store.log_event("todo_added", f"clipboard: {line}")
        try:
            import browser_client
            browser_client.ui_toast(f"Added clipboard task: {line}")
        except Exception:
            pass
        return Result(f"Added to your to-do list: {line}.", "success")

    def daily_briefing(self) -> Result:
        now = dt.datetime.now()
        part = "morning" if now.hour < 12 else "afternoon" if now.hour < 17 else "evening"
        from when import clock
        parts = [f"Good {part}! It's {clock(now)}."]
        try:
            w_txt = context.weather_sentence(0)
            if w_txt:
                parts.append(w_txt)
        except Exception:
            pass
        todos = store.list_todos(include_done=False)
        if todos:
            high = [td for td in todos if td.get("priority") == "high"]
            lead = high[0]["title"] if high else todos[0]["title"]
            tag = " including high priority " if high else " starting with "
            parts.append(f"You have {len(todos)} open task{'s' if len(todos) != 1 else ''},{tag}{lead}.")
        else:
            parts.append("Your to-do list is clear.")
        try:
            sched = self.get_schedule("today")
            if sched.data.get("items"):
                parts.append(sched.text)
            else:
                parts.append("Nothing else scheduled on your calendar today.")
        except Exception:
            pass
        try:
            import self_review
            tip = self_review.daily_suggestion_text(summarize_fn=self.stream_speak_cb)
            if tip:
                parts.append(tip)
        except Exception:
            pass
        return Result(" ".join(parts), "success", data={"briefing": True})

    def _schedule_briefing(self, when: str = "") -> Result:
        w = _when_or_ask(when, "What time should I give you your daily briefing?", "when")
        rep = w.repeat or "daily"
        self.timers.add("reminder", w.dt, "Daily briefing", rep)
        store.log_event("briefing_scheduled", f"{w.spoken()} ({rep})")
        return Result(f"Scheduled your daily briefing for {w.spoken()}, repeating {rep}.", "success")

    # ------------------------------------------------------------------ alarm control
    def stop_alarm(self) -> Result:
        return Result("Alarm off." if self.timers.dismiss() else "No alarm is ringing.", "dismiss")

    def snooze_alarm(self, minutes: str = "") -> Result:
        m = parse_duration(minutes or "")
        got = self.timers.snooze((m / 60) if m else None)
        return Result(f"Snoozed for {int(got)} minutes." if got else "No alarm is ringing.", "dismiss")

    # ------------------------------------------------------------------ system monitor & notifications
    def check_system(self, focus: str = "all") -> Result:
        import sysmon
        return Result(sysmon.format_summary(focus), "success", "done")

    # ------------------------------------------------------------------ power & battery
    def battery_status(self, about: str = "status") -> Result:
        """about: status (level + time left) | health | drain (what is using it) | mode."""
        import power
        about = (about or "status").lower()
        if about.startswith("drain") or about in ("usage", "using"):
            return Result(power.drainers(), "success", "done")
        return Result(power.describe(about if about in ("health", "mode") else "status"), "success", "done")

    def power_mode(self, mode: str = "") -> Result:
        """mode: saver | balanced | performance."""
        import power
        m = (mode or "").lower()
        name = ("power-saver" if re.search(r"sav|low|eco", m) else "performance" if re.search(r"perform|fast|high|max", m)
                else "balanced" if re.search(r"balanc|normal|default", m) else "")
        if not name:
            raise NeedInfo("Which power mode: power saver, balanced or performance?", "mode")
        err = power.set_profile(name)
        if err:
            return Result(err, "error", "error")
        s = power.status()
        left = (f" About {power.span(s['minutes'])} of battery left."
                if s.get("state") == "discharging" and s.get("minutes") is not None else "")
        return Result(f"{power.PROFILE_NAMES[name]} mode is on.{left}", "success", "done")

    def read_notifications(self, show_all: bool = False) -> Result:
        import notifications
        limit = 30 if show_all else 5
        rows = store.list_notifications_index(limit=limit)
        if rows:
            # store.list_notifications_index is newest-first; format_recent_list prints reversed (newest first)
            items = list(reversed(rows))
        else:
            items = list(self.notif_watcher.recent) if self.notif_watcher else []
        if not items:
            return Result("No new notifications since I started.", "success", "done")
        return Result(notifications.format_recent_list(items, limit=limit), "success", "done")

    def set_notification_mode_cmd(self, mode: str) -> Result:
        import notifications
        m = notifications.set_notification_mode(mode)
        titles = {k: title for k, title, _ in notifications.NOTIFICATION_MODES}
        label = titles.get(m, m.replace("_", " ").title())
        try:
            import browser_client
            browser_client.ui_toast(f"Notification mode: {label}")
        except Exception:
            pass
        return Result(f"Notification mode set to {label}.", "success", "done")

    def clear_notifications(self) -> Result:
        import notifications
        n = self.notif_watcher.clear() if self.notif_watcher else 0
        gnome_n = notifications.clear_gnome_notifications()
        total = max(n, gnome_n or 0)
        if total == 0:
            return Result("No notifications to clear.", "success", "done")
        return Result(f"Cleared {total} notification{'s' if total != 1 else ''}.", "dismiss", "done")

    def work_summary(self) -> Result:
        return self.activity_summary()

    def yesterday_summary(self) -> Result:
        """Deliver yesterday's app usage, productivity comparisons, improvements, and ask for today's tasks."""
        import self_review
        txt = self_review.yesterday_productivity_summary(summarize_fn=self.stream_speak_cb, force=True)
        return Result(txt, "success", "done", spoken=bool(self.stream_speak_cb))

    def activity_summary(self) -> Result:
        """Summarize today's screen time, apps, tasks, and interactions."""
        if self.work_tracker:
            raw = self.work_tracker.format_activity_summary()
        else:
            from work_tracker import WorkTracker
            raw = WorkTracker().format_activity_summary()
        if self.stream_speak_cb:
            prompt = (
                f"Give {_who()} a warm, crisp spoken recap of their activity today in 2 to 4 short sentences "
                "using ONLY the tracked numbers below (no made-up details, plain spoken English):\n\n"
                f"{raw}"
            )
            spoken = (self.stream_speak_cb(prompt, "summarize") or "").strip()
            if spoken:
                try:
                    import self_review
                    tip = self_review.daily_suggestion_text(summarize_fn=self.stream_speak_cb)
                    if tip:
                        spoken = f"{spoken} {tip}"
                except Exception:
                    pass
                return Result(spoken, "success", "done", spoken=True)
        try:
            import self_review
            tip = self_review.daily_suggestion_text()
            if tip:
                raw = f"{raw}\n\n{tip}"
        except Exception:
            pass
        return Result(raw, "success", "done")

    def about_self(self) -> Result:
        """Introduce Delilah using her editable personality profile."""
        import persona
        ptxt = persona.read_personality_text(1400)
        try:
            import avatar
            avatar.get_engine().trigger_emote("smile", 5.0)
        except Exception:
            pass
        if self.stream_speak_cb:
            prompt = (
                f"{_who().capitalize() if _who() == 'the user' else _who()} just asked you to tell them about yourself. Speak warmly in first person (I/me) "
                "in 2 to 4 natural, charming spoken sentences reflecting your personality below "
                "(plain English, no bullet points or markdown):\n\n"
                f"{ptxt}"
            )
            spoken = (self.stream_speak_cb(prompt, "chat") or "").strip()
            if spoken:
                return Result(spoken, "success", "done", spoken=True)
        elif self.draft_cb:
            spoken = (self.draft_cb(
                "Introduce yourself warmly in 2-3 short spoken sentences based on:\n" + ptxt
            ) or "").strip()
            if spoken:
                return Result(spoken, "success", "done")
        # Fallback if no LLM is loaded
        return Result(
            "I'm Delilah, your local voice assistant living right on your machine — here to keep your flow sharp, manage your day, and always watch your back.",
            "success", "done",
        )

    def do_emote(self, kind: str = "smile") -> Result:
        """Trigger a visible facial expression ('smile', 'chuckle', 'laugh') on the 2.5D avatar."""
        import random
        k = (kind or "smile").strip().lower()
        if k not in ("smile", "chuckle", "laugh"):
            k = "smile"
        try:
            import avatar
            avatar.get_engine().trigger_emote(k)
        except Exception:
            pass
        lines = {
            "smile": ["Smiling right at you.", "Here's a smile for you!", "Always happy to see you" + (f", {_name()}." if _name() else ".")],
            "chuckle": ["Heh, alright, alright.", "Hehe, you got me there.", "Heh — just a little chuckle for you."],
            "laugh": ["Haha! Okay, okay, that got me!", "Hahaha, alright, you win!", "Haha, love the energy!"],
        }
        return Result(random.choice(lines[k]), "success", "done")

    def set_avatar_visibility(self, visible: str = "show") -> Result:
        """Show or hide Delilah's floating 2.5D avatar head ('show' or 'hide')."""
        import random
        v = str(visible or "show").strip().lower()
        show = v not in ("hide", "false", "0", "off", "close")
        cb = getattr(self, "avatar_vis_cb", None)
        if cb:
            cb(show)
        if show:
            try:
                import avatar
                avatar.get_engine().trigger_emote("smile", 3.5)
            except Exception:
                pass
            lines = [
                "Right here" + (f", {_name()}!" if _name() else "!"),
                "Here I am!",
                "Showing myself — good to see you!",
            ]
            return Result(random.choice(lines), "success", "done")
        return Result("Okay, tucking my floating avatar away.", "dismiss", "done")

    def take_break(self) -> Result:
        if not self.work_tracker:
            return Result("Enjoy your break!", "success", "done")
        return Result(self.work_tracker.mark_break(), "success", "done")

    # ------------------------------------------------------------------ drafting, contacts & profile
    def draft_writing(self, kind: str = "message", topic: str = "", recipient: str = "",
                      auto_copy: bool = True, speak: bool = True, previous_draft: str = "",
                      cancel_ev=None) -> Result:
        import contacts_kb, persona
        ctx = persona.build_draft_context(query=f"{recipient} {topic}".strip(), recipient=recipient)
        notif_ctx = ""
        if kind == "reply" and (not topic or topic.lower() in ("it", "that", "this", "the notification", "last notification", "the message")):
            items = list(self.notif_watcher.recent) if self.notif_watcher else []
            if items:
                last = items[-1]
                notif_ctx = (
                    f"\n[Incoming Notification to Reply To]\n"
                    f"App: {last.get('app', '')}\nFrom/Summary: {last.get('summary', '')}\n"
                    f"Message: {last.get('body', '')}\n"
                )
                if not recipient:
                    recipient = last.get("summary", "")
            elif not topic:
                return Result("What message or notification should I reply to?", "question", "done")

        if not self.draft_cb and not self.stream_speak_cb:
            return Result("My language model isn't loaded to draft text right now.", "error", "done")

        # Relationship / gender / age / emotional-intelligence tone guidance
        tone_rules = [
            "Sound genuinely human, warm, and grounded — never robotic, generic, or dismissive.",
            "If the message involves emotional pain (breakup, grief, stress, loneliness, financial trouble, illness), "
            "respond with real empathy, validate their feelings, avoid clichés like 'good luck finding someone else', "
            "and offer sincere support or a listening ear.",
        ]
        try:
            row = contacts_kb.resolve_contact(recipient) if recipient else None
            if row:
                prof = contacts_kb.load_profile(row)
                g = (prof.get("gender") or "").strip().lower()
                rel = (prof.get("relationship") or row.get("relationship") or "").strip().lower()
                closeness = (prof.get("closeness") or "").strip().lower()
                if g in ("female", "woman", "f", "girl"):
                    tone_rules.append(
                        "Recipient is female: write in a thoughtful, warm, and emotionally considerate way."
                    )
                elif g in ("male", "man", "m", "guy") and (
                    "inner circle" in closeness
                    or any(r in rel for r in ("close friend", "best friend", "friend", "brother", "bro", "cousin"))
                ):
                    tone_rules.append(
                        "Recipient is a close male friend/family: use natural playful banter for casual/light topics, "
                        "while staying genuinely supportive and real if they are going through something tough."
                    )
                if prof.get("age_group"):
                    tone_rules.append(f"Keep tone age-appropriate for someone aged {prof['age_group']}.")
                if prof.get("city"):
                    tone_rules.append(f"Recipient is in {prof['city']} (keep cultural/local context natural).")
        except Exception:
            pass

        regen_note = ""
        if previous_draft:
            regen_note = (
                f"\n[Previous Draft — User Wants a Better Alternative]\n"
                f"{previous_draft}\n"
                f"Write a different version: new wording, same length or shorter, never longer.\n"
            )

        incoming = ""
        if kind == "reply":
            incoming = (notif_ctx and (items[-1].get("body") or items[-1].get("summary") or "")) or topic
        if kind == "reply" and incoming.strip():
            return self._draft_reply(incoming.strip(), recipient, tone_rules[1:], previous_draft, auto_copy, speak, cancel_ev)

        prompt = (
            f"Draft a {kind} in the user's own natural voice and style.\n"
            f"{'Recipient: ' + recipient + chr(10) if recipient else ''}"
            f"{'Topic / Instructions: ' + topic + chr(10) if topic else ''}"
            f"{notif_ctx}\n{ctx}\n"
            f"[Tone & Empathy Guidelines]\n- " + "\n- ".join(tone_rules) + "\n"
            f"{regen_note}\n"
            f"Write ONLY the ready-to-send {kind} (no preamble, no quotes, no placeholders unless needed)."
        )
        already_spoken = False
        if speak and self.stream_speak_cb:
            draft = (self.stream_speak_cb(prompt, "draft") or "").strip()
            already_spoken = bool(draft)
        elif self.draft_cb:
            draft = (
                (self.draft_cb(prompt, cancel_ev=cancel_ev) if cancel_ev is not None else self.draft_cb(prompt)) or ""
            ).strip()
        elif self.stream_speak_cb:
            draft = (self.stream_speak_cb(prompt, "draft") or "").strip()
            already_spoken = bool(draft)
        else:
            draft = ""
        if not draft:
            return Result("I couldn't generate a draft right now.", "error", "done")
        copied = persona.copy_to_clipboard(draft) if auto_copy else False
        suffix = "\n\n(Copied to clipboard.)" if copied else ""
        return Result(f"{draft}{suffix}", "success", "done", spoken=already_spoken)

    _GREET = re.compile(r"^\W*(hi|hey|hello|hello+|hiya|yo|sup|howdy|good\s+(morning|afternoon|evening|day)|morning|evening|"
                        r"how\s+are\s+you|how\s+far|how\s+(is|are)\s+(it|things|you)|what'?s\s+up|wassup|whatsup|greetings|"
                        r"compliments|happy\s+\w+\s*(day|sunday|weekend|new\s+(week|month|year)))\b", re.I)
    _FILLER = re.compile(r"\s*(i\s+)?hope\s+(you'?re|you\s+are|this\s+(message\s+)?finds\s+you|all\s+is|your\s+day)[^.!?\n]*[.!?]?", re.I)
    _SIGNOFF = re.compile(r"\n+\s*(best|regards|best regards|kind regards|cheers|thanks|thank you|warm regards|take care|talk soon)"
                          r"[ ,!.]*(\n.*)?$|\n+\s*[-—–]\s*\w+\s*$", re.I | re.S)

    def _draft_reply(self, incoming: str, recipient: str, tone_rules: list[str], previous_draft: str,
                     auto_copy: bool, speak: bool, cancel_ev=None) -> Result:
        """A short reply to one received message: answers what it says, nothing else. The message goes in
        as quoted data (so the model can't mistake it for the user's own words), the context is only who the
        person is and how the user writes (no CV / project notes to drag in), and the result is tidied:
        greetings only when they greeted first, no sign-offs, no 'hope you're well', a few sentences at most."""
        import persona
        msg = incoming
        if ":" in msg[:80] and recipient and msg.lower().startswith(recipient.lower()[:6]):
            msg = msg.split(":", 1)[1].strip()          # "Name: text" from the notification summary
        greeted = bool(self._GREET.match(msg))
        me = ""
        try:
            me = persona.user_name() or ""
        except Exception:
            pass
        who_ctx = ""
        try:
            import contacts_kb
            who_ctx = (contacts_kb.format_contact_context(recipient) or "")[:500] if recipient else ""
        except Exception:
            pass
        style = ""
        try:
            m = re.search(r"^##\s*How I (?:Think, )?Speak[^\n]*\n(.*?)(?=^##\s|\Z)", persona.read_profile_text(20000), re.M | re.S)
            style = (m.group(1).strip() if m else "")[:500]
        except Exception:
            pass
        words = len(msg.split())
        limit = "one short sentence" if words <= 12 else "one or two short sentences" if words <= 60 else "at most three short sentences"
        rules = [
            f"You are writing as {me or 'the user'}, replying to {recipient or 'the sender'}. Never write as the sender, never introduce yourself.",
            "Reply ONLY to what the received message says or asks, and answer every question in it. Do not bring up anything else.",
            f"Keep it to {limit}. Shorter is better. Sound like a real person texting.",
            ("They greeted first, so a brief greeting back is fine (two or three words)." if greeted else
             "Do NOT open with a greeting, their name, or small talk. Start straight with the answer."),
            "No sign-off, no 'hope you're well', no restating their message, no promises of dates or money the user didn't give.",
            "Never invent facts about what the user did, has, or will do (sent, paid, free at a time). If the answer "
            "depends on that, keep it open: 'Let me check and get back to you', 'I'll confirm shortly'.",
        ] + tone_rules
        prompt = (
            f"[Message received from {recipient or 'someone'}]\n\"\"\"\n{msg[:1500]}\n\"\"\"\n\n"
            + (f"[About {recipient}]\n{who_ctx}\n\n" if who_ctx else "")
            + (f"[How the user writes]\n{style}\n\n" if style else "")
            + "[Rules]\n- " + "\n- ".join(rules) + "\n"
            + "\n[Examples]\n"
              "Received: Did you pay the electricity bill? -> Reply: Let me check and get back to you.\n"
              "Received: Good morning, how was your night? -> Reply: Morning! It was good, thanks. How was yours?\n"
              "Received: Can we push the call to 4pm? -> Reply: Let me check my schedule and confirm.\n"
              "Received: Thanks for the help yesterday -> Reply: Anytime!\n"
            + (f"\n[Previous draft, write a different one, no longer]\n{previous_draft}\n" if previous_draft else "")
            + "\nWrite ONLY the reply text."
        )
        already_spoken = False
        if speak and self.stream_speak_cb:
            draft = (self.stream_speak_cb(prompt, "draft") or "").strip()
            already_spoken = bool(draft)
        elif self.draft_cb:
            draft = ((self.draft_cb(prompt, cancel_ev=cancel_ev) if cancel_ev is not None else self.draft_cb(prompt)) or "").strip()
        else:
            draft = ""
        draft = self.tidy_reply(draft, greeted, words)
        import difflib
        def _echo(d: str) -> bool:                    # small models sometimes hand the message back
            a, b = re.sub(r"\W+", " ", d.lower()).strip(), re.sub(r"\W+", " ", msg.lower()).strip()
            return bool(a) and (a in b or difflib.SequenceMatcher(None, a, b).ratio() > 0.7)
        if draft and _echo(draft) and self.draft_cb and not already_spoken:
            again = prompt + "\n\nThat is THEIR message. Write YOUR answer to it, from the user."
            try:
                draft = self.tidy_reply((self.draft_cb(again, cancel_ev=cancel_ev) if cancel_ev is not None
                                         else self.draft_cb(again)) or "", greeted, words)
            except Exception:
                draft = ""
            if not draft or _echo(draft):
                draft = "Let me check and get back to you."
        if not draft:
            return Result("I couldn't generate a draft right now.", "error", "done")
        copied = persona.copy_to_clipboard(draft) if auto_copy else False
        return Result(f"{draft}{chr(10) * 2 + '(Copied to clipboard.)' if copied else ''}", "success", "done", spoken=already_spoken)

    @classmethod
    def tidy_reply(cls, draft: str, greeted: bool, their_words: int) -> str:
        d = (draft or "").strip()
        for _ in range(2):
            if len(d) > 1 and d[0] in "\"“'" and d[-1] in "\"”'":
                d = d[1:-1].strip()
            d = re.sub(r"^(draft(ed)?\s*(reply)?|reply|response|here'?s[^:\n]*)\s*:\s*", "", d, flags=re.I).strip()
        d = cls._SIGNOFF.sub("", d).strip()
        d = cls._FILLER.sub(" ", d).strip()
        if not greeted:                       # drop an opening "Hi David," / "Hey there!" / "Hello Ada."
            d2 = re.sub(r"^\W*(hi|hey|hello|hiya|good\s+(morning|afternoon|evening))\b[^,.!?\n]{0,30}[,.!?\n]+\s*", "", d, flags=re.I).strip()
            d = d2 or d
        d = re.sub(r"[ \t]+", " ", re.sub(r"\n{2,}", "\n", d)).strip()
        cap = 1 if their_words <= 12 else 2 if their_words <= 60 else 3
        parts = re.findall(r"[^.!?\n]+(?:[.!?]+|$)\s*", d)
        if greeted and parts and len(parts[0].split()) <= 4:
            cap += 1                          # "Hey!" doesn't use up the answer
        if len(parts) > cap + 1:              # one sentence of slack: the model's own judgement first
            d = "".join(parts[:cap + 1]).strip()
        return d[:1].upper() + d[1:] if d else d

    def add_contact_info(self, name: str, relationship: str = "", birthday: str = "", notes: str = "") -> Result:
        import contacts_kb
        clean_name = name.strip().title()
        if not clean_name:
            return Result("Who should I save?", "question", "done")
        saved = store.save_contact_profile(clean_name, {"full_name": clean_name}, relationship=relationship, birthday=birthday, notes=notes)
        contacts_kb.index_contact(saved)
        extra = ""
        if birthday:
            w, _ = extract_when(birthday)
            if w and w.ts:
                self.timers.add("reminder", f"{clean_name}'s birthday", w.ts)
                extra = f" and set a birthday reminder for {birthday}"
        rel_str = f" ({relationship})" if relationship else ""
        return Result(f"Saved and indexed {clean_name}{rel_str}{extra}.", "success", "done")

    def import_contacts_cmd(self) -> Result:
        import contacts_kb
        n, srcs = contacts_kb.import_system_contacts()
        if n == 0:
            return Result("No contacts found in your system addressbook. You can import a VCF or CSV file in the Hub's Contacts page.", "success", "done")
        return Result(f"Imported and indexed {n} contact{'s' if n != 1 else ''} from {', '.join(srcs)}.", "success", "done")

    def play_music(self, query: str = "", platform: str = "") -> Result:
        import planner, shutil
        q = (query or "").strip()
        if not q:
            return Result("What song or video should I play?", "question", "done")
        plat = (platform or "").strip().lower()
        if not plat:
            plat = "spotify" if shutil.which("spotify") else "youtube"
        cev = self.cancel_ev_cb() if self.cancel_ev_cb else None
        if "spotify" in plat:
            ok, msg = planner.run_spotify_plan(q, emit=self.emit_cb, cancel_ev=cev)
        elif "youtube music" in plat or "yt music" in plat:
            ok, msg = planner.run_youtube_plan(q, music_mode=True, emit=self.emit_cb, cancel_ev=cev)
        else:
            ok, msg = planner.run_youtube_plan(q, music_mode=False, emit=self.emit_cb, cancel_ev=cev)
        return Result(msg, "success" if ok else "error", "done" if ok else "error")

    def run_search_plan_cmd(self, query: str) -> Result:
        import planner
        cev = self.cancel_ev_cb() if self.cancel_ev_cb else None
        sum_fn = self.stream_speak_cb or self.summarize_cb
        ok, msg = planner.run_search_plan(query, summarize_fn=sum_fn, emit=self.emit_cb, cancel_ev=cev)
        return Result(msg, "success" if ok else "error", "done" if ok else "error",
                      spoken=bool(ok and self.stream_speak_cb))

    def list_contacts_info(self) -> Result:
        rows = store.list_contacts(12)
        if not rows:
            return Result("No people saved yet. Say 'save Sarah as my coworker' to add someone.", "success", "done")
        lines = ["People you talk to:"]
        for c in rows:
            bits = [c["name"]]
            if c.get("relationship"):
                bits.append(f"({c['relationship']})")
            if c.get("birthday"):
                bits.append(f"· bday {c['birthday']}")
            lines.append("• " + " ".join(bits))
        return Result("\n".join(lines), "success", "done")

    def open_profile(self) -> Result:
        import persona, subprocess
        p = persona.ensure_profile()
        try:
            import kb
            kb.add_source(str(p))
        except Exception:
            pass
        subprocess.Popen(["xdg-open", str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return Result("Opened your personal profile. Add your CV, projects, and preferences there.", "success", "done")

    def send_email_msg(self, recipient: str = "", subject: str = "", body: str = "") -> Result:
        import messenger, persona
        if not recipient:
            raise NeedInfo("Who should I email?", "recipient")
        if not body:
            raise NeedInfo(f"What should the email to {recipient} say?", "body")
        persona.copy_to_clipboard(body)
        if self.ask:
            ans = (self.ask(f"Ready to email {recipient}: {body[:120]}. Send it?") or "").strip().lower()
            if not re.search(r"\b(?:yes|yeah|yep|send|sure|go ahead|do it)\b", ans):
                return Result("Okay, not sent — kept on your clipboard.", "dismiss", "done")
        ok, msg = messenger.send_email(recipient, subject or (f"Message from {_name()}" if _name() else "A message for you"), body)
        return Result(msg, "success" if ok else "error", "done" if ok else "error")

    def send_telegram_msg(self, recipient: str = "", message: str = "") -> Result:
        import messenger, persona
        if not recipient:
            raise NeedInfo("Who should I message on Telegram?", "recipient")
        if not message:
            raise NeedInfo(f"What should I tell {recipient} on Telegram?", "message")
        persona.copy_to_clipboard(message)
        if self.ask:
            ans = (self.ask(f"Ready to send on Telegram to {recipient}: {message[:120]}. Send it?") or "").strip().lower()
            if not re.search(r"\b(?:yes|yeah|yep|send|sure|go ahead|do it)\b", ans):
                return Result("Okay, not sent — kept on your clipboard.", "dismiss", "done")
        ok, msg = messenger.send_telegram(recipient, message)
        return Result(msg, "success" if ok else "error", "done")

    def send_whatsapp_msg(self, recipient: str = "", topic: str = "") -> Result:
        """Draft a relationship-aware WhatsApp message using Contact KB and show Send/Copy pill."""
        import contacts_kb, persona
        if not recipient:
            raise NeedInfo("Who should I message on WhatsApp?", "recipient")
        if not topic:
            raise NeedInfo(f"What should I tell {recipient} on WhatsApp?", "topic")
        row = contacts_kb.resolve_contact(recipient)
        who = (row.get("name") if row else recipient).strip()
        res = self.draft_writing(
            kind="WhatsApp message",
            topic=topic,
            recipient=who,
            auto_copy=False,
            speak=False,
        )
        if res.sound == "error" or res.state == "error" or not res.text.strip():
            return res
        draft_body = res.text.replace("\n\n(Copied to clipboard.)", "").strip()
        offer_cb = getattr(self, "draft_offer_cb", None)
        if offer_cb:
            offer_cb({
                "recipient": who,
                "channel": "whatsapp",
                "subject": f"WhatsApp to {who}",
                "topic": topic,
                "kind": "WhatsApp message",
                "draft": draft_body,
            })
            return Result(
                f"I drafted a WhatsApp message for {who}. Select Send message or Copy Drafted Response.",
                "success", "done",
            )
        persona.copy_to_clipboard(draft_body)
        return Result(f"Drafted for {who} (copied to clipboard):\n{draft_body}", "success", "done")

    # ------------------------------------------------------------------ instant regex fast-path
    def try_handle(self, cmd: str) -> Result | None:
        t = cmd.strip()
        low = t.lower().strip(" ?.!")

        # automations: a phrase you set up ("good morning"), building one, running / listing them
        eng = getattr(self, "automation_engine", None)
        if eng is not None:
            hit = eng.match_voice(t)
            if hit:
                eng.run(hit, {"phrase": t, "text": t}, manual=True)
                return Result(f"Running {hit['name']}.", "", "done", spoken=True)
        if re.search(r"\b(?:create|make|build|set ?up|add|start|new)\b.{0,25}\b(?:automation|workflow)s?\b|"
                     r"\bi (?:want|would like|'d like) to automate\b|^automate\b", low):
            return self.create_automation(t)
        m = re.match(r"^(?:run|trigger|test|fire)(?: the| my)? (.+?) automation$|^(?:run|trigger|test) automation (.+)$", low)
        if m:
            return self.run_automation(m.group(1) or m.group(2))
        if re.search(r"\b(?:list|what are|which|show|tell me)\b.{0,20}\bautomations\b|^my automations$", low):
            return self.list_automations()
        m = re.match(r"^(?:(turn|switch) (on|off)|(enable|disable|pause|resume))(?: the| my)? (.+?) automation(?: (on|off))?$|"
                     r"^(?:turn|switch)(?: the| my)? (.+?) automation (on|off)$", low)
        if m:
            on = (m.group(2) or m.group(5) or m.group(7) or "") == "on" or m.group(3) in ("enable", "resume")
            return self.toggle_automation(m.group(4) or m.group(6), on)

        if self.timers.ringing():
            if re.search(r"\bsnooze\b|\bmore minutes\b|\blater\b", low):
                return self.snooze_alarm(low)
            if re.search(r"\b(stop|dismiss|turn (?:it )?off|i'?m up|awake|enough)\b", low):
                return self.stop_alarm()

        # floating avatar show / hide (before hub block so "show delilah's avatar" doesn't open hub)
        if re.search(
            r"\b(?:show|reveal) (?:your ?self|her ?self)\b"
            r"|^(?:please )?(?:do|so) (?:your ?self|her ?self)$"
            r"|\blet me see (?:you|your face)\b"
            r"|\bshow(?: me)? (?:your|delilah(?:'s)?) face\b"
            r"|\b(?:show|open|enable|turn on|bring up)(?: me)? (?:your |the |delilah(?:'s)? )?(?:floating )?avatar\b",
            low,
        ):
            return self.set_avatar_visibility("show")
        if re.search(
            r"\bhide (?:your ?self|her ?self|your face)\b"
            r"|\b(?:hide|close|disable|turn off) (?:your |the |delilah(?:'s)? )?(?:floating )?avatar\b",
            low,
        ):
            return self.set_avatar_visibility("hide")

        # notification modes & hub page
        if re.search(r"\b(?:open|show|launch)(?: me)?(?: the)? notification(?:s)?(?: settings?| page| hub)?\b", low):
            return self.open_hub("notifications")
        if re.search(r"\b(?:ignore|mute|silence)(?: all)? notifications?\b", low):
            return self.set_notification_mode_cmd("ignore_all")
        if re.search(r"\bonly read urgent(?: messages| notifications)?\b", low):
            return self.set_notification_mode_cmd("only_read_urgent")
        if re.search(r"\banswer very urgent(?: messages| notifications)?\b", low):
            return self.set_notification_mode_cmd("answer_very_urgent")
        if re.search(r"\banswer urgent(?: messages| notifications)?\b", low):
            return self.set_notification_mode_cmd("answer_urgent")
        if re.search(r"\b(?:read and respond|read and answer)(?: to)?(?: messages| notifications)?\b", low):
            return self.set_notification_mode_cmd("read_and_respond")
        if re.search(r"\banswer all(?: messages| notifications)?\b", low):
            return self.set_notification_mode_cmd("answer_all")
        if re.search(r"\b(?:set |switch )?notifications?(?: mode)?(?: to)? read only\b", low):
            return self.set_notification_mode_cmd("read_only")

        # hub / history
        if re.search(r"\b(?:open|show|launch)(?: me)?(?: my| the)? (?:delilah(?: hub)?|hub|dashboard|history|activity|logs?|to[- ]?do(?: list)?|knowledge(?: base)?|kb|contacts?|browser)\b", low):
            if re.search(r"\bin your browser\b", low):
                pass
            else:
                page = next((p for p in ("history", "logs", "alarms", "calendar", "memory", "contacts", "todo", "kb", "browser")
                             if p.rstrip("s") in low
                             or ("to do" in low and p == "todo")
                             or ("to-do" in low and p == "todo")
                             or ("knowledge" in low and p == "kb")), "")
                if page == "todo" and re.search(r"\b(?:what|read|check)\b", low):
                    pass
                else:
                    return self.open_hub(page)

        # WhatsApp Web messaging (draft + confirm before sending)
        m = re.match(r"^(?:open whatsapp and )?(?:send|write|text)(?: a)?(?: whatsapp)? message to (.+?) (?:saying|that|:)\s*(.+)$", low)
        if m:
            raw_msg = t[t.lower().find(m.group(2)):]
            return self.run(self.send_whatsapp, contact=m.group(1).strip(), message=raw_msg.strip())
        m = re.match(r"^(?:open whatsapp and )?(?:whatsapp|message|text) (.+?) on whatsapp(?: saying| that|:)?\s+(.+)$", low)
        if m:
            raw_msg = t[t.lower().find(m.group(2)):]
            return self.run(self.send_whatsapp, contact=m.group(1).strip(), message=raw_msg.strip())
        m = re.match(r"^(?:open whatsapp and )?(?:send(?: a)?(?: whatsapp)? message to|whatsapp|message|text) (.+?)(?: on whatsapp)?$", low)
        if m and ("whatsapp" in low):
            return self.run(self.send_whatsapp, contact=m.group(1).strip(), message="")

        # daily briefings (scheduled first, then on-demand)
        if re.search(r"\b(?:daily|morning) briefing\b", low) and re.search(r"\b(?:every|at|for|schedule|set|tomorrow)\b", low):
            w, _ = extract_when(t)
            return self.run(self._schedule_briefing, when=w.text if w else "")
        if re.search(r"\b(?:daily briefing|morning briefing|give me (?:my |a )?briefing|brief me|catch me up)\b", low):
            return self.daily_briefing()

        # power & battery
        if re.search(r"\b(?:what(?:'s| is)|who(?:'s| is)) (?:using|draining|eating|killing|drinking)(?: up)?(?: all)? (?:the |my )?(?:battery|power)\b|"
                     r"\bwhy is (?:the |my )?battery (?:draining|dying|going down|running out)\b", low):
            return self.battery_status("drain")
        if re.search(r"\bbattery (?:health|condition|wear|capacity)\b|\b(?:is|how(?:'s| is)) (?:the |my )?battery (?:ok(?:ay)?|healthy|bad|worn|dying)\b", low):
            return self.battery_status("health")
        m = re.search(r"\b(power sav(?:er|ing)|battery sav(?:er|ing)|low power|eco|performance|high performance|balanced|normal power)(?: mode)?\b", low)
        if m and re.search(r"\b(?:switch|turn|set|put|go|change|enable|use|activate|mode|save)\b", low) \
                and not re.search(r"\b(?:what|which|am i|are we)\b", low):
            return self.power_mode(m.group(1))
        if re.search(r"\bsave (?:some |the |my )?(?:battery|power)\b", low):
            return self.power_mode("saver")
        if re.search(r"\b(?:what|which) (?:power )?mode\b|\bpower mode\b", low):
            return self.battery_status("mode")
        if re.search(r"\bhow (?:long|much longer) (?:will|does|can|is|until|before) .{0,30}\b(?:battery|charge|laptop last|charged|run out)\b|"
                     r"\bhow much (?:battery|charge|power)\b|\b(?:battery|charge) (?:level|status|life|percent(?:age)?|left|remaining)\b|"
                     r"\bhow(?:'s| is) (?:the |my )?battery\b|\b(?:what(?:'s| is)|check) (?:the |my )?battery\b|\bam i (?:plugged in|charging)\b", low):
            return self.battery_status("status")

        # how the computer is doing, with what to do about it
        if re.search(r"\b(?:open|show)(?: me)?(?: the| my)? (?:system performance|storage|disk space|battery)(?: page)?\b", low):
            return self.open_hub("storage")
        # your iPhone (phone_link: it checks in over Wi-Fi with its battery and where you are)
        if re.search(r"\b(?:my |the )?(?:phone|iphone)(?:'s)? (?:battery|charge|charging)\b|"
                     r"\bhow(?:'s| is| much)(?: is)? (?:my |the )?(?:phone|iphone)(?: battery| charge| doing)?\b|"
                     r"\bis my (?:phone|iphone) (?:charging|charged|dying|low)\b", low):
            import phone_link
            return Result(phone_link.describe_state(), "success", "done")
        if re.search(r"\bcan (?:this|my|the) (?:system|computer|laptop|pc|machine) (?:handle|run|cope with) (?:you|delilah|kev|it)\b|"
                     r"\b(?:is|are) (?:this|my|the) (?:system|computer|laptop|pc|machine) (?:good|fast|strong|powerful) enough\b|"
                     r"\bwhat can (?:this|my|the) (?:system|computer|laptop|pc|machine) handle\b", low):
            import capability
            return Result(capability.summary(), "success", "done")
        if re.search(r"\b(?:system|computer|laptop|pc) (?:health|performance|check ?up)\b|"
                     r"\bhow(?:'s| is) (?:the |my )?(?:system|computer|laptop|pc)(?: doing| running| performing)?\b|"
                     r"\b(?:any|what|did anything|has anything) crash(?:es|ed)?\b|\bwhy (?:does|did|is) (?:the |my )?(?:system|computer|laptop|pc) (?:keep )?(?:crash|freez|lag|hang)", low):
            import sysperf
            return Result(sysperf.health_summary(), "success", "done")

        # read-only task manager / system activity & notifications
        if re.search(r"\b(?:task manager|unusual activity|system status|(?:check|what(?:'s| is)|how(?:'s| is)|show)(?: my| the)? (?:cpu|ram|memory)|(?:cpu|ram|memory)(?: and (?:cpu|ram|memory))? (?:usage|load|stats?|status)|what(?:'s| is) using (?:so much |the )?(?:cpu|ram|memory)|why is my (?:laptop|computer|pc) (?:slow|hot|loud))\b", low):
            has_cpu = "cpu" in low
            has_mem = ("ram" in low or "memory" in low)
            focus = "all" if (has_cpu and has_mem) else ("cpu" if has_cpu else ("mem" if has_mem else "all"))
            return self.check_system(focus)
        if re.search(r"\b(?:read(?: my)? clipboard(?: aloud)?|read(?: that| copied text) aloud|read aloud)\b", low):
            from clipboard import read_clipboard
            clip = read_clipboard(2500)
            if not clip:
                return Result("Your clipboard is empty.", "dismiss", "done")
            return Result(clip, "success", "done")
        # time: what you spent your computer time on
        _when = r"(today|yesterday|this week|last week|this month)"
        if re.search(r"\bwhat (?:did|have) i (?:spend|spent|been spending) (?:my |the )?(?:time|day|hours?) on\b|"
                     r"\bwhere (?:did|has) my (?:time|day) gone?\b|\bwhere did my time go\b|"
                     r"\bhow (?:did|have) i spen[dt] my (?:time|day)\b|\bwhat am i spending my time on\b", low):
            w = re.search(_when, low)
            return self.run(self.time_spent, when=w.group(1) if w else "today")
        mt = re.search(r"\bhow (?:much time|many hours|long) (?:did|have) i (?:spen[dt]|been|wasted?)\s+(?:on\s+|in\s+)?"
                       r"(.+?)(?:\s+" + _when + r")?\s*\??$", low)
        if mt and not re.search(r"\b(?:naira|money|dollars?|cash)\b", low):
            target = re.sub(r"^(?:on|in|at)\s+", "", mt.group(1)).strip()
            if re.fullmatch(r"(?:working|work|(?:the|my) (?:computer|laptop|pc)|computer|laptop|screen)?", target):
                target = ""
            return self.run(self.time_spent, when=mt.group(2) or "today", activity=target)
        # money: balances, spending, subscriptions (answered locally, never by a cloud model)
        if re.search(r"\b(?:open|show)\s+(?:me\s+)?(?:my\s+)?(?:money|finances?|spending|budget|transactions|saving\s+plans?|financial\s+goals?|savings?\s+goals?)(?:\s+page)?\b", low):
            return self.open_hub("money")
        mg_add = re.search(
            r"\b(?:add|create|set|start)\s+(?:a\s+|an\s+|my\s+)?(?:(weekly|monthly)\s+)?"
            r"(saving\s+plan|savings?\s+goal|financial\s+goal|income\s+goal|earning\s+goal)\b(.*)$",
            low,
        )
        if mg_add:
            cyc_w = mg_add.group(1) or ("weekly" if "every week" in mg_add.group(3) or "per week" in mg_add.group(3)
                                        else ("monthly" if "every month" in mg_add.group(3) or "per month" in mg_add.group(3) else "target"))
            kind_w = "income" if any(k in mg_add.group(2) for k in ("financial", "income", "earning")) else "saving"
            tail = mg_add.group(3)
            m_amt = re.search(r"((?:₦|\$|ngn\s*|usd\s*)?\d[\d,]*(?:\.\d+)?\s*(?:k|m|thousand|million|naira|dollars?)?)", tail)
            if m_amt:
                amt_s = m_amt.group(1)
                nm_m = re.search(r"\bfor\s+([a-z][a-z0-9 ]{1,28}?)(?:\s+(?:of|at|by|every|per)\b|[.!?]?$)", tail)
                g_name = nm_m.group(1).strip() if nm_m else ("Weekly goal" if cyc_w == "weekly" else ("Monthly goal" if cyc_w == "monthly" else "Saving plan"))
                return self.run(self.money_add_goal, name=g_name, amount=amt_s, kind=kind_w, cycle=cyc_w)
        if re.search(
            r"\b(?:have i|did i)\s+(?:met|meet|hit|reach|reached)\s+(?:my\s+)?(?:weekly\s+)?(?:financial|saving|savings|income|earning|money)\s+goals?\b|"
            r"\bhow much (?:money )?(?:do i need|should i) (?:to )?(?:make|earn|save)\b|"
            r"\b(?:my\s+)?(?:saving\s+plans?|savings?\s+goals?|financial\s+goals?|weekly\s+(?:financial\s+)?goal)\b",
            low,
        ):
            return self.run(self.money_goals_status)
        mb = re.search(r"\b(?:set|update|change)\s+(?:my\s+)?([a-z][a-z ]{1,20}?)\s+balance\s+(?:to|as)\s+(.+)$", low) \
            or re.search(r"\bmy\s+([a-z][a-z ]{1,20}?)\s+balance\s+is\s+(.+)$", low)
        if mb:
            return self.run(self.money_set_balance, account=mb.group(1).strip(), amount=mb.group(2))
        mh = re.search(r"^(?:i\s+(?:have|got|now have)|there(?:'s| is))\s+(.+?)\s+(?:in|on)\s+(?:my\s+)?([a-z][a-z ]{1,20}?)"
                       r"(?:\s+(?:account|wallet|bank))?[.!]?$", low)
        if mh and re.search(r"\d|thousand|million|\bk\b", mh.group(1)):
            return self.run(self.money_set_balance, account=mh.group(2).strip(), amount=mh.group(1))
        if re.search(r"\b(?:how much (?:money )?(?:do i have|have i got|is (?:left )?(?:in|on) my)|what'?s my (?:\w+ )?balance|"
                     r"my (?:account )?balances?|balance (?:on|in) (?:my )?\w+|check my balance)\b", low):
            ma = re.search(r"\b(?:in|on)\s+(?:my\s+)?([a-z]+(?: bank)?)\b(?!.*\b(?:in|on)\b)", low) \
                or re.search(r"what'?s my (\w+) balance", low)
            acct = ma.group(1) if ma and ma.group(1) not in ("total", "account", "accounts", "all", "bank") else ""
            return self.run(self.money_balance, account=acct)
        ms = re.search(r"\bhow much (?:money )?(?:did|have|do) i (spend|spent|send|sent|pay|paid|receive|received|get|got|"
                       r"earn|earned|make|made)\b(.*)$", low)
        if ms:
            rest = ms.group(2)
            direction = "in" if ms.group(1) in ("receive", "received", "get", "got", "earn", "earned", "make", "made") else "out"
            mt = re.search(r"\b(?:on|to|for|at|from)\s+(?!(?:this|last|the)\b)([a-z][a-z ]{1,30}?)(?=\s+(?:this|last|today|"
                           r"yesterday|in)\b|[?.!]?$)", rest)
            return self.run(self.money_spent, direction=direction, when=rest or "this month",
                            target=mt.group(1).strip() if mt else "")
        if re.search(r"\b(?:my\s+)?subscriptions?\b|\bwhat(?:'s| is) due\b|\bupcoming (?:bills|payments|renewals)\b|"
                     r"\bbills? due\b", low) and not re.search(r"\b(?:cancel|unsubscribe)\b", low):
            return self.run(self.money_subscriptions)
        if re.search(r"\b(?:can i afford|spending|spend(?:ing)? (?:habits?|pattern)|my finances|financial(?:ly)?|budget|"
                     r"where(?:'s| is| did) my money|money (?:summary|report|check)|how am i doing (?:with|on) money|"
                     r"am i (?:spending|overspending|saving)|save more|cut (?:back|down) on)\b", low):
            return self.run(self.money_ask, question=t)
        # voice memos (checked first: while a memo records, "stop recording" means the memo)
        _memo_on = __import__("memos").recording()
        if _memo_on:
            if re.search(r"\b(?:cancel|discard|delete|scrap|throw away|bin)\b.*\b(?:memo|recording|it|that)\b", low):
                return self.run(self.discard_voice_memo)
            if re.search(r"\b(?:pause|resume|continue)\b.*\b(?:memo|recording)\b", low):
                return self.run(self.pause_voice_memo, on=bool(re.search(r"\bpause\b", low)))
            if re.search(r"\b(?:stop|save|end|finish)\b.*\b(?:memo|recording)\b|^(?:stop|save it|done|i'?m done|that'?s (?:it|all))[.!]?$", low):
                return self.run(self.stop_voice_memo)
        if re.search(r"\bvoice\s+(?:memo|note)s?\b|\b(?:record|take|start|make)\s+(?:a\s+|me\s+a\s+)?(?:voice\s+)?memo\b", low) \
                and not re.search(r"\b(?:stop|save|cancel|discard|open|show|where)\b", low):
            return self.run(self.start_voice_memo)
        if re.search(r"\b(?:open|show)\s+(?:my\s+)?(?:voice\s+)?memos\b", low):
            import memos
            memos.MEMO_DIR.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(["xdg-open", str(memos.MEMO_DIR)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
            return Result("Opening your memos.", "success")
        # meeting notes
        if re.search(r"\b(?:take|taking|start(?: taking)?|begin)\s+(?:meeting\s+)?notes\b|\brecord (?:this|the|my) "
                     r"(?:meeting|call)\b|\bnote[- ]?taker\b", low) and not re.search(r"\bstop\b", low):
            mode = "in_person" if re.search(r"\bin[- ]person\b|\bin the room\b|\bface to face\b|\boffline\b", low) else "online"
            return self.run(self.start_meeting_notes, mode=mode)
        if re.search(r"\b(?:stop|end|finish)\s+(?:taking\s+)?(?:the\s+)?(?:meeting\s+)?(?:notes|recording(?: the meeting| the call)?)\b"
                     r"|\bstop recording (?:the |this )?(?:meeting|call)\b", low):
            return self.run(self.stop_meeting_notes)
        mk = re.match(r"^(?:mark|flag|bookmark|star)\s+(?:that|this)(?:\s+(?:as\s+)?(?:important|down))?[.!]?\s*(.*)$", low) \
            or re.match(r"^(?:note that|important[,:]?)\s+(.+)$", low)
        if mk and __import__("meetings").recording():
            return self.run(self.mark_meeting, note=(mk.group(1) or "").strip())
        mjot = re.match(r"^(?:jot(?:\s+down)?|add\s+to\s+(?:my\s+)?meeting\s+notes?|meeting\s+jot)[,:]?\s+(.+)$", t, re.I)
        if mjot:
            return self.run(self.jot_meeting, note=mjot.group(1).strip())
        mprep = re.match(r"^(?:prep\s+me(?:\s+for)?|prepare\s+me\s+for|meeting\s+prep(?:\s+for)?)\s*(.*)$", t, re.I)
        if mprep and (not mprep.group(1) or re.search(r"\b(?:meeting|call|sync|next|1:1|check-?in)\b", mprep.group(1), re.I)):
            return self.run(self.prep_meeting, topic=mprep.group(1).strip())
        mask_m = re.match(r"^(?:ask\s+(?:my\s+)?meetings?|search\s+(?:my\s+)?meetings?(?:\s+for)?|in\s+(?:my\s+)?(?:past\s+)?meetings?)[,:]?\s+(.+)$", t, re.I)
        if mask_m:
            return self.run(self.ask_meetings_skill, question=mask_m.group(1).strip())
        if re.search(r"\b(?:pause|resume|continue)\s+(?:the\s+)?(?:meeting\s+)?(?:notes|recording)\b", low):
            return self.run(self.pause_meeting_notes, on=bool(re.search(r"\bpause\b", low)))
        if re.search(r"\b(?:open|show)\s+(?:my\s+)?meeting(?:s| notes| notepad)\b", low):
            return self.open_hub("meetings")
        if re.search(r"\b(?:last|latest|previous) meeting\b", low):
            return self.run(self.last_meeting)
        if re.search(r"\bwhat did we (?:decide|agree|discuss)\b", low):
            return self.run(self.ask_meetings_skill, question=t)
        if re.search(r"\bnews\b|\bheadlines?\b|\bwhat happened today\b|\bday in (?:summary|review)\b", low):
            m_add = re.search(r"\b(?:add|include|cover|follow|also give me)\s+(\w+)\s+(?:news|to (?:my )?news)", low)
            m_rem = re.search(r"\b(?:remove|drop|stop|no more|exclude)\s+(?:giving me\s+)?(\w+)\s+(?:news|from (?:my )?news)", low)
            if m_add or m_rem:
                return self.run(self.news_topics, add=m_add.group(1) if m_add else "",
                                remove=m_rem.group(1) if m_rem else "")
            if re.search(r"\b(?:open|show)(?: me)?(?: the)? news (?:page|in the hub)\b", low):
                return self.open_hub("news")
            kind = "morning" if "morning" in low else "noon" if re.search(r"\b(?:noon|midday|afternoon)\b", low) \
                else "evening" if re.search(r"\b(?:evening|tonight|what happened today|day in)\b", low) else ""
            tm = re.search(r"\b(politics|political|business|finance|money|tech|technology|sports?|football|"
                           r"entertainment|celebrity|celebrities|drama|gossip|health|science|world|global|"
                           r"international)\b", low)
            topic = (tm.group(1) if tm else "").replace("political", "politics")
            generic = re.search(r"\b(?:read|give|tell|play|what'?s|whats|any|catch me up on|update me on|brief me on)"
                                r"\b.*\b(?:news|headlines?)\b|\b(?:morning|noon|evening|today'?s|latest|the) "
                                r"(?:news|headlines)\b|\bwhat happened today\b|\bday in (?:summary|review)\b", low)
            about = re.search(r"\bnews (?:about|on|regarding)\b", low)
            if generic and not about:
                return self.run(self.read_news, kind=kind, topic=topic)
        if re.search(r"\bwhat did i miss\b|\b(?:read|check|go through)(?: me)? my inbox\b|\bwhat'?s in my inbox\b", low):
            return self.run(self.read_inbox)
        if re.search(r"\b(?:clear|dismiss|delete|remove)(?: all)?(?: my)? notifications?\b", low):
            return self.clear_notifications()
        if re.search(r"\b(?:read|check|show|what(?: are)?)(?: all)?(?: my)?(?: last| latest| recent)? notifications?\b|\bany new (?:messages?|notifications?)\b", low):
            return self.read_notifications(show_all=("all" in low))
        if re.search(r"\b(?:what have i been working on|how long have i been working|work (?:summary|tracker|log|stats)|my work today|summari[sz]e(?: my)? (?:activity|day|work)(?: for today| today)?|activity summary|what did i do today|what have i done today|recap(?: my)? day|my activity(?: for)? today)\b", low):
            return self.activity_summary()
        if re.search(r"\b(?:summari[sz]e|give me a summary of|summary of)(?: my| the| this| that)? (?:clipboard|copied text)\b|\bsummari[sz]e what i (?:just )?copied\b", low):
            return self.summarize_clipboard("summarize")
        if re.search(r"\bexplain(?: my| the| this| that)? (?:clipboard|copied text)\b|\bexplain what i (?:just )?copied\b", low):
            return self.summarize_clipboard("explain")
        m_sum_inline = re.match(r"^(?:please )?(?:can you )?(summari[sz]e|explain)(?: this| that)?:?\s+(.{20,})$", low)
        if m_sum_inline and not re.search(r"\b(?:web ?page|page|site|article|screen|knowledge base|kb|activity|day|work)\b", low):
            raw_txt = t[t.lower().find(m_sum_inline.group(2)):]
            mode = "explain" if m_sum_inline.group(1).startswith("explain") else "summarize"
            return self.summarize_inline(raw_txt, mode=mode)
        if re.search(r"\b(?:tell me about yourself|who are you|introduce yourself|describe yourself|what(?:'s| is) your personality|what are you like)\b", low):
            return self.about_self()
        if re.match(r"^(?:please )?(?:give me a |can you )?smile(?: for me| at me)?$", low):
            return self.do_emote("smile")
        if re.match(r"^(?:please )?(?:give (?:me )?a (?:little )?|can you )?chuckle(?: for me)?$", low):
            return self.do_emote("chuckle")
        if re.match(r"^(?:please )?(?:give me a |have a |can you )?laugh(?: for me| out loud)?$", low):
            return self.do_emote("laugh")
        if re.search(r"\b(?:taking a break|starting a break|i(?:'m| am) on a break|break time)\b", low):
            return self.take_break()

        # multi-step plans: songs, videos, and web searches
        m = re.match(
            r"^(?:play|watch|bring|put on|take)(?: me)?(?: a| an| any| some)?(?: videos?(?: of| about| on| by)?| clips?(?: of| about)?| songs?(?: by)?| music(?: by)?| track(?: by)?)?\s+(.+?)\s+on\s+(spotify|youtube music|yt music|youtube)\b.*$",
            low,
        )
        if m:
            return self.play_music(query=m.group(1).strip(), platform=m.group(2).strip())
        m = re.match(
            r"^(?:play|watch|show)(?: me)?(?: a| an)? (?:youtube )?(?:video|clip)(?: of| about| on| for)?\s+(.+)$",
            low,
        )
        if m:
            return self.play_music(query=m.group(1).strip(), platform="youtube")
        m = re.match(
            r"^(?:run a search|search (?:the web|online|google)|do a search)(?: for| on| about)?\s+(.+)$",
            low,
        )
        if m:
            return self.run_search_plan_cmd(m.group(1).strip())

        # personal profile, contacts & birthdays, drafting letters/replies/messages
        if re.search(r"\b(?:open|edit|show)(?: my)? (?:personal )?(?:profile|cv|bio)\b", low):
            return self.open_profile()
        m = re.match(r"^(?:send(?: an?)? email to|email) (.+?) (?:about (.+?) )?(?:saying|that|:)\s*(.+)$", low)
        if m:
            raw_body = t[t.lower().find(m.group(3)):]
            return self.run(self.send_email_msg, recipient=m.group(1).strip(),
                            subject=(m.group(2) or "").strip(), body=raw_body.strip())
        m = re.match(r"^(?:send(?: a)? telegram(?: message)? to|telegram) (.+?) (?:saying|that|:)\s*(.+)$", low)
        if m:
            raw_msg = t[t.lower().find(m.group(2)):]
            return self.run(self.send_telegram_msg, recipient=m.group(1).strip(), message=raw_msg.strip())
        # WhatsApp relationship-aware message drafting:
        # "send David. S a message on whatsapp, remind him to send me my invoice"
        # "send a whatsapp message to David. S to remind him..." / "message David. S on whatsapp ..."
        m = (
            re.match(r"^(?:send|write) (.+?) a (?:whatsapp )?message on whatsapp(?:[,\s]+(?:saying|that|to)?\s*)(.+)$", low)
            or re.match(r"^(?:send a whatsapp(?: message)? to|message|whatsapp) (.+?)(?:\s+on whatsapp)?(?:[,\s]+(?:saying|that|to|:)?\s+)(.+)$", low)
        )
        if m and ("whatsapp" in low):
            raw_rec = m.group(1).strip(" ,.")
            raw_top = m.group(2).strip(" ,")
            if raw_rec and raw_top:
                return self.run(self.send_whatsapp_msg, recipient=raw_rec, topic=raw_top)
        if re.search(r"\bimport(?: my)?(?: system)? contacts\b", low):
            return self.import_contacts_cmd()
        if re.search(r"\b(?:who do i talk to|show(?: my)? contacts|list(?: my)? contacts|my people)\b", low):
            return self.list_contacts_info()
        m = re.match(r"^(?:save|add|remember) ([a-z]+(?:\s+[a-z]+)?) as (?:my )?([a-z\s]+?)(?:,?\s+birthday\s+(.+))?$", low)
        if m:
            return self.add_contact_info(m.group(1), relationship=m.group(2).strip(), birthday=(m.group(3) or "").strip())
        m = re.match(r"^(?:remember|save|set)(?: that)? (?:my )?(?:([a-z\s]+?)\s+)?([a-z]+)'?s birthday (?:is|on)\s+(.+)$", low)
        if m:
            return self.add_contact_info(m.group(2), relationship=(m.group(1) or "").strip(), birthday=m.group(3).strip())
        m = re.match(r"^(?:help me )?(?:draft|write|compose)(?: a| an)? (letter|response|reply|message)(?: to ([a-z]+(?:\s+[a-z]+)?))?(?: (?:about|for|saying|to)\s+(.+))?$", low)
        if m and ("whatsapp" not in low):
            raw_kind = m.group(1)
            kind = "reply" if raw_kind in ("response", "reply") else raw_kind
            rec = (m.group(2) or "").strip()
            topic = (m.group(3) or "").strip()
            if rec in ("that", "it", "the notification", "last notification", "the message"):
                topic, rec = rec, ""
            return self.draft_writing(kind=kind, topic=topic, recipient=rec)

        # opt-in smart clipboard actions (before generic add_todo / add_kb_note)
        if re.search(r"\b(?:save|add|put|store) (?:what i (?:just )?copied|my clipboard|the clipboard) (?:to|in|into) (?:my )?(?:knowledge base|kb)\b", low):
            return self.save_clipboard_to_kb()
        if re.search(r"\b(?:add|put|turn) (?:what i (?:just )?copied|my clipboard|the clipboard) (?:to|on|into) (?:my )?(?:to[- ]?do(?: list)?|tasks?|a task)\b", low):
            return self.clipboard_to_todo()

        # hub UI direct control (theme, filter, tabs, reindex)
        m = re.search(
            r"\b(?:change|switch|set|use|make)(?: (?:the|my|delilah(?:'s)?|app))? "
            r"(?:theme(?: color)?|color(?: theme)?|appearance|mode) (?:to )?"
            r"(blue|green|black|white|light|dark|cyan|teal|violet|purple|amber|gold)\b",
            low,
        )
        if m:
            return self.set_theme(m.group(1))
        m = re.match(
            r"^(?:switch|change) to (?:the )?(blue|green|black|white|light|dark|cyan|teal|violet|purple|amber|gold) (?:theme|mode)$",
            low,
        )
        if m:
            return self.set_theme(m.group(1))
        if re.search(r"\b(?:re-?index|sync|refresh)(?: my)? (?:knowledge base|kb|docs)\b", low):
            import kb
            res = kb.reindex_all()
            return Result(f"Knowledge base synced: {res.get('files', 0)} updated file(s).", "success")
        if re.search(r"\b(?:show|view|open)(?: my)? (?:completed|done|finished) (?:tasks|to[- ]?dos?)\b", low):
            return self.control_hub("todo", tab="done")
        m = re.match(r"^(?:filter|search)(?: my)? (?:to[- ]?do(?: list)?|tasks) (?:for|by) (.+)$", low)
        if m:
            return self.control_hub("todo", query=m.group(1).strip())
        m = re.match(r"^(?:filter|search)(?: my)? (history|logs?|memory) (?:for|by) (.+)$", low)
        if m:
            pg = "logs" if m.group(1).startswith("log") else m.group(1)
            return self.control_hub(pg, query=m.group(2).strip())

        # knowledge base: add note BEFORE search so "add ... to my knowledge base" doesn't match search
        m = re.match(r"^(?:add|save|put|store)(?: a| new)?(?: note)? (.+?) (?:to|in|into) (?:my )?(?:knowledge base|kb)$", low)
        if m:
            raw_txt = t[t.lower().find(m.group(1)):t.lower().find(m.group(1)) + len(m.group(1))]
            return self.run(self.add_kb_note, text=raw_txt)

        m = re.match(r"^(?:add|save|put|store) (?:to|in|into) (?:my )?(?:knowledge base|kb):?\s+(.+)$", low)
        if m:
            raw_txt = t[t.lower().find(m.group(1)):]
            return self.run(self.add_kb_note, text=raw_txt)

        m = re.match(r"^(?:search|ask|check|query|look up)(?: in)? (?:my )?(?:knowledge base|kb|indexed docs?|local docs?)(?: for| about)?:?\s+(.+)$", low)
        if m:
            return self.search_kb(m.group(1).strip())

        m = re.match(r"^what (?:does|do) (?:my )?(?:knowledge base|kb|indexed docs?|local docs?) say about (.+)$", low)
        if m:
            return self.search_kb(m.group(1).strip())

        # to-do list: read / add / complete (check add/complete BEFORE list so "add ... to my to-do list" doesn't match list)
        m = re.match(r"^(?:add|put|create)(?: a| new)? (?:task |to[- ]?do )?(?:called |named )?(.+?) (?:to|on|into) (?:my )?(?:to[- ]?do(?: list)?|task ?list|tasks)$", low)
        if m:
            raw_title = t[t.lower().find(m.group(1)):t.lower().find(m.group(1)) + len(m.group(1))]
            w, rest = extract_when(raw_title)
            title = _clean_label(rest, [r"\b(?:please|can you|could you)\b"]) or raw_title
            return self.run(self.add_todo, title=title, due=w.text if w else "")

        # inbox sorting: "put emails from Indeed in updates", "mark mail from AliExpress as spam"
        m = re.search(r"\b(?:mark|put|move|treat|file|sort|count|class(?:ify)?)\s+(?:all\s+)?(?:the\s+)?"
                      r"(?:e-?mails?|mails?|messages?)\s+(?:from|by)\s+(.+?)\s+(?:as|in|into|under|to)\s+(?:the\s+)?"
                      r"(urgent|important|updates?|casual|nonsense|spam|junk|rubbish|useless)\b", low)
        if m:
            return self.run(self.sort_mail_sender, sender=m.group(1), category=m.group(2))

        m = re.match(r"^(?:move|push|reschedule|postpone|shift|change)(?: the| my)? (.+?)(?: task| to-?do)? "
                     r"(?:to|till|until|for) (.+)$", low)
        if m and not re.search(r"\b(?:meeting|event|alarm|timer|reminder|e-?mails?|mails?|window|file)\b", m.group(1)) \
                and extract_when(m.group(2))[0]:
            return self.run(self.move_todo, what=m.group(1), when_text=m.group(2))

        m = re.match(r"^(?:new task|add task|add to[- ]?do|add an? (?:urgent|important) task):?\s+(.+)$", low)
        if m:
            raw_title = t[t.lower().find(m.group(1)):]
            w, rest = extract_when(raw_title)
            title = _clean_label(rest, [r"\b(?:please|can you|could you)\b"]) or raw_title
            return self.run(self.add_todo, title=title, due=w.text if w else "")

        m = re.match(r"^(?:mark|check off|complete|finish)(?: the)?(?: task)?\s+(.+?)(?:\s+as\s+(?:done|complete|finished))?$", low)
        if m and not re.search(r"\b(?:alarm|timer|reminder|event)\b", low):
            return self.run(self.complete_todo, what=m.group(1).strip())

        if re.search(r"\b(?:what(?:'s| is)?(?: on)?(?: my)? to[- ]?do(?: list)?|read(?: my)? to[- ]?do(?: list)?|"
                     r"check(?: my)? to[- ]?do(?: list)?|what are my tasks|list(?: my)? tasks|my to[- ]?do(?: list)?)\b", low) \
                and not re.search(r"\b(?:add|put|create|new)\b", low):
            return self.list_todos(low)

        # in-app browser
        m = re.match(r"^click(?: on)? (.+?) in (?:your|delilah(?:'s)?|the) browser$", low)
        if m:
            return self.browser_click_el(m.group(1).strip())
        m = re.match(r"^scroll (up|down) in (?:your|delilah(?:'s)?|the) browser$", low)
        if m:
            return self.browser_scroll_page(m.group(1))
        m = re.match(r"^(?:open|load|browse|search)(?: for)? (.+?) in (?:your|delilah(?:'s)?|the in[- ]?app) browser$", low)
        if m:
            return self.browse_web(m.group(1).strip())
        m = re.match(r"^browse(?: to)? (.+)$", low)
        if m:
            return self.browse_web(m.group(1).strip())
        if re.search(r"\b(?:read|summari[sz]e)(?: this| the)? (?:web ?page|page|site|article)\b", low):
            return self.read_browser_page()

        # window & workspace management
        m = re.match(r"^(?:snap|tile)(?: this| the)?(?: window)? (?:to the )?(left|right)$", low)
        if m:
            return self.manage_window("snap_" + m.group(1))
        if re.fullmatch(r"(?:maximize|full ?screen)(?: this| the)? window", low):
            return self.manage_window("maximize")
        if re.fullmatch(r"(?:unmaximize|restore)(?: this| the)? window", low):
            return self.manage_window("restore")
        if re.fullmatch(r"minimize(?: this| the)? window", low):
            return self.manage_window("minimize")
        if re.fullmatch(r"close(?: this| the)? window", low):
            return self.manage_window("close_window")
        if re.fullmatch(r"show(?: the| my)? desktop", low):
            return self.manage_window("show_desktop")
        m = re.match(r"^(?:switch|go)(?: to)?(?: the)? (next|right|previous|prev|left) workspace$", low)
        if m:
            return self.manage_window("next_workspace" if m.group(1) in ("next", "right") else "prev_workspace")
        m = re.match(r"^move(?: this| the)? window to(?: the)? (next|right|previous|prev|left) workspace$", low)
        if m:
            return self.manage_window("move_next_workspace" if m.group(1) in ("next", "right") else "move_prev_workspace")

        # smart form-filling from memory ("type my email", "fill this with my phone number")
        m = re.match(r"^(?:type|enter|insert|fill(?: in| this(?: with)?)?) my ([a-z0-9 _-]{2,30})$", low)
        if m and m.group(1).strip() not in ("clipboard", "dictation"):
            return self.fill_from_memory(m.group(1).strip())

        # screen vision & mouse control
        if re.search(r"\b(?:what(?:'s| is) on (?:my |the )?screen|(?:read|describe|summari[sz]e) (?:my |the )?screen)\b", low):
            return self.read_screen()
        m = re.match(r"^double[- ]?click(?: on)? (.+)$", low)
        if m:
            return self.screen_click(m.group(1).strip(), button="left", double=True)
        m = re.match(r"^right[- ]?click(?: on)? (.+)$", low)
        if m:
            return self.screen_click(m.group(1).strip(), button="right", double=False)
        m = re.match(r"^click(?: on)? (.+)$", low)
        if m:
            return self.screen_click(m.group(1).strip(), button="left", double=False)
        m = re.match(r"^drag (.+?) to (.+)$", low)
        if m:
            return self.screen_drag(m.group(1).strip(), m.group(2).strip())
        m = re.match(r"^scroll (up|down|left|right)\b", low)
        if m:
            return self.screen_scroll(m.group(1))

        # cancel / delete
        m = re.search(r"\b(?:cancel|delete|remove|turn off|clear|stop)\b(?: (?:my|the|all|all my|every))? ?(.*?)\b(alarms?|timers?|reminders?|events?|meetings?|appointments?)\b(.*)$", low)
        if m:
            what = f"{m.group(1)} {m.group(3)}".strip()
            if re.search(r"\b(?:all|every)\b", low):
                what = ("all " + what).strip()
            return self.run(self.cancel, kind=m.group(2), what=what)

        # list
        if re.search(r"\b(?:what|which|list|show|any)\b.*\b(alarms?|timers?|reminders?)\b", low) and \
                not re.search(r"\b(?:set|add|create)\b", low):
            if re.search(r"how (?:much|long).*\btimer\b|\btimer\b.*\bleft\b", low):
                return self.list_alarms("timer")
            k = re.search(r"\b(alarm|timer|reminder)s?\b", low).group(1)
            return self.list_alarms(k)
        if re.search(r"how (?:much time|long)(?: is)? left|time left on (?:my |the )?timer", low):
            return self.list_alarms("timer")

        # connected apps: "read my latest linkedin messages", "post on linkedin: …", "any new emails"
        app_m = re.search(r"\b(gmail|linked ?in|instagram|insta|facebook|fb|twitter|tweet|pinterest|whats ?app|youtube)\b", low) \
            or re.search(r"\b(?:on|to) (x)\b", low)
        if re.search(r"^(?:please )?(?:post|tweet|share|publish|(?:make|write|create|draft) (?:a |an )?"
                     r"(?:\w+ )?(?:post|tweet|caption))\b", low) and (app_m or low.startswith("tweet")):
            body = t.strip()
            mt = re.search(r"(?::|\bsaying\b|\bthat says\b)\s*(.+)$", body, re.I)
            mtop = re.search(r"\babout\s+(.+)$", body, re.I)
            app_name = app_m.group(1) if app_m else "x"
            return self.run(self.post_to_app, app=app_name, text=mt.group(1) if mt else "",
                            topic=mtop.group(1) if (mtop and not mt) else "")
        if re.search(r"\b(?:read|check|show|any|what(?:'s| are)?|latest|new|recent|unread|open)\b", low) and \
                re.search(r"\b(?:messages?|dms?|inbox|notifications?|e-?mails?|mails?|chats?)\b", low) and \
                (app_m or re.search(r"\b(?:e-?mails?|gmail|inbox)\b", low)) and \
                not re.search(r"\b(?:send|reply|write|draft)\b", low):
            mc = re.search(r"\b(urgent|important|casual|nonsense|spam|junk|updates?)\b", low)
            cat = {"update": "updates", "spam": "nonsense", "junk": "nonsense"}.get(mc.group(1), mc.group(1)) if mc else ""
            return self.run(self.read_app_messages, app=app_m.group(1) if app_m else "gmail", category=cat)
        # disk space (read-only)
        if re.search(r"\bwhat(?:'s| is) (?:taking|using|eating) (?:up )?(?:so much |all (?:the |my )?|my )?(?:disk |storage |drive )?space\b|"
                     r"\bwhy is my (?:disk|storage|drive|hard drive|laptop|computer|ssd) (?:so )?full\b|"
                     r"\b(?:analy[sz]e|check|scan|inspect)\b.*\b(?:disk|storage|drive|disk space)\b|"
                     r"\b(?:disk|storage) (?:usage|space|is full)\b|\bfree up (?:some )?(?:disk |storage )?space\b|"
                     r"\bclean (?:up )?my (?:disk|storage|drive|laptop|computer)\b", low):
            return self.analyze_disk(low)
        # google calendar link
        if re.search(r"\b(?:connect|link|sync|hook up|set up|add|sign (?:in|into))\b.*\bgoogle\b.*\bcalendar\b|"
                     r"\b(?:connect|link|sync)\b (?:to |with )?(?:my |the )?calendar\b|"
                     r"\bis my (?:google )?calendar connected\b", low):
            return self.connect_calendar(check_only=bool(re.search(r"\bis my (?:google )?calendar connected\b", low)))
        # planning: "plan a 2 hour study session tomorrow", "find time for gym this week"
        m = re.match(r"^(?:please |can you |could you )?(?:plan|pencil in|fit in|squeeze in|"
                     r"find (?:me )?(?:some )?time (?:for|to)|block (?:out )?(?:some )?time for|make time for)\s+(.+)$",
                     t.strip().rstrip(".?!"), re.I)
        if m and not re.match(r"(?:my|the) (?:day|week|schedule)\b", m.group(1), re.I):
            body = m.group(1)
            w, rest = extract_when(self._split_duration(body)[1])
            dsecs, _ = self._split_duration(body)
            return self.run(self.plan_event, title=rest if w else self._split_duration(body)[1],
                            day=w.text if w else "", duration=f"{int(dsecs // 60)} minutes" if dsecs else "")
        if re.search(r"\b(?:when am i free|when (?:are|do) i have (?:free )?time|free (?:time|slots?)|"
                     r"(?:am i|are we) free (?:today|tomorrow|on \w+|this \w+)\s*$|plan (?:my|the) (?:day|week)|"
                     r"find (?:me )?(?:a )?(?:free )?(?:slot|gap|window))\b", low):
            secs, rest = self._split_duration(low)
            return self.find_free_time(rest, f"{int(secs // 60)} minutes" if secs else "")
        # schedule
        if re.search(r"\b(?:what(?:'s| is)? (?:on )?(?:my )?(?:calendar|schedule|agenda)|what do i have|"
                     r"am i (?:free|busy)|do i have (?:any(?:thing)?|meetings?|plans|events?)|my (?:schedule|agenda|day))\b", low):
            return self.get_schedule(low)

        # alarm
        if re.search(r"\b(?:alarm|wake me(?: up)?)\b", low):
            w, rest = extract_when(t)
            label = _clean_label(rest, [r"\bwake me(?: up)?\b", r"\balarm(?: clock)?\b",
                                        r"\b(?:set|create|add|make|put|please|can you|could you|an?|the|me|my|new)\b",
                                        r"\b(?:for|called|named)\b"])
            time_txt = w.text if w else ""
            if w and w.duration:  # "alarm in 20 minutes"
                time_txt = f"in {fmt_duration(w.duration)}"
            return self.run(self.set_alarm, time=time_txt, label=label.capitalize() if label else "",
                            repeat=w.repeat if w else "")

        # timer
        if re.search(r"\btimer\b", low) or re.match(r"^(?:count ?down|countdown)\b", low):
            secs = parse_duration(low)
            label = ""
            m = re.search(r"\b(?:for|called|named)\s+(?:the\s+)?([a-z][a-z ]+?)(?:\s+(?:for|in)\s+\d|$)", low)
            if m and not re.match(rf"^(?:\d|{'|'.join(['a ', 'an ', 'one', 'two', 'five', 'ten', 'half'])})", m.group(1)):
                label = m.group(1).strip()
            m2 = re.search(r"\b(\w+) timer\b", low)
            if m2 and m2.group(1) not in ("a", "the", "my", "set", "start", "minute", "second", "hour", "new"):
                label = m2.group(1)
            return self.run(self.set_timer, duration=low if secs else "", label=label)

        # reminder
        if re.search(r"\bremind me\b|\b(?:set|add|create)(?: a| an)? reminder\b|^reminder\b", low):
            w, rest = extract_when(t)
            text = _clean_label(rest, [r"\b(?:please|can you|could you)\b", r"\bremind me\b",
                                       r"\b(?:set|add|create)(?: a| an)? reminder\b", r"^reminder\b"])
            return self.run(self.set_reminder, when=w.text if w else "", text=text)

        # calendar add
        if re.search(r"\b(?:add|put|schedule|create|book|set up|make)\b.*\b(?:calendar|event|meeting|appointment|call)\b", low) or \
                re.match(r"^(?:schedule|book)\b", low):
            w, rest = extract_when(t)
            title = _clean_label(rest, [r"\b(?:please|can you|could you)\b",
                                        r"\b(?:add|put|schedule|create|book|set up|make)\b",
                                        r"\b(?:to|on|in|into)\s+(?:my|the)\s+calendar\b", r"\bcalendar\b",
                                        r"\b(?:an?|new)\s+(?:event|appointment)\b", r"^\s*(?:an?|my)\b"])
            dur = ""
            md = re.search(r"\bfor\s+((?:\d+|an?|one|two|half an?)\s+(?:hours?|minutes?|mins?))\b", low)
            if md:
                dur = md.group(1)
                title = _clean_label(title.replace(md.group(0), ""), [])
            loc = ""
            ml = re.search(r"\b(?:at|in)\s+(?:the\s+)?([A-Z][\w' ]+)$", rest)
            if ml:
                loc = ml.group(1).strip()
                title = _clean_label(title[: title.lower().rfind(ml.group(0).lower())] if ml.group(0).lower() in title.lower() else title, [])
            return self.run(self.add_event, title=title.capitalize() if title and title[0].islower() else title,
                            when=w.text if w else "", duration=dur, location=loc)

        # weather
        if re.search(r"\b(?:weather|forecast|temperature outside|umbrella|will it rain|is it (?:going to )?rain|"
                     r"how (?:hot|cold|warm) is it)\b", low):
            return self.get_weather(low)

        # memory
        m = re.match(r"^(?:please )?remember(?: that)? (.+)$", low)
        if m:
            return self.remember(t[t.lower().find(m.group(1)):])
        m = re.match(r"^forget (?:that |about )?(.+)$", low)
        if m and not re.search(r"\bit\b$", low):
            return self.forget(m.group(1))
        m = re.match(r"^what(?:'s| is| are) my (.+)$", low)
        if m and m.group(1) not in ("name",) and store.recall_all():
            r = self.recall(m.group(1))
            if r.state != "error":
                return r
        m_deictic = re.match(r"^(?:please )?(?:can you )?(summari[sz]e|explain)(?: this| that| it)?$", low)
        if m_deictic:
            return self.summarize_clipboard("explain" if m_deictic.group(1).startswith("explain") else "summarize")
        return None


def upcoming_summary(timers, limit: int = 4) -> list[str]:
    """Short strings for the agent context: next alarms/reminders + today's events."""
    out = []
    for r in timers.upcoming()[:limit]:
        out.append(f"{r['kind']} {When(dt.datetime.fromtimestamp(r['fire_at']), True).spoken()} ({r['label']})")
    try:
        now = dt.datetime.now()
        for e in gcal.list_events(now.timestamp(), (now + dt.timedelta(hours=36)).timestamp())[:limit]:
            out.append(f"event {When(dt.datetime.fromtimestamp(e['start']), True).spoken()}: {e['title']}")
    except Exception:
        pass
    return out
