#!/usr/bin/python3
"""Zero-popup GNOME Wayland screen capture via persistent xdg-desktop-portal ScreenCast + PipeWire.

Usage (runs under /usr/bin/python3 which provides gi.repository.Gio/GLib):
    screencast_capture.py /tmp/delilah_screen.png [--silent-only]

First run (without --silent-only) asks GNOME once to select a monitor and saves
the persistent `restore_token` to ~/.config/delilah/screencast_token (mode 0600).
Every subsequent run reuses that token silently with zero GNOME popup, grabs one
frame via GStreamer `pipewiresrc`, and immediately closes the portal session.
"""
import paths
import os
from pathlib import Path
import subprocess
import sys
import uuid

import gi
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

TOKEN_PATH = paths.config("screencast_token")
PORTAL_BUS = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
SC_IFACE = "org.freedesktop.portal.ScreenCast"
REQ_IFACE = "org.freedesktop.portal.Request"
SESS_IFACE = "org.freedesktop.portal.Session"


def _load_token() -> str:
    try:
        return TOKEN_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _save_token(tok: str):
    if not tok:
        return
    TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_PATH.write_text(tok + "\n", encoding="utf-8")
    try:
        os.chmod(TOKEN_PATH, 0o600)
    except OSError:
        pass


def _portal_call(bus, sender: str, method: str, params_variant, timeout_ms: int = 12000):
    loop = GLib.MainLoop()
    tok = "delilah_" + uuid.uuid4().hex[:10]
    req_path = f"/org/freedesktop/portal/desktop/request/{sender}/{tok}"
    state = {"done": False, "code": -1, "results": {}}

    def on_resp(_conn, _s, _p, _i, _sig, params, *_):
        code, res = params.unpack()
        state.update(done=True, code=int(code), results=res or {})
        loop.quit()

    sub = bus.signal_subscribe(
        PORTAL_BUS, REQ_IFACE, "Response", req_path, None,
        Gio.DBusSignalFlags.NO_MATCH_RULE, on_resp,
    )
    # Inject handle_token into the options dict (last element of params tuple)
    args = list(params_variant.unpack())
    opts = dict(args[-1])
    opts["handle_token"] = GLib.Variant("s", tok)
    args[-1] = opts
    sig = params_variant.get_type_string()
    bus.call_sync(
        PORTAL_BUS, PORTAL_PATH, SC_IFACE, method,
        GLib.Variant(sig, tuple(args)),
        GLib.VariantType("(o)"), Gio.DBusCallFlags.NONE, 5000, None,
    )

    def _timeout():
        if not state["done"]:
            try:
                bus.call_sync(PORTAL_BUS, req_path, REQ_IFACE, "Close", None, None,
                              Gio.DBusCallFlags.NONE, 1500, None)
            except Exception:
                pass
        loop.quit()
        return False

    GLib.timeout_add(timeout_ms, _timeout)
    loop.run()
    bus.signal_unsubscribe(sub)
    return state["code"], state["results"]


def _grab_pipewire_frame(node_id: int, out_path: str) -> bool:
    cmd = [
        "gst-launch-1.0", "-q",
        "pipewiresrc", f"path={int(node_id)}", "num-buffers=1", "do-timestamp=true",
        "!", "videoconvert",
        "!", "pngenc", "snapshot=true",
        "!", "filesink", f"location={out_path}",
    ]
    try:
        r = subprocess.run(cmd, timeout=5.0, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return r.returncode == 0 and Path(out_path).is_file() and Path(out_path).stat().st_size > 100
    except Exception:
        return False


def main():
    import paths
    default_out = paths.cache("snaps", "delilah_screen.png")
    default_out.parent.mkdir(parents=True, exist_ok=True)
    out_path = sys.argv[1] if len(sys.argv) > 1 else str(default_out)
    silent_only = "--silent-only" in sys.argv[2:]
    saved_tok = _load_token()
    if silent_only and not saved_tok:
        sys.exit(2)

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    sender = bus.get_unique_name().lstrip(":").replace(".", "_")
    sess_handle = ""
    ok = False
    try:
        code, res = _portal_call(
            bus, sender, "CreateSession",
            GLib.Variant("(a{sv})", ({
                "session_handle_token": GLib.Variant("s", "delilah_sc_" + uuid.uuid4().hex[:8]),
            },)),
            timeout_ms=5000,
        )
        if code != 0 or "session_handle" not in res:
            sys.exit(1)
        sess_handle = res["session_handle"]

        sel_opts = {
            "types": GLib.Variant("u", 1),          # 1 = MONITOR
            "multiple": GLib.Variant("b", False),
            "cursor_mode": GLib.Variant("u", 2),    # 2 = EMBEDDED
            "persist_mode": GLib.Variant("u", 2),   # 2 = persist until explicitly revoked
        }
        if saved_tok:
            sel_opts["restore_token"] = GLib.Variant("s", saved_tok)

        code, _ = _portal_call(
            bus, sender, "SelectSources",
            GLib.Variant("(oa{sv})", (sess_handle, sel_opts)),
            timeout_ms=5000,
        )
        if code != 0:
            sys.exit(1)

        code, res = _portal_call(
            bus, sender, "Start",
            GLib.Variant("(osa{sv})", (sess_handle, "", {})),
            timeout_ms=4000 if saved_tok else 18000,
        )
        if code != 0:
            # Stale/revoked token -> clear it so next explicit capture can re-authorize cleanly
            if saved_tok and TOKEN_PATH.exists():
                TOKEN_PATH.unlink(missing_ok=True)
            sys.exit(1)

        new_tok = res.get("restore_token")
        if new_tok:
            _save_token(str(new_tok))

        streams = res.get("streams") or []
        if not streams:
            sys.exit(1)
        node_id = int(streams[0][0])
        ok = _grab_pipewire_frame(node_id, out_path)
    finally:
        if sess_handle:
            try:
                bus.call_sync(PORTAL_BUS, sess_handle, SESS_IFACE, "Close", None, None,
                              Gio.DBusCallFlags.NONE, 1500, None)
            except Exception:
                pass
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()

