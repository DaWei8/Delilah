#!/usr/bin/python3
"""GNOME Calendar (Evolution Data Server) bridge. Runs under the *system* Python, which has
PyGObject; the ECal typelibs ship in vendor/gi so no sudo install is needed.

    calendar_bridge.py add  '{"title":..., "start": epoch, "end": epoch, "location": "", "calendar": ""}'
    calendar_bridge.py list '{"start": epoch, "end": epoch}'
    calendar_bridge.py delete '{"uid": "...", "calendar": "..."}'
    calendar_bridge.py move '{"uid": "...", "calendar": "...", "start": epoch, "end": epoch, "all_day": false}'
    calendar_bridge.py calendars
Prints one JSON object to stdout: {"ok": true, ...} or {"ok": false, "error": "..."}.
"""
import datetime as dt
import json
import os
import sys
from pathlib import Path

VENDOR = Path(__file__).resolve().parent / "vendor" / "gi"
os.environ["GI_TYPELIB_PATH"] = f"{VENDOR}:{os.environ.get('GI_TYPELIB_PATH', '')}".rstrip(":")

import gi  # noqa: E402

gi.require_version("ECal", "2.0")
gi.require_version("EDataServer", "1.2")
gi.require_version("ICalGLib", "3.0")
from gi.repository import ECal, EDataServer, ICalGLib  # noqa: E402

TIMEOUT = 10


def _registry():
    return EDataServer.SourceRegistry.new_sync(None)


def _calendars(reg):
    return [s for s in reg.list_sources(EDataServer.SOURCE_EXTENSION_CALENDAR) if s.get_enabled()]


def _account(reg, src) -> tuple[str, str]:
    """(provider, account) of the online account a calendar belongs to, or ("local", "")."""
    uid = src.get_parent()
    for _ in range(4):
        if not uid:
            break
        ps = reg.ref_source(uid)
        if ps is None:
            break
        if ps.has_extension(EDataServer.SOURCE_EXTENSION_COLLECTION):
            ext = ps.get_extension(EDataServer.SOURCE_EXTENSION_COLLECTION)
            backend = (ext.get_backend_name() or "").lower()
            ident = ext.get_identity() or ps.get_display_name() or ""
            return ("google" if "google" in backend else backend or "online"), ident
        uid = ps.get_parent()
    return "local", ""


def _google_primary(reg):
    """The Google account's main calendar (named after the address), else its first calendar."""
    first = None
    for s in _calendars(reg):
        prov, acct = _account(reg, s)
        if prov != "google":
            continue
        if acct and s.get_display_name().lower() == acct.lower():
            return s
        first = first or s
    return first


def _pick(reg, name: str = "", prefer: str = ""):
    if name:
        for s in _calendars(reg):
            if s.get_display_name().lower() == name.lower() or s.get_uid() == name:
                return s
    if prefer == "google":
        g = _google_primary(reg)
        if g is not None:
            return g
    return reg.ref_default_calendar()


def _connect(source):
    return ECal.Client.connect_sync(source, ECal.ClientSourceType.EVENTS, TIMEOUT, None)


def _ical_time(epoch: float, all_day=False):
    d = dt.datetime.fromtimestamp(epoch)
    if all_day:
        t = ICalGLib.Time.new_null_time()
        t.set_date(d.year, d.month, d.day)
        return t
    t = ICalGLib.Time.new_null_time()
    t.set_date(d.year, d.month, d.day)
    t.set_time(d.hour, d.minute, d.second)
    t.set_timezone(None)  # floating local time, shown as-is in the user's timezone
    return t


def add(args):
    reg = _registry()
    src = _pick(reg, args.get("calendar", ""), args.get("prefer", ""))
    client = _connect(src)
    comp = ICalGLib.Component.new_vevent()
    comp.set_summary(args["title"])
    all_day = bool(args.get("all_day"))
    comp.set_dtstart(_ical_time(args["start"], all_day))
    comp.set_dtend(_ical_time(args["end"], all_day))
    if args.get("location"):
        comp.set_location(args["location"])
    if args.get("description"):
        comp.set_description(args["description"])
    if args.get("alarm_min"):
        alarm = ECal.ComponentAlarm.new()
        alarm.set_action(ECal.ComponentAlarmAction.DISPLAY)
        trig = ECal.ComponentAlarmTrigger.new_relative(
            ECal.ComponentAlarmTriggerKind.RELATIVE_START,
            ICalGLib.Duration.new_from_int(-60 * int(args["alarm_min"])))
        alarm.set_trigger(trig)
        ecomp = ECal.Component.new_from_icalcomponent(comp)
        ecomp.add_alarm(alarm)
        comp = ecomp.get_icalcomponent()
    ok, uid = client.create_object_sync(comp, ECal.OperationFlags.NONE, None)
    return {"ok": bool(ok), "uid": uid, "calendar": src.get_display_name()}


