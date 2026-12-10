#!/usr/bin/python3
"""Sanctioned GNOME Wayland interactive screenshot helper via xdg-desktop-portal.

Runs under /usr/bin/python3 (which provides gi.repository.Gio/GLib):
    portal_screenshot.py /tmp/delilah_screen.png
"""
import shutil
import sys
import urllib.parse

import gi
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402


def _try_portal(bus, interactive: bool, out_path: str, timeout_ms: int = 12000) -> tuple[bool, int]:
    loop = GLib.MainLoop()
    token = f"delilah_shot_{'ui' if interactive else 'silent'}"
    sender = bus.get_unique_name().lstrip(":").replace(".", "_")
    req_path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"
    state = {"ok": False, "code": -1, "done": False}

    def on_resp(conn, s, path, iface, sig, params, *_):
        code, vardict = params.unpack()
        state["done"] = True
        state["code"] = int(code)
        if code == 0 and "uri" in vardict:
            src = urllib.parse.unquote(urllib.parse.urlparse(vardict["uri"]).path)
            try:
                shutil.copyfile(src, out_path)
                state["ok"] = True
            except Exception:
                pass
        loop.quit()

    sub_id = bus.signal_subscribe(
        "org.freedesktop.portal.Desktop",
        "org.freedesktop.portal.Request",
        "Response",
        req_path,
        None,
        Gio.DBusSignalFlags.NO_MATCH_RULE,
        on_resp,
    )
    opts = {
        "handle_token": GLib.Variant("s", token),
        "interactive": GLib.Variant("b", interactive),
    }
    if interactive:
        opts["modal"] = GLib.Variant("b", True)
    bus.call_sync(
        "org.freedesktop.portal.Desktop",
        "/org/freedesktop/portal/desktop",
        "org.freedesktop.portal.Screenshot",
        "Screenshot",
        GLib.Variant("(sa{sv})", ("", opts)),
        GLib.VariantType("(o)"),
        Gio.DBusCallFlags.NONE,
        5000,
        None,
    )

    def _on_timeout():
        if not state["done"]:
            try:
                bus.call_sync(
                    "org.freedesktop.portal.Desktop",
                    req_path,
                    "org.freedesktop.portal.Request",
                    "Close",
                    None,
                    None,
                    Gio.DBusCallFlags.NONE,
                    1500,
                    None,
                )
            except Exception:
                pass
        loop.quit()
        return False

    GLib.timeout_add(timeout_ms, _on_timeout)
    loop.run()
    bus.signal_unsubscribe(sub_id)
    return state["ok"], state["code"]


def main():
    import paths
    default_out = paths.cache("snaps", "delilah_screen.png")
    default_out.parent.mkdir(parents=True, exist_ok=True)
    out_path = sys.argv[1] if len(sys.argv) > 1 else str(default_out)
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    # Try silent non-interactive capture first; fall back to interactive only if portal denies it
    ok, _ = _try_portal(bus, interactive=False, out_path=out_path, timeout_ms=3000)
    if not ok:
        ok, _ = _try_portal(bus, interactive=True, out_path=out_path, timeout_ms=12000)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
