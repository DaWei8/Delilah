"""Delilah Hub: Devices. Everything connected to Delilah or this laptop, in one place: your iPhone over
Bluetooth, the phones and Siri shortcuts that use the Wi-Fi link, an iPhone on a cable, and the laptop's
other Bluetooth devices (earbuds, speakers, keyboards) with their battery where they report it."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QFileDialog, QHBoxLayout, QWidget

import store
import ui_kit as ui
from ui_kit import C, text
from hub_pages import kit
from hub_pages.common import Page, run_bg

_ICONS = {"audio-headset": "headphones", "audio-headphones": "headphones", "audio-card": "speaker",
          "phone": "phone", "computer": "laptop", "input-keyboard": "keyboard", "input-mouse": "mouse",
          "input-gaming": "game", "video-display": "tv", "multimedia-player": "tv"}


def _ago(t: float) -> str:
    s = time.time() - t
    if s < 90:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)} min ago"
    if s < 86400:
        return f"{int(s // 3600)} h ago"
    lt = time.localtime(t)
    return f"{lt.tm_mday} {time.strftime('%b', lt)}"


def _size(n: float) -> str:
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.0f} {u}" if u in ("B", "KB") else f"{n:.1f} {u}"
        n /= 1024
    return ""


def _bt_devices() -> list[dict]:
    """Paired Bluetooth devices from BlueZ: name, kind, connected, battery."""
    if not shutil.which("bluetoothctl"):
        return []
    try:
        out = subprocess.run(["bluetoothctl", "devices", "Paired"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return []
    devs = []
    for line in out.splitlines():
        m = re.match(r"Device ([0-9A-F:]{17}) (.+)", line.strip())
        if not m:
            continue
        mac, name = m.groups()
        try:
            info = subprocess.run(["bluetoothctl", "info", mac], capture_output=True, text=True, timeout=4).stdout
        except Exception:
            info = ""
        get = lambda k: (re.search(rf"^\s*{k}: (.+)$", info, re.M) or [None, ""])[1].strip()
        bat = re.search(r"Battery Percentage: 0x[0-9a-f]+ \((\d+)\)", info)
        devs.append({"mac": mac, "name": get("Alias") or name, "icon": get("Icon"),
                     "connected": get("Connected") == "yes", "battery": int(bat.group(1)) if bat else None})
    return sorted(devs, key=lambda d: (not d["connected"], d["name"].lower()))


def _usb_iphone() -> list[dict]:
    """An iPhone plugged in by cable (Apple's USB tools), with its name and battery."""
    if not shutil.which("idevice_id"):
        return []
    try:
        ids = subprocess.run(["idevice_id", "-l"], capture_output=True, text=True, timeout=4).stdout.split()
    except Exception:
        return []
    out = []
    for udid in ids:
        name, bat = "iPhone", None
        try:
            name = subprocess.run(["ideviceinfo", "-u", udid, "-k", "DeviceName"], capture_output=True, text=True,
                                  timeout=4).stdout.strip() or name
            b = subprocess.run(["ideviceinfo", "-u", udid, "-q", "com.apple.mobile.battery", "-k",
                                "BatteryCurrentCapacity"], capture_output=True, text=True, timeout=4).stdout.strip()
            bat = int(b) if b.isdigit() else None
        except Exception:
            pass
        out.append({"name": name, "battery": bat})
    return out


def _gather() -> dict:
    import phone_link
    try:
        bt_state = json.loads(store.get_setting("iphone_bt_state", "") or "{}")
    except Exception:
        bt_state = {}
    if bt_state and time.time() - bt_state.get("at", 0) > 15:
        bt_state = {}
    return {"iphone_on": store.get_setting("iphone_bt", "") == "1", "iphone": bt_state,
            "clients": phone_link.clients(), "phone": phone_link.phone_state(),
            "passes": phone_link.devices(), "outbox": phone_link.outbox(),
            "bt": _bt_devices(), "usb": _usb_iphone()}


class DevicesPage(Page):
    title = "Devices"
    subtitle = "What's connected to Delilah and to this laptop."

    def __init__(self):
        super().__init__()
        self.actions.addWidget(ui.button("Set up your iPhone", "primary", self._open_iphone_settings, ico="phone"))
        g = ui.FlowGrid(min_col=170, spacing=12)
        self.k_phone = ui.GradientHeroCard("Your iPhone", "—", "", 0.0, "sky", "phone", compact=True)
        self.k_wifi = ui.GradientHeroCard("On Wi-Fi", "0", "phones using the link", 0.0, "violet", "wifi", compact=True)
        self.k_bt = ui.GradientHeroCard("Bluetooth", "0", "connected now", 0.0, "emerald", "bluetooth", compact=True)
        for c in (self.k_phone, self.k_wifi, self.k_bt):
            g.add(c)
        self.body.addWidget(g)

        box, v, self.n_phone = kit.panel("Your iPhone")
        self.l_phone = kit.ItemList(col_w=150, clickable=False)
        self.l_phone.action.connect(self._phone_action)
        v.addWidget(self.l_phone)
        self.e_phone = text("", "small", wrap=True)
        v.addWidget(self.e_phone)
        self.body.addWidget(box)

        self.cut_btn = ui.button("Cut off all phones", "", self._cut_off, ico="block")
        box, v, self.n_wifi = kit.panel("Phones on Wi-Fi", self.cut_btn)
        self.l_wifi = kit.ItemList(col_w=150, clickable=False)
        self.l_wifi.action.connect(self._wifi_action)
        v.addWidget(self.l_wifi)
        self.e_wifi = text("", "small", wrap=True)
        v.addWidget(self.e_wifi)
        self.body.addWidget(box)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(ui.button("Send files", "primary", self._send_files, ico="send"))
        bar.addWidget(ui.button("Send clipboard", "", self._send_clip, ico="copy"))
        bar.addWidget(ui.button("Open received", "", self._open_inbox, ico="folder"))
        bar.addStretch(1)
        barw = QWidget()
        barw.setLayout(bar)
        box, v, self.n_files = kit.panel("Shared with your phone")
        v.addWidget(barw)
        self.l_files = kit.ItemList(col_w=150, clickable=False)
        self.l_files.action.connect(self._file_action)
        v.addWidget(self.l_files)
        self.e_files = text("", "small", wrap=True)
        v.addWidget(self.e_files)
        self.body.addWidget(box)

        box, v, self.n_bt = kit.panel("Bluetooth devices")
        self.l_bt = kit.ItemList(col_w=150, clickable=False)
        self.l_bt.action.connect(self._bt_action)
        v.addWidget(self.l_bt)
        self.e_bt = text("", "small", wrap=True)
        v.addWidget(self.e_bt)
        self.body.addWidget(box)
        self.body.addStretch(1)

        self._busy = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(5000)

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()

    def refresh(self):
        if self._busy or not self.isVisible():
            return
        self._busy = True
        run_bg(_gather, self._show)

    # ------------------------------------------------------------------ drawing
    def _show(self, d: dict):
        self._busy = False
        if not isinstance(d, dict):
            return
        st, on = d["iphone"], d["iphone_on"]
        # your iPhone: Bluetooth link, cable, what it last told Delilah
        rows = []
        if on and st.get("connected"):
            rows.append({"title": st.get("phone") or "iPhone", "icon": "bluetooth", "color": "good",
                         "sub": f"Notifications and calls · connected since "
                                f"{time.strftime('%H:%M', time.localtime(st.get('since') or time.time()))}",
                         "pill": ("Connected", "good")})
        elif on:
            rows.append({"title": "iPhone over Bluetooth", "icon": "bluetooth", "color": "warn",
                         "sub": "Waiting for the phone. It reconnects by itself when it's nearby with Bluetooth on."
                         if st else "Starting… (Delilah switches it on within a few seconds)",
                         "pill": ("Waiting", "warn"), "actions": [("link", "Pair again", "pair")]})
        else:
            rows.append({"title": "iPhone over Bluetooth", "icon": "bluetooth", "color": "dim",
                         "sub": "Off. Switch it on to get the phone's notifications and calls.",
                         "pill": ("Off", "dim"), "actions": [("settings", "Set up", "setup")]})
        for u in d["usb"]:
            rows.append({"title": u["name"], "icon": "usb", "color": "accent",
                         "sub": "Plugged in by cable", "right": f"{u['battery']}%" if u["battery"] is not None else "",
                         "pill": ("Cable", "accent")})
        ph = d["phone"]
        if ph.get("at"):
            b = ph.get("battery")
            try:
                b = f"{round(float(b) * 100) if float(b) <= 1 else round(float(b))}%"
            except (TypeError, ValueError):
                b = ""
            rows.append({"title": "Last check-in from the phone", "icon": "phone", "color": "sky",
                         "sub": " · ".join(x for x in (f"battery {b}" if b else "",
                                                      f"at {ph['place']}" if ph.get("place") else "") if x)
                         or "Checked in", "right": _ago(ph["at"])})
        self.l_phone.set_rows(rows)
        self.n_phone.setText("Connected" if (on and st.get("connected")) or d["usb"] else "")
        self.e_phone.setVisible(False)
        self.k_phone.set_data("Connected" if (on and st.get("connected")) else ("Cable" if d["usb"] else
                              ("Waiting" if on else "Off")), "Bluetooth" if on else "Not set up")

        # Wi-Fi link
        cl = [c for c in d["clients"] if not c.get("device")]      # Siri shortcuts and older key-only pages
        ps = d["passes"]
        now = time.time()
        recent = [c for c in cl + ps if now - c.get("last", 0) < 7 * 86400]
        rows = [{"title": p.get("name") or "iPhone", "icon": "phone",
                 "color": "good" if now - p.get("last", 0) < 600 else "dim",
                 "sub": f"Signed in · {p.get('ip', '')} · {p.get('count', 0)} request"
                        f"{'s' if p.get('count', 0) != 1 else ''} · added {_ago(p.get('created', now))}",
                 "right": _ago(p["last"]) if p.get("last") else "",
                 "pill": ("Active", "good") if now - p.get("last", 0) < 600 else None,
                 "actions": [("edit", "Rename", "rename"), ("block", "Sign out", "forget")], "data": p}
                for p in ps]
        self.l_wifi.set_rows(rows + [{"title": c["kind"], "icon": "wifi",
                               "color": "good" if time.time() - c["last"] < 600 else "dim",
                               "sub": f"{c['ip']} · {c.get('count', 0)} request{'s' if c.get('count', 0) != 1 else ''}"
                                      f" · first seen {_ago(c['first'])}",
                               "right": _ago(c["last"]),
                               "pill": ("Active", "good") if time.time() - c["last"] < 600 else None} for c in cl])
        cl = cl + ps
        self.e_wifi.setText("" if cl else "No phone has used the Wi-Fi link yet. Scan the code in Settings → Your "
                                          "iPhone to connect one.")
        self.e_wifi.setVisible(not cl)
        self.cut_btn.setEnabled(bool(cl))
        self.n_wifi.setText(f"{len(recent)} this week" if cl else "")
        self.k_wifi.set_data(str(len([c for c in cl if time.time() - c["last"] < 86400])), "used the link today")

        # shared files
        ob = d["outbox"]
        self.l_files.set_rows([{"title": (i.get("text") or i["name"])[:90].replace("\n", " ") if i["kind"] == "text"
                                else i["name"], "icon": "copy" if i["kind"] == "text" else "file",
                                "color": "good" if i.get("got") else "accent",
                                "sub": ("Text" if i["kind"] == "text" else _size(i.get("size", 0)))
                                       + f" · sent {_ago(i.get('at', now))}"
                                       + (f" · saved on the phone {_ago(i['got'])}" if i.get("got") else ""),
                                "pill": ("On phone", "good") if i.get("got") else ("Waiting", "accent"),
                                "actions": [("close", "Remove", "remove")], "data": i} for i in ob[:20]])
        self.e_files.setText("" if ob else "Nothing waiting for the phone. Send files or your clipboard, then open "
                                           "Files in the Delilah app on the iPhone. Files from the phone land in "
                                           "Downloads › From iPhone.")
        self.e_files.setVisible(not ob)
        self.n_files.setText(f"{len(ob)} waiting" if ob else "")

        # Bluetooth devices
        bt = d["bt"]
        self.l_bt.set_rows([{"title": b["name"], "icon": _ICONS.get(b["icon"], "bluetooth"),
                             "color": "good" if b["connected"] else "dim",
                             "sub": ("Connected" if b["connected"] else "Paired, not connected")
                                    + (f" · battery {b['battery']}%" if b["battery"] is not None else ""),
                             "right": b["mac"][-8:],
                             "pill": ("Connected", "good") if b["connected"] else None,
                             "actions": [("close", "Disconnect", "disconnect")] if b["connected"]
                             else [("link", "Connect", "connect")], "data": b} for b in bt])
        self.e_bt.setText("" if bt else "No Bluetooth devices are paired with this laptop, or Bluetooth is off.")
        self.e_bt.setVisible(not bt)
        n_on = sum(b["connected"] for b in bt)
        self.n_bt.setText(f"{n_on} connected · {len(bt)} paired" if bt else "")
        self.k_bt.set_data(str(n_on), f"connected now · {len(bt)} paired")

    # ------------------------------------------------------------------ actions
    def _open_iphone_settings(self):
        win = self.window()
        if hasattr(win, "show_page"):
            win.show_page("settings")
            pg = getattr(win, "pages", {}).get("settings")
            if pg is not None:
                pg.tabs.select("phone")
                pg._show_tab()

    def _phone_action(self, key: str, _data):
        if key == "setup":
            return self._open_iphone_settings()
        if key == "pair":
            store.set_setting("iphone_pair_until", str(time.time() + 180))
            self._open_iphone_settings()

    def _bt_action(self, key: str, dev):
        if not isinstance(dev, dict):
            return
        verb = "connect" if key == "connect" else "disconnect"
        self.toast(f"{'Connecting to' if verb == 'connect' else 'Disconnecting'} {dev['name']}…")

        def work():
            r = subprocess.run(["bluetoothctl", verb, dev["mac"]], capture_output=True, text=True, timeout=20)
            return "successful" in r.stdout.lower()
        run_bg(work, lambda ok: (self.toast(f"{dev['name']} {'connected' if verb == 'connect' else 'disconnected'}"
                                            if ok else f"Couldn't {verb} {dev['name']}. Is it on and nearby?"),
                                 self.refresh()))

    def _wifi_action(self, key: str, p):
        import phone_link
        if not isinstance(p, dict):
            return
        if key == "rename":
            sh = ui.Sheet(self, "Rename this phone", ico="edit", confirm="Save")
            sh.add_text("name", "Name", "e.g. David's iPhone", p.get("name") or "")
            r = sh.ask()
            if r and str(r.get("name", "")).strip():
                phone_link.rename(p["id"], str(r["name"]))
        elif key == "forget":
            d = ui.Sheet(self, f"Sign out {p.get('name') or 'this phone'}?",
                         "It stops reaching Delilah until you scan the code in Settings → Your iPhone again. "
                         "Other phones stay signed in.", ico="block", confirm="Sign out", danger=True)
            if d.ask() is None:
                return
            phone_link.forget(p["id"])
            self.toast("Signed out.")
        self.refresh()

    def _send_files(self):
        import phone_link
        files, _ = QFileDialog.getOpenFileNames(self, "Send to your iPhone", str(Path.home()))
        if not files:
            return
        n = phone_link.send_files(files)
        self.toast(f"{n} file{'s' if n != 1 else ''} ready. Open Files in the Delilah app on the phone." if n
                   else "Nothing to send.")
        self.refresh()

    def _send_clip(self):
        import phone_link
        from clipboard import read_clipboard
        t = read_clipboard(20000)
        if phone_link.send_text(t):
            self.toast("Clipboard sent. Copy it from Files in the Delilah app on the phone.")
        else:
            self.toast("The clipboard has no text.")
        self.refresh()

    def _open_inbox(self):
        import phone_link
        subprocess.Popen(["xdg-open", str(phone_link.inbox_dir())], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)

    def _file_action(self, key: str, item):
        import phone_link
        if key == "remove" and isinstance(item, dict):
            phone_link.remove_item(item["id"])
            self.refresh()

    def _cut_off(self):
        import phone_link
        d = ui.Sheet(self, "Cut off all phones?",
                     "Delilah makes a new phone key. Every phone and Siri shortcut using the Wi-Fi link stops working "
                     "until you scan the new code in Settings → Your iPhone.", ico="block", confirm="Cut off",
                     danger=True)
        if d.ask() is None:
            return
        phone_link.new_key()
        self.toast("Done. Scan the new code on the phones you want back.")
        self.refresh()
