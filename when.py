"""Fast local natural-language date/time parsing for alarms, reminders and calendar.

parse_when("tomorrow at 7:30am")          -> When(dt=..., has_time=True, ...)
parse_when("in 20 minutes")               -> When(dt=now+20m, has_time=True)
parse_when("every weekday at 6")          -> When(dt=next 6:00, repeat="weekdays")
parse_when("next friday")                 -> When(dt=friday 09:00, has_time=False)

extract_when(text) finds the time expression inside a longer sentence and returns
(When | None, remaining_text) so "remind me to call mum tomorrow at 5" splits into
the time and "call mum".
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
WD_RE = r"(?:mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)"
MONTHS = ["january", "february", "march", "april", "may", "june", "july",
          "august", "september", "october", "november", "december"]
MON_RE = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"

NUM_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty five": 45,
    "fifty": 50, "sixty": 60, "ninety": 90, "half an": 0.5, "half a": 0.5,
    "a couple of": 2, "a couple": 2, "a few": 3, "couple of": 2, "few": 3,
}
_NUM_ALT = "|".join(sorted((re.escape(k) for k in NUM_WORDS), key=len, reverse=True))
NUM_RE = rf"(?:\d+(?:\.\d+)?|{_NUM_ALT})"

# Default clock time when only a day was given ("tomorrow", "on friday")
PART_OF_DAY = {"morning": (9, 0), "noon": (12, 0), "midday": (12, 0), "afternoon": (15, 0),
               "evening": (18, 0), "tonight": (20, 0), "night": (21, 0), "midnight": (0, 0)}
DEFAULT_DAY_TIME = (9, 0)


def clock(d: dt.datetime, short: bool = False) -> str:
    """'7:05 PM' regardless of locale (en_NG has no AM/PM marker for %p). short drops ':00'."""
    h = d.hour % 12 or 12
    t = f"{h}:{d.minute:02d} {'AM' if d.hour < 12 else 'PM'}"
    return t.replace(":00 ", " ") if short else t


@dataclass
class When:
    dt: dt.datetime
    has_time: bool          # False = only a date was said ("tomorrow"); time is a default
    repeat: str = ""        # "", "daily", "weekdays", "weekends", or a weekday name
    duration: float = 0.0   # seconds, set for "in 10 minutes"/"for 2 hours" style inputs
    ambiguous: bool = False # "at 7" with no am/pm/morning/evening: worth asking
    text: str = ""          # the matched time expression

    def spoken(self, now: dt.datetime | None = None) -> str:
        now = now or dt.datetime.now()
        t = clock(self.dt, short=True)
        d = self.dt.date()
        if d == now.date():
            day = "today"
        elif d == now.date() + dt.timedelta(days=1):
            day = "tomorrow"
        elif 0 < (d - now.date()).days < 7:
            day = self.dt.strftime("%A")
        else:
            day = self.dt.strftime("%A, %B ") + str(self.dt.day)
        if self.repeat == "daily":
            return f"every day at {t}"
        if self.repeat == "weekdays":
            return f"every weekday at {t}"
        if self.repeat == "weekends":
            return f"every weekend at {t}"
        if self.repeat in WEEKDAYS:
            return f"every {self.repeat.title()} at {t}"
        return f"{day} at {t}" if self.has_time else day


def _num(s: str) -> float:
    s = s.strip().lower()
    if s in NUM_WORDS:
        return float(NUM_WORDS[s])
    return float(s)


def _unit_seconds(u: str) -> int:
    return {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}.get(u[:1].lower(), 60)


DUR_RE = rf"({NUM_RE})\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?)"
# 7, 7:30, 7.30, 0730, 7 30 am, 7am, 19:00, 7 o'clock
CLOCK_RE = (r"(\d{1,2})(?:[:.](\d{2})|\s+(\d{2})(?=\s*(?:a\.?m\.?|p\.?m\.?)))?\s*"
            r"(a\.?\s?m\.?|p\.?\s?m\.?|o'?\s?clock|in the morning|in the evening|in the afternoon|at night|tonight)?")


def parse_duration(text: str) -> float | None:
    """'1 hour and 30 minutes' -> 5400. Returns None if no duration found."""
    total, found = 0.0, False
    t = text.lower().replace("an hour and a half", "90 minutes").replace("hour and a half", "90 minutes")
    t = t.replace("half an hour", "30 minutes").replace("half a minute", "30 seconds")
    for m in re.finditer(DUR_RE, t):
        total += _num(m.group(1)) * _unit_seconds(m.group(2))
        found = True
    return total if found else None


def _apply_clock(base: dt.datetime, h: int, m: int, mer: str, now: dt.datetime, day_given: bool):
    mer = (mer or "").replace(".", "").replace(" ", "").lower()
    if h > 23 or m > 59:
        return None
    if mer in ("pm", "intheevening", "intheafternoon", "atnight", "tonight") and h < 12:
        h += 12
    elif mer in ("am", "inthemorning") and h == 12:
        h = 0
    out = base.replace(hour=h, minute=m, second=0, microsecond=0)
    ambiguous = not mer and 1 <= h <= 11
    if not day_given and out <= now:
        # "at 7" when it's 9am -> 7pm today if that's ahead, else tomorrow 7am
        if ambiguous and out + dt.timedelta(hours=12) > now:
            out += dt.timedelta(hours=12)
        else:
            out += dt.timedelta(days=1)
    return out


def parse_when(text: str, now: dt.datetime | None = None) -> When | None:
    w, _ = extract_when(text, now)
    return w


def extract_when(text: str, now: dt.datetime | None = None):
    """Find a date/time expression in text. Returns (When|None, text_without_it)."""
    now = now or dt.datetime.now()
    t = " " + re.sub(r"\s+", " ", text.lower().strip()) + " "
    # 24-hour "0730"/"1930" -> "07:30" (only after at/for/by so years are safe)
    t = re.sub(r"\b(at|for|by) ([01]\d|2[0-3])([0-5]\d)\b", r"\1 \2:\3", t)
    spans = []

    def take(m):
        spans.append(m.span())

    # --- relative: "in 20 minutes", "20 minutes from now", "for 10 minutes" (timers)
    m = re.search(rf"\b(?:in|after|for)\s+((?:{DUR_RE})(?:\s*(?:and|,)?\s*(?:{DUR_RE}))*)\b"
                  r"|\b(?:an hour and a half|half an hour)\b"
                  rf"|\b({DUR_RE}(?:\s*(?:and|,)?\s*{DUR_RE})*)\s+from now\b", t)
    if m:
        secs = parse_duration(m.group(0))
        if secs:
            take(m)
            return When(now + dt.timedelta(seconds=secs), True, duration=secs,
                        text=m.group(0).strip()), _cut(text, t, spans)

    # --- repeat: every day / every weekday / every monday / daily
    repeat = ""
    m = re.search(rf"\b(?:every ?day|daily|each day)\b|\bevery (weekday|week day|weekend)s?\b|\bevery ({WD_RE})\b"
                  r"|\b(?:on )?(?:weekdays|week days|weekends)\b", t)
    if m:
        take(m)
        g = m.group(0)
        if "weekend" in g:
            repeat = "weekends"
        elif "weekday" in g or "week day" in g:
            repeat = "weekdays"
        elif m.group(2):
            repeat = _weekday_name(m.group(2))
        else:
            repeat = "daily"

    # --- day
    day = None
    m = re.search(r"\b(today|tonight|this (?:morning|afternoon|evening)|tomorrow(?: (?:morning|afternoon|evening|night))?|"
                  r"day after tomorrow|the day after tomorrow)\b", t)
    if m:
        take(m)
        g = m.group(1)
        if "day after" in g:
            day = now.date() + dt.timedelta(days=2)
        elif g.startswith("tomorrow"):
            day = now.date() + dt.timedelta(days=1)
        else:
            day = now.date()
    if day is None:
        m = re.search(rf"\b(?:on |this |next |coming )?({WD_RE})\b", t)
        if m and not repeat:
            take(m)
            wd = WEEKDAYS.index(_weekday_name(m.group(1)))
            delta = (wd - now.weekday()) % 7
            if delta == 0:
                delta = 7
            if m.group(0).startswith("next ") and delta < 7 and (wd - now.weekday()) % 7 != 0:
                pass  # "next friday" on a Tuesday = this coming Friday (common usage)
            day = now.date() + dt.timedelta(days=delta)
    if day is None:
        m = re.search(rf"\b(?:on )?(?:the )?(\d{{1,2}})(?:st|nd|rd|th)?(?: of)? ({MON_RE})\b|\b(?:on )?({MON_RE}) (?:the )?(\d{{1,2}})(?:st|nd|rd|th)?\b", t)
        if m:
            dnum = int(m.group(1) or m.group(4))
            mon = _month_num(m.group(2) or m.group(3))
            try:
                cand = dt.date(now.year, mon, dnum)
                if cand < now.date():
                    cand = dt.date(now.year + 1, mon, dnum)
                day = cand
                take(m)
            except ValueError:
                pass
    if day is None:
        m = re.search(r"\b(?:on )?(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", t)
        if m:  # day/month (Nigerian/UK order)
            try:
                y = int(m.group(3)) if m.group(3) else now.year
                y = y + 2000 if y < 100 else y
                cand = dt.date(y, int(m.group(2)), int(m.group(1)))
                if not m.group(3) and cand < now.date():
                    cand = dt.date(y + 1, cand.month, cand.day)
                day = cand
                take(m)
            except ValueError:
                pass
    if day is None:
        m = re.search(r"\bnext week\b", t)
        if m:
            take(m)
            day = now.date() + dt.timedelta(days=(7 - now.weekday()))

    # --- clock time
    clock = None
    m = re.search(r"\b(?:at |by |around |for )?(noon|midday|midnight)\b", t)
    if m:
        take(m)
        clock = PART_OF_DAY[m.group(1)] + ("",)
    if clock is None:
        m = re.search(r"\b(?:at|by|around|for|@)\s+" + CLOCK_RE, t) or \
            re.search(r"\b" + r"(\d{1,2})(?:[:.](\d{2}))?\s*(a\.?\s?m\.?|p\.?\s?m\.?)", t) or \
            re.search(r"\b(\d{1,2}):(\d{2})\b()()", t)
        if m:
            g = m.groups()
            h = int(g[0])
            mi = int(g[1] or (g[2] if len(g) > 3 and g[2] else 0) or 0)
            mer = g[-1] or ""
            if not mer and (g[0].startswith("0") or h >= 13):
                mer = "24h"  # "07:30" / "19:00" are unambiguous
            if h <= 24:
                take(m)
                clock = (h % 24, mi, mer)
    if clock is None:
        m = re.search(r"\b(?:half past|quarter past|quarter to) (\d{1,2}|" + _NUM_ALT + r")\b", t)
        if m:
            h = int(_num(m.group(1)))
            g = m.group(0)
            if g.startswith("half"):
                clock = (h, 30, "")
            elif g.startswith("quarter past"):
                clock = (h, 15, "")
            else:
                clock = ((h - 1) % 24, 45, "")
            take(m)

    # part of day words refine meridiem / default time
    pod = None
    m = re.search(r"\b(morning|afternoon|evening|tonight|night)\b", t)
    if m and m.group(1):
        pod = m.group(1)
        if not any(a <= m.start() < b for a, b in spans):
            take(m)

    if day is None and clock is None and not repeat and pod is None:
        return None, text

    has_time = clock is not None
    ambiguous = False
    day_given = day is not None or bool(repeat)
    base_day = day or now.date()
    base = dt.datetime.combine(base_day, dt.time(0, 0))
    if clock is not None:
        h, mi, mer = clock
        if not mer and pod in ("afternoon", "evening", "tonight", "night") and h < 12:
            mer = "pm"
        elif not mer and pod == "morning":
            mer = "am"
        target = _apply_clock(base, h, mi, mer, now, day_given)
        if target is None:
            return None, text
        ambiguous = not mer and 1 <= h <= 11
    else:
        h, mi = PART_OF_DAY.get(pod or "", DEFAULT_DAY_TIME)
        target = base.replace(hour=h, minute=mi)
        has_time = pod is not None
        if not day_given and target <= now:
            target += dt.timedelta(days=1)

    if repeat:
        target = _next_repeat(target, repeat, now)
    expr = " ".join(t[a:b].strip() for a, b in sorted(spans))
    return When(target, has_time, repeat=repeat, text=expr, ambiguous=ambiguous), _cut(text, t, spans)


def _next_repeat(target: dt.datetime, repeat: str, now: dt.datetime) -> dt.datetime:
    cand = target
    if cand <= now:
        cand = cand.replace(year=now.year, month=now.month, day=now.day)
    for _ in range(9):
        if cand > now and repeat_matches(cand, repeat):
            return cand
        cand += dt.timedelta(days=1)
    return cand


def repeat_matches(d: dt.datetime, repeat: str) -> bool:
    if repeat == "daily":
        return True
    if repeat == "weekdays":
        return d.weekday() < 5
    if repeat == "weekends":
        return d.weekday() >= 5
    if repeat in WEEKDAYS:
        return d.weekday() == WEEKDAYS.index(repeat)
    return True


def next_occurrence(prev: dt.datetime, repeat: str) -> dt.datetime:
    cand = prev + dt.timedelta(days=1)
    for _ in range(8):
        if repeat_matches(cand, repeat):
            return cand
        cand += dt.timedelta(days=1)
    return cand


def _weekday_name(s: str) -> str:
    s = s.lower()[:3]
    return next(w for w in WEEKDAYS if w.startswith(s))


def _month_num(s: str) -> int:
    s = s.lower()[:3]
    return next(i + 1 for i, mo in enumerate(MONTHS) if mo.startswith(s))


def _cut(original: str, padded: str, spans) -> str:
    """Remove matched spans from the normalised text, return tidy leftover (original casing)."""
    cased = " " + re.sub(r"\s+", " ", original.strip()) + " "
    if len(cased) == len(padded):
        padded = cased
    out, last = [], 0
    for a, b in sorted(spans):
        out.append(padded[last:a])
        last = max(last, b)
    out.append(padded[last:])
    s = re.sub(r"\s+", " ", " ".join(out)).strip(" ,.")
    s = re.sub(r"\b(?:at|on|for|by|in)$", "", s).strip(" ,.")
    return s


def fmt_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    parts = []
    for name, size in (("hour", 3600), ("minute", 60), ("second", 1)):
        n, seconds = divmod(seconds, size)
        if n:
            parts.append(f"{n} {name}{'s' if n != 1 else ''}")
    return " and ".join(parts[:2]) if parts else "0 seconds"
