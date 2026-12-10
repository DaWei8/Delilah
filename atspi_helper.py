#!/usr/bin/python3
"""Accessibility (AT-SPI) UI element inspector for Delilah screen control.

Runs under system /usr/bin/python3 (which provides gi.repository.Atspi):
    atspi_helper.py list
Prints JSON list of visible named UI elements with screen coordinates.
"""
import json
import sys

import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402

SKIP_APPS = {"gnome-shell", "gsd-color", "gsd-keyboard", "gsd-wacom", "gsd-power",
             "gsd-media-keys", "gsd-xsettings", "ibus-extension-gtk3", "ibus-x11"}
MAX_DEPTH = 7
MAX_PER_APP = 220


def _collect(node, depth, out):
    if depth > MAX_DEPTH or len(out) >= MAX_PER_APP or node is None:
        return
    try:
        states = node.get_state_set()
        if not states.contains(Atspi.StateType.SHOWING):
            return
        name = (node.get_name() or "").strip()
        if name and len(name) <= 100:
            comp = node.get_component_iface()
            if comp:
                ext = comp.get_extents(Atspi.CoordType.SCREEN)
                if ext.width > 4 and ext.height > 4 and ext.x >= 0 and ext.y >= 0:
                    out.append({
                        "name": name,
                        "role": node.get_role_name() or "",
                        "x": ext.x,
                        "y": ext.y,
                        "w": ext.width,
                        "h": ext.height,
                        "cx": ext.x + ext.width // 2,
                        "cy": ext.y + ext.height // 2,
                    })
        count = min(node.get_child_count(), 60)
        for i in range(count):
            _collect(node.get_child_at_index(i), depth + 1, out)
            if len(out) >= MAX_PER_APP:
                break
    except Exception:
        return


def list_elements():
    desktop = Atspi.get_desktop(0)
    items = []
    for i in range(desktop.get_child_count()):
        try:
            app = desktop.get_child_at_index(i)
            if not app:
                continue
            aname = (app.get_name() or "").strip()
            if not aname or aname in SKIP_APPS:
                continue
            app_items = []
            _collect(app, 0, app_items)
            for it in app_items:
                it["app"] = aname
            items.extend(app_items)
        except Exception:
            continue
    return items


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    if cmd == "list":
        print(json.dumps(list_elements()))
