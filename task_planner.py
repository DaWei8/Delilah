"""Time-sensitive tasks: turning urgent alerts into tasks, deciding when they're due, and reminding.

plan()            rules: an instant first answer for "what's the task and when must it be done"
                  (explicit times in the message, ASAP words, how urgent it is, quiet hours)
refine_async()    asks the AI (Cloud Boost if set up, else Delilah's local model) for a better
                  task title and due time, in the background, and updates the task if the
                  answer is sensible and you haven't changed the time yourself
create_from_alert()  one open task per sender: a new urgent message from the same person
                  tightens the existing task instead of adding another
TaskReminder      background thread: urgent tasks are announced 1 h and 15 min before, when
                  due, and twice more if overdue; high: 30 min before and when due; normal
                  tasks with a time: when due
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import threading
import time

import config
import store

# minutes relative to the due time at which Delilah speaks up
SCHEDULE = {"urgent": [-60, -15, 0, 30, 90], "high": [-30, 0], "normal": [0]}
QUIET_START, QUIET_END = (22, 0), (7, 30)       # don't schedule normal-urgency work at night

_ASAP = re.compile(r"\b(asap|a\.s\.a\.p|right now|immediately|urgent(?:ly)?|emergency|now please|"
                   r"as soon as (?:possible|you can)|quick(?:ly)?|hurry|help)\b", re.I)
_CALL = re.compile(r"\b(missed (?:voice |video )?call|call me|call back|ring me)\b", re.I)
_PAY = re.compile(r"\b(invoice|payment|pay|overdue|bill|transfer|debit|refund)\b", re.I)
_SECURITY = re.compile(r"\b(security alert|sign.?in|log.?in|password|suspicious|verify)\b", re.I)


def _in_quiet(d: dt.datetime) -> bool:
    t = (d.hour, d.minute)
    return t >= QUIET_START or t < QUIET_END


def _next_morning(d: dt.datetime) -> dt.datetime:
    base = d if d.hour >= 12 else d - dt.timedelta(days=1)
    return (base + dt.timedelta(days=1)).replace(hour=8, minute=30, second=0, microsecond=0)


def _snip(body: str, n: int = 60) -> str:
    b = " ".join((body or "").split())
    return b if len(b) <= n else b[:n - 1].rsplit(" ", 1)[0] + "…"


def plan(app: str, sender: str, body: str, urgency: str = "urgent", now: dt.datetime | None = None) -> dict:
    """{title, due (epoch), priority, reason} from an urgent message, using rules only."""
    now = now or dt.datetime.now()
    app_l = (app or "").strip()
    who = (sender or app_l or "them").strip()
    text = " ".join((body or "").split())
    # what to do
    if _CALL.search(text):
        title = f"Call {who} back"
    elif _SECURITY.search(text) and app_l.lower() in ("gmail", "email", "mail", ""):
        title = f"Check {who}: {_snip(text, 50)}"
    elif _PAY.search(text):
        title = f"Sort out payment with {who}: “{_snip(text, 50)}”"
    else:
        title = f"Reply to {who}: “{_snip(text)}”" if text else f"Get back to {who}"
    if app_l and app_l.lower() not in title.lower() and app_l.lower() not in ("gmail",):
        title += f" ({app_l})"
    # when
    priority = "urgent"
    due, reason = None, ""
    try:
        from when import extract_when
        w, _ = extract_when(text)
    except Exception:
        w = None
    if w and now < w.dt < now + dt.timedelta(days=14):
        due = w.dt if w.has_time else w.dt.replace(hour=10, minute=0)
        if re.search(r"\b(?:by|before|until|no later than)\b", text, re.I) and w.has_time:
            due = due - dt.timedelta(minutes=15)
            reason = f"they need it by {w.spoken()}, so 15 minutes before"
        else:
            reason = f"they mentioned {w.spoken()}"
    elif urgency == "very_urgent" or _ASAP.search(text):
        due = now + dt.timedelta(minutes=15)
        reason = "it sounds like an emergency or they asked for it right away"
    elif _CALL.search(text):
        due = now + dt.timedelta(minutes=30)
        reason = "a missed call usually wants a quick call back"
    else:
        due = now + dt.timedelta(hours=2)
        reason = "it's urgent but gave no time, so within two hours"
    if urgency != "very_urgent" and not _ASAP.search(text) and _in_quiet(due) and not (w and w.has_time):
        due = _next_morning(due)
        reason += "; moved to the morning because it's late"
    explicit = bool(w and now < w.dt < now + dt.timedelta(days=14))
    asap = urgency == "very_urgent" or bool(_ASAP.search(text))
    return {"title": title[:140], "due": due.timestamp(), "priority": priority, "reason": reason,
            "explicit": explicit, "asap": asap}


def _ask_ai(brain, app: str, sender: str, body: str, now: dt.datetime) -> dict | None:
    """{task, due_in_minutes, why} from the AI, or None."""
    instr = ("You turn an urgent message into ONE to-do for the user and decide when it must be done. "
             "Reply with ONLY compact JSON: {\"task\": \"<imperative, max 10 words>\", "
             "\"due_in_minutes\": <integer from 5 to 10080>, \"why\": \"<max 12 words>\"}. "
             "Use any deadline in the message. Emergencies: 5-20. Waiting on a reply: 30-180. "
             "Payments/admin: within the working day. Avoid 22:00-07:30 unless it's an emergency.")
    msg = (f"Now: {now.strftime('%A %d %B %Y, %H:%M')}\nApp: {app}\nFrom: {sender}\n"
           f"Message: {(body or '')[:600]}")
    raw = ""
    if not getattr(config, "PRIVATE_DATA_LOCAL_ONLY", True):
        try:
            import cloud_llm
            raw = cloud_llm.summarize(msg, instr, max_tokens=90) or ""
        except Exception:
            raw = ""
    if not raw and brain is not None:
        try:
            with brain._acquire_lock(None, timeout=30):
                brain._ensure(silent=True)
                out = brain.llm.create_chat_completion(
                    messages=[{"role": "system", "content": instr + ("\n/no_think" if brain.is_qwen3 else "")},
                              {"role": "user", "content": msg}],
                    temperature=0.1, max_tokens=90)
                brain.last_used = time.time()
            raw = out["choices"][0]["message"]["content"] or ""
        except Exception:
            raw = ""
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return None
    try:
        j = json.loads(m.group(0))
        mins = int(float(j.get("due_in_minutes")))
        task = " ".join(str(j.get("task") or "").split()).strip(" .\"")
    except Exception:
        return None
    if not (5 <= mins <= 7 * 1440) or not (3 <= len(task) <= 120):
        return None
    return {"task": task[:1].upper() + task[1:], "minutes": mins, "why": str(j.get("why") or "")[:120]}


def refine_async(todo_id: int, brain, app: str, sender: str, body: str, keep_due: bool = False,
                 asap: bool = False):
    """Let the AI decide the task and due time; update the task unless you've changed it since."""
    if not getattr(config, "TASKS_AI_DUE", True):
        return

    def _go():
        now = dt.datetime.now()
        r = _ask_ai(brain, app, sender, body, now)
        if not r:
            return
        with store.db() as con:
            row = con.execute("SELECT done, auto_due FROM todos WHERE id=?", (todo_id,)).fetchone()
        if not row or row["done"] or not row["auto_due"]:
            return
        title = r["task"] if who_in(r["task"], sender) else f"{r['task']} ({sender})"
        if keep_due:     # the message named a time: trust the calendar maths, take the AI's wording
            store.update_todo(todo_id, title=title[:140])
            print(f"[tasks] AI titled “{title}” (kept the time from the message)", flush=True)
            return
        due = now + dt.timedelta(minutes=r["minutes"])
        why = r["why"]
        if not asap and _in_quiet(due):
            due = _next_morning(due)
            why = (why + "; moved to the morning").strip("; ")
        store.update_todo(todo_id, title=title[:140], due=due.timestamp(),
                          reason=f"Delilah: {why}" if why else "Delilah decided")
        print(f"[tasks] AI set “{title}” due {due.strftime('%a %H:%M')} ({r['why']})", flush=True)

    threading.Thread(target=_go, daemon=True, name="task-ai").start()