def _time_epoch(t):
    if t.is_date():
        return dt.datetime(t.get_year(), t.get_month(), t.get_day()).timestamp()
    if t.get_timezone():
        return t.as_timet_with_zone(t.get_timezone())
    return dt.datetime(t.get_year(), t.get_month(), t.get_day(), t.get_hour(), t.get_minute(),
                       t.get_second()).timestamp()


def _comp_to_dict(c, cal_name):
    s, e = c.get_dtstart(), c.get_dtend()

    def epoch(t):
        if t is None or t.is_null_time():
            return None
        if t.is_date():
            return dt.datetime(t.get_year(), t.get_month(), t.get_day()).timestamp()
        return t.as_timet_with_zone(t.get_timezone()) if t.get_timezone() else \
            dt.datetime(t.get_year(), t.get_month(), t.get_day(), t.get_hour(),
                        t.get_minute(), t.get_second()).timestamp()

    return {"uid": c.get_uid(), "title": c.get_summary() or "(no title)",
            "start": epoch(s), "end": epoch(e), "all_day": bool(s and s.is_date()),
            "location": c.get_location() or "", "calendar": cal_name}


def _resolve_tz(client, tzid):
    """Timezone for a TZID in a repeating event: the calendar's own definition, else libical's."""
    if not tzid:
        return None
    try:
        ok, tz = client.get_timezone_sync(tzid, None)
        if tz is not None:
            return tz
    except Exception:
        pass
    try:
        return ICalGLib.Timezone.get_builtin_timezone(tzid) or ICalGLib.Timezone.get_builtin_timezone_from_tzid(tzid)
    except Exception:
        return None


def _overridden(client, uid: str) -> tuple[set, list]:
    """A series' occurrences that were edited one by one: (their original start times, their components).
    The time-range query returns only the series itself, so these are fetched here."""
    try:
        ok, objs = client.get_objects_for_uid_sync(uid, None)
    except Exception:
        return set(), []
    out, comps = set(), []
    for o in objs or []:
        ic = o.get_icalcomponent()
        if ic.get_first_property(ICalGLib.PropertyKind.RECURRENCEID_PROPERTY):
            t = ic.get_recurrenceid()
            if t is not None and not t.is_null_time():
                out.add(int(_time_epoch(t)))
                comps.append(ic)
    return out, comps


def list_events(args):
    start, end = float(args["start"]), float(args["end"])
    fmt = "%Y%m%dT%H%M%SZ"
    q = (f'(occur-in-time-range? (make-time "{dt.datetime.fromtimestamp(start, dt.timezone.utc).strftime(fmt)}") '
         f'(make-time "{dt.datetime.fromtimestamp(end, dt.timezone.utc).strftime(fmt)}"))')
    reg = _registry()
    out = []
    for src in _calendars(reg):
        try:
            client = _connect(src)
            ok, comps = client.get_object_list_as_comps_sync(q, None)
        except Exception:
            continue
        try:
            ro = bool(client.is_readonly())
        except Exception:
            ro = False
        for ec in comps or []:
            c = ec.get_icalcomponent()
            st = c.get_first_property(ICalGLib.PropertyKind.STATUS_PROPERTY)
            if st is not None and "CANCELLED" in st.as_ical_string().upper():
                continue                     # a deleted event, or one cancelled occurrence of a series
            d = _comp_to_dict(c, src.get_display_name())
            d["readonly"] = ro
            # recurring events: expand into this window
            if c.get_first_property(ICalGLib.PropertyKind.RRULE_PROPERTY):
                occ = []
                moved, edited = _overridden(client, c.get_uid())
                for ic in edited:                # each edited occurrence, wherever it now sits
                    sp = ic.get_first_property(ICalGLib.PropertyKind.STATUS_PROPERTY)
                    if sp is not None and "CANCELLED" in sp.as_ical_string().upper():
                        continue
                    de = _comp_to_dict(ic, src.get_display_name())
                    de.update(recurring=True, readonly=ro, rid=_time_epoch(ic.get_recurrenceid()))
                    if de["start"] is not None:
                        out.append(de)

                def cb(icomp, istart, iend, *_):
                    dd = _comp_to_dict(icomp, src.get_display_name())
                    dd["start"] = istart.as_timet_with_zone(istart.get_timezone()) if istart.get_timezone() \
                        else dt.datetime(istart.get_year(), istart.get_month(), istart.get_day(),
                                         istart.get_hour(), istart.get_minute()).timestamp()
                    dd["end"] = dd["start"] + ((d["end"] or d["start"]) - d["start"])
                    dd["recurring"] = True
                    dd["readonly"] = ro
                    dd["rid"] = dd["start"]         # which occurrence: its original start
                    # an occurrence changed on its own (moved, renamed, cancelled) is its own entry
                    if int(dd["start"]) not in moved:
                        occ.append(dd)
                    return True
                try:
                    # (comp, start, end, callback, callback_data, tz_resolver, tz_resolver_data,
                    #  default_zone, cancellable): wrong order here silently dropped every repeating event
                    ECal.recur_generate_instances_sync(
                        c, _ical_time(start), _ical_time(end), cb, None,
                        lambda tzid, *_, cl=client: _resolve_tz(cl, tzid), None,
                        ICalGLib.Timezone.get_utc_timezone(), None)
                    out.extend(occ)
                    continue
                except Exception as e:
                    print(f"[calendar] couldn't expand repeating event {d['title']!r}: {e}", file=sys.stderr)
            if c.get_first_property(ICalGLib.PropertyKind.RECURRENCEID_PROPERTY):
                d["recurring"] = True            # one edited occurrence of a series
                try:
                    d["rid"] = _time_epoch(c.get_recurrenceid())
                except Exception:
                    pass
            if d["start"] is not None:
                out.append(d)
    out = [e for e in out if e["start"] is not None and e["start"] < end and (e["end"] or e["start"]) >= start]
    seen, uniq = set(), []                       # an edited occurrence may come back from the query too
    for e in out:
        k = (e["uid"], e["calendar"], int(e["start"]), int(e.get("rid") or 0))
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    out = uniq
    out.sort(key=lambda e: e["start"])
    return {"ok": True, "events": out}


