"""Settings → Your iPhone → notifications over Bluetooth. The link itself runs inside Delilah (phone_ble.py);
this card switches it on, opens a pairing window, and shows how it's doing (read from the settings table)."""
from __future__ import annotations

import json
import time

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QHBoxLayout

import store
import ui_kit as ui
from ui_kit import C, text
from hub_pages import kit

PAIR_SECONDS = 180


def _state() -> dict:
    try:
        st = json.loads(store.get_setting("iphone_bt_state", "") or "{}")
    except Exception:
        st = {}
    if st and time.time() - st.get("at", 0) > 15:          # Delilah hasn't reported lately: she isn't running it
        st = {}
    return st


class BluetoothCard:
    def __init__(self, page):
        self.page = page
        self.sw = ui.ToggleSwitch(store.get_setting("iphone_bt", "") == "1")
        self.sw.toggled.connect(self._toggled)
        self.box, v, self.note = kit.panel("Your iPhone's notifications over Bluetooth", self.sw)
        what = text("Delilah pairs with the iPhone the way a smartwatch does. Everything that shows up on the "
                    "phone (WhatsApp, iMessage, calls, apps) reaches her too, and follows your rules: urgent ones "
                    "are read out, focus mode and meetings hold the rest. When a call comes in, say “answer” "
                    "or “decline”.", "body", wrap=True)
        v.addWidget(what)
        self.status = text("", "small", wrap=True)
        self.status.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(self.status)
        row = QHBoxLayout()
        self.pair_btn = ui.button("Pair my iPhone", "primary", self._pair, ico="link")
        row.addWidget(self.pair_btn)
        row.addStretch(1)
        v.addLayout(row)
        self.steps = text("", "body", wrap=True)
        self.steps.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(self.steps)
        fine = text("Stays on this laptop: notifications aren't sent anywhere. Delilah refuses the phone's audio, so "
                    "calls and music stay on the iPhone. To stop it, switch this off and, on the iPhone, tap the ⓘ "
                    "next to Delilah in Bluetooth and choose Forget This Device.", "small", wrap=True)
        fine.setStyleSheet(f"color: {C['dim']};")
        v.addWidget(fine)
        self.timer = QTimer(self.box)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(2000)
        self.refresh()

    def _toggled(self, on: bool):
        store.set_setting("iphone_bt", "1" if on else "")
        if not on:
            store.set_setting("iphone_pair_until", "0")
        self.page.toast("iPhone notifications on" if on else "iPhone notifications off")
        self.refresh()

    def _pair(self):
        if store.get_setting("iphone_bt", "") != "1":
            self.sw.setChecked(True)
            self._toggled(True)
        store.set_setting("iphone_pair_until", str(time.time() + PAIR_SECONDS))
        self.refresh()

    def refresh(self):
        if not self.box.isVisible() and self.timer.isActive() and self.status.text():
            return
        on = store.get_setting("iphone_bt", "") == "1"
        st = _state()
        pairing = on and time.time() < float(store.get_setting("iphone_pair_until", "0") or 0)
        self.pair_btn.setEnabled(on and not pairing and not st.get("connected"))
        self.pair_btn.setVisible(on and not st.get("connected"))
        if not on:
            self.note.setText("Off")
            self.status.setText("")
            self.steps.setText("")
            return
        if not st:
            self.note.setText("Starting…")
            self.status.setText("Waiting for Delilah to switch Bluetooth on (a few seconds). If this stays, "
                                "restart her from the top of this page.")
        elif not st.get("adapter") or st.get("error") == "Bluetooth is off":
            self.note.setText("Bluetooth is off")
            self.status.setText(f"<span style='color:{C['bad']}'>Turn Bluetooth on in the laptop's quick settings "
                                "(top right of the screen).</span>")
        elif st.get("connected"):
            since = time.strftime("%H:%M", time.localtime(st.get("since") or time.time()))
            self.note.setText("Connected")
            self.status.setText(f"<b>Connected to {st.get('phone') or 'your iPhone'}</b> since {since}. "
                                "New notifications on the phone come to Delilah.")
        else:
            self.note.setText("Waiting for the iPhone")
            self.status.setText("Delilah is visible to your iPhone. If you've paired before, the phone reconnects "
                                "by itself when it's nearby with Bluetooth on.")
        if pairing and not st.get("connected"):
            left = int(float(store.get_setting("iphone_pair_until", "0")) - time.time())
            code = f" If the phone shows a code, it's <b>{st['code']}</b>." if st.get("code") else ""
            self.steps.setText(
                f"<b>On your iPhone</b> (pairing is open for {left // 60}:{left % 60:02d}):<br>"
                "<b>1.</b> Open <b>Settings → Bluetooth</b> and make sure it's on.<br>"
                "<b>2.</b> Under <b>Other Devices</b>, tap <b>Delilah</b>.<br>"
                f"<b>3.</b> Tap <b>Pair</b>.{code}<br>"
                "<b>4.</b> When it asks to <b>Allow “Delilah” to receive your iPhone notifications</b>, tap <b>Allow</b>.")
        else:
            self.steps.setText("")