def who_in(task: str, sender: str) -> bool:
    first = (sender or "").split()[0].lower() if sender else ""
    return not first or first in task.lower()


def create_from_alert(app: str, sender: str, body: str, urgency: str = "urgent", brain=None,
                      source: str = "notification", url: str = "") -> int | None:
    """Add (or tighten) the task for an urgent message, preserving any link inside it. Returns the task id."""
    if not getattr(config, "TASKS_FROM_URGENT", True):
        return None
    store.init()
    found_url = (url or "").strip() or store.extract_url(body) or store.extract_url(sender)
    p = plan(app, sender, body, urgency)
    key = "alert:" + hashlib.md5(f"{(app or '').lower()}|{(sender or '').lower()}".encode()).hexdigest()[:16]
    origin = f"{app} · {sender}".strip(" ·")
    with store.db() as con:
        row = con.execute("SELECT * FROM todos WHERE done=0 AND remote_id=?", (key,)).fetchone()
    if row:
        upd: dict = {}
        if p["due"] < (row["due"] or 9e18) - 60:
            upd.update(due=p["due"], reason=p["reason"], priority="urgent")
        if found_url and not (row["url"] if "url" in row.keys() else ""):
            upd["url"] = found_url
        if upd:
            store.update_todo(row["id"], **upd)
        return row["id"]
    tid = store.add_todo(p["title"], p["due"], p["priority"], source=source, remote_id=key, url=found_url)
    store.update_todo(tid, reason=p["reason"], origin=origin, auto_due=1, remind_count=0)
    store.log_event("todo_auto", f"{p['title']} (due {dt.datetime.fromtimestamp(p['due']).strftime('%a %H:%M')})")
    print(f"[tasks] urgent → task “{p['title']}” due "
          f"{dt.datetime.fromtimestamp(p['due']).strftime('%a %H:%M')} ({p['reason']})", flush=True)
    refine_async(tid, brain, app, sender, body, keep_due=p["explicit"], asap=p["asap"])
    return tid