def delete(args):
    reg = _registry()
    for src in _calendars(reg):
        if args.get("calendar") and src.get_display_name() != args["calendar"]:
            continue
        try:
            client = _connect(src)
            client.remove_object_sync(args["uid"], None, ECal.ObjModType.ALL, ECal.OperationFlags.NONE, None)
            return {"ok": True}
        except Exception:
            continue
    return {"ok": False, "error": "event not found"}


def move(args):
    """New start and end for one event, keeping its title, length and alarms. For a repeating event, give
    "rid" (the occurrence's original start, from list): only that occurrence moves, the way Google and GNOME
    Calendar do "this event only"."""
    reg = _registry()
    rid = args.get("rid")
    all_day = bool(args.get("all_day"))
    new_s, new_e = _ical_time(float(args["start"]), all_day), _ical_time(float(args["end"]), all_day)
    for src in _calendars(reg):
        if args.get("calendar") and src.get_display_name() != args["calendar"]:
            continue
        try:
            client = _connect(src)
            ok, objs = client.get_objects_for_uid_sync(args["uid"], None)
        except Exception:
            continue
        comps = [o.get_icalcomponent() for o in (objs or [])]
        if not comps:
            continue
        if client.is_readonly():
            return {"ok": False, "error": "readonly"}
        master = next((c for c in comps if not c.get_first_property(ICalGLib.PropertyKind.RECURRENCEID_PROPERTY)), None)
        series = master is not None and master.get_first_property(ICalGLib.PropertyKind.RRULE_PROPERTY) is not None
        if not series and len(comps) == 1:
            comp = comps[0]
            comp.set_dtstart(new_s)
            comp.set_dtend(new_e)
            client.modify_object_sync(comp, ECal.ObjModType.ALL, ECal.OperationFlags.NONE, None)
            return {"ok": True}
        if rid is None:
            return {"ok": False, "error": "repeating"}
        # this occurrence only: change its own copy if it has one, else make one from the series
        inst = None
        for c in comps:
            if c.get_first_property(ICalGLib.PropertyKind.RECURRENCEID_PROPERTY) and \
                    abs(_time_epoch(c.get_recurrenceid()) - float(rid)) < 60:
                inst = c.clone()
                break
        if inst is None:
            if master is None:
                return {"ok": False, "error": "event not found"}
            inst = master.clone()
            for kind in (ICalGLib.PropertyKind.RRULE_PROPERTY, ICalGLib.PropertyKind.RDATE_PROPERTY,
                         ICalGLib.PropertyKind.EXDATE_PROPERTY, ICalGLib.PropertyKind.EXRULE_PROPERTY):
                while (pr := inst.get_first_property(kind)) is not None:
                    inst.remove_property(pr)
            ms = master.get_dtstart()
            tz = ms.get_timezone() if ms is not None else None
            if tz is None and ms is not None:
                prop = master.get_first_property(ICalGLib.PropertyKind.DTSTART_PROPERTY)
                par = prop.get_first_parameter(ICalGLib.ParameterKind.TZID_PARAMETER) if prop else None
                tz = _resolve_tz(client, par.get_tzid() if par else "")
            if ms is not None and ms.is_date():
                rt = _ical_time(float(rid), True)
            elif tz is not None:                 # the occurrence's wall time in the series' own zone, TZID form
                name = (tz.get_location() or tz.get_tzid() or "").split("/freeassociation.sourceforge.net/")[-1]
                try:
                    from zoneinfo import ZoneInfo
                    d = dt.datetime.fromtimestamp(float(rid), ZoneInfo(name))
                except Exception:
                    d = dt.datetime.fromtimestamp(float(rid))
                rt = ICalGLib.Time.new_null_time()
                rt.set_date(d.year, d.month, d.day)
                rt.set_time(d.hour, d.minute, d.second)
                rt.set_timezone(tz)
            else:
                rt = _ical_time(float(rid))
            inst.set_recurrenceid(rt)
            rp = inst.get_first_property(ICalGLib.PropertyKind.RECURRENCEID_PROPERTY)
            if tz is not None and rp is not None and not ms.is_date() and \
                    rp.get_first_parameter(ICalGLib.ParameterKind.TZID_PARAMETER) is None:
                rp.add_parameter(ICalGLib.Parameter.new_tzid(tz.get_tzid()))
        inst.set_dtstart(new_s)
        inst.set_dtend(new_e)
        client.modify_object_sync(inst, ECal.ObjModType.THIS, ECal.OperationFlags.NONE, None)
        return {"ok": True}
    return {"ok": False, "error": "event not found"}