# ---------------------------------------------------------------------- reminders
def _has_time(ts: float) -> bool:
    d = dt.datetime.fromtimestamp(ts)
    return not (d.hour == 0 and d.minute == 0)


def due_phrase(mins: float) -> str:
    m = int(round(abs(mins)))
    if m < 2:
        return "now"
    span = f"{m} minutes" if m < 90 else (f"{round(m / 60)} hours" if m < 1440 * 2 else f"{round(m / 1440)} days")
    return f"in {span}" if mins > 0 else f"{span} ago"


def reminder_text(t: dict, offset: int, minutes_to_due: float | None = None) -> str:
    """offset: which point of the schedule fired (<0 before, 0 at, >0 after); minutes_to_due: the real gap."""
    title = t["title"].rstrip(".")
    left = -offset if minutes_to_due is None else minutes_to_due
    if offset < 0:
        return f"Heads up: {title} is due {due_phrase(left)}."
    if offset == 0:
        return f"It's time: {title}."
    return f"{title} was due {due_phrase(left)}. Say done when it's finished, or move it to later."


class TaskReminder(threading.Thread):
    """Speaks up about time-sensitive tasks. remind(text, task) does the talking."""

    def __init__(self, remind, every: float = 20.0):
        super().__init__(daemon=True, name="task-reminders")
        self.remind = remind
        self.every = every
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        while not self._stop.wait(self.every):
            try:
                self.check()
            except Exception as e:
                print(f"[tasks] reminders: {e}", flush=True)

    def check(self, now: float | None = None) -> list:
        now = now or time.time()
        fired = []
        with store.db() as con:
            rows = [dict(r) for r in con.execute(
                "SELECT * FROM todos WHERE done=0 AND due>0 AND due < ? AND due > ?",
                (now + 2 * 3600, now - 3 * 3600))]
        for t in rows:
            prio = t.get("priority") or "normal"
            sched = SCHEDULE.get(prio, SCHEDULE["normal"])
            if prio == "normal" and not _has_time(t["due"]):
                continue
            done = int(t.get("remind_count") or 0)
            passed = [i for i, off in enumerate(sched) if now >= t["due"] + off * 60]
            if not passed or passed[-1] < done:
                continue
            idx = passed[-1]                  # if Delilah was off, only the latest one fires
            store.update_todo(t["id"], remind_count=idx + 1)
            off = sched[idx]
            # a pre-reminder whose moment is long gone (created late) gets folded into the next
            if off < 0 and now > t["due"]:
                continue
            txt = reminder_text(t, off, (t["due"] - now) / 60.0)
            fired.append((t["id"], txt))
            try:
                self.remind(txt, t)
            except Exception as e:
                print(f"[tasks] remind failed: {e}", flush=True)
        return fired