def calendars(args):
    reg = _registry()
    default = reg.ref_default_calendar().get_uid()
    target = _pick(reg, args.get("calendar", ""), args.get("prefer", ""))
    out = []
    for s in _calendars(reg):
        prov, acct = _account(reg, s)
        out.append({"uid": s.get_uid(), "name": s.get_display_name(), "default": s.get_uid() == default,
                    "provider": prov, "account": acct, "write_target": s.get_uid() == target.get_uid()})
    return {"ok": True, "calendars": out}


def accounts(args):
    """Connection summary: is a Google account linked, which calendars it brings, where new events go."""
    res = calendars(args)
    cals = res["calendars"]
    google = [c for c in cals if c["provider"] == "google"]
    target = next((c for c in cals if c["write_target"]), None)
    return {"ok": True, "google": bool(google),
            "accounts": sorted({c["account"] for c in google if c["account"]}),
            "calendars": cals, "write_target": target}


def tasks_list(_):
    reg = _registry()
    out = []
    for src in [s for s in reg.list_sources(EDataServer.SOURCE_EXTENSION_TASK_LIST) if s.get_enabled()]:
        try:
            client = ECal.Client.connect_sync(src, ECal.ClientSourceType.TASKS, TIMEOUT, None)
            ok, comps = client.get_object_list_as_comps_sync("#t", None)
        except Exception:
            continue
        for ec in comps or []:
            c = ec.get_icalcomponent()
            status_prop = c.get_first_property(ICalGLib.PropertyKind.STATUS_PROPERTY)
            status = status_prop.get_value_as_string() if status_prop else ""
            if status.upper() == "COMPLETED":
                continue
            due_prop = c.get_first_property(ICalGLib.PropertyKind.DUE_PROPERTY)
            due_ts = 0.0
            if due_prop:
                t = due_prop.get_due()
                if t and not t.is_null_time():
                    due_ts = t.as_timet_with_zone(t.get_timezone()) if t.get_timezone() else \
                        dt.datetime(t.get_year(), t.get_month(), t.get_day(), t.get_hour(), t.get_minute()).timestamp()
            out.append({
                "uid": c.get_uid() or "",
                "title": c.get_summary() or "(untitled task)",
                "due": due_ts,
                "source": src.get_display_name(),
            })
    out.sort(key=lambda t: (0 if t["due"] > 0 else 1, t["due"]))
    return {"ok": True, "tasks": out}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "calendars"
    payload = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    try:
        res = {"add": add, "list": list_events, "delete": delete, "move": move,
               "calendars": calendars, "accounts": accounts, "tasks_list": tasks_list}[cmd](payload)
    except Exception as e:
        res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    print(json.dumps(res))
