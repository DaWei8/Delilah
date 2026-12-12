"""Settings → Your Phone: connect an iPhone or Android phone over Wi-Fi (QR code, PWA, Siri & Android
shortcuts) and mirror notifications/calls over Bluetooth or KDE Connect / GSConnect."""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QGuiApplication, QPixmap
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

import store
import ui_kit as ui
from ui_kit import C, Segmented, text
from hub_pages import kit
from hub_pages.common import run_bg


def _qr_pixmap(data: str, size: int = 176) -> QPixmap:
    import qrcode
    q = qrcode.QRCode(border=2, box_size=8, error_correction=qrcode.constants.ERROR_CORRECT_M)
    q.add_data(data)
    q.make(fit=True)
    img = q.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    pm = QPixmap()
    pm.loadFromData(buf.getvalue(), "PNG")
    return pm.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)


def _ping() -> bool:
    import phone_link
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{phone_link.PORT}/ping", timeout=2) as r:
            return json.loads(r.read()).get("ok") is True
    except Exception:
        return False


def _detect_android_bridge() -> dict:
    """Detect KDE Connect / GSConnect and USB ADB Android devices without blocking."""
    gsconnect_dir = Path.home() / ".local/share/gnome-shell/extensions/gsconnect@andyholmes.github.io"
    has_gsconnect = gsconnect_dir.exists()
    has_kdeconnect = bool(shutil.which("kdeconnect-cli"))
    kde_devs: list[str] = []
    if has_kdeconnect:
        try:
            out = subprocess.run(
                ["kdeconnect-cli", "--list-available", "--name-only"],
                capture_output=True, text=True, timeout=2.5,
            ).stdout
            kde_devs = [ln.strip() for ln in out.splitlines() if ln.strip()]
        except Exception:
            pass
    adb_devs: list[str] = []
    if shutil.which("adb"):
        try:
            out = subprocess.run(["adb", "devices", "-l"], capture_output=True, text=True, timeout=2.0).stdout
            for ln in out.splitlines()[1:]:
                if "\tdevice" in ln or " device " in ln:
                    model = ""
                    for part in ln.split():
                        if part.startswith("model:"):
                            model = part.split(":", 1)[1].replace("_", " ")
                    adb_devs.append(model or ln.split()[0])
        except Exception:
            pass
    return {
        "has_gsconnect": has_gsconnect,
        "has_kdeconnect": has_kdeconnect,
        "kde_devs": kde_devs,
        "adb_devs": adb_devs,
    }


def _open_os_bluetooth():
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "ms-settings:bluetooth"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "x-apple.systempreferences:com.apple.BluetoothSettings"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif shutil.which("gnome-control-center"):
        subprocess.Popen(["gnome-control-center", "bluetooth"], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif shutil.which("blueman-manager"):
        subprocess.Popen(["blueman-manager"], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class WifiCard:
    """Wi-Fi companion app & voice/automation shortcuts for both iPhone and Android."""

    def __init__(self, page, platform: str = "iphone"):
        self.page = page
        self._platform = platform if platform in ("iphone", "android") else "iphone"
        self.box, v, self.note = kit.panel("Your Phone over Wi-Fi")
        row = QHBoxLayout()
        row.setSpacing(18)
        self.qr = QLabel()
        self.qr.setFixedSize(176, 176)
        self.qr.setStyleSheet("background: white; border-radius: 10px;")
        row.addWidget(self.qr, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(8)
        self.steps_lbl = text("", "body", wrap=True)
        self.steps_lbl.setTextFormat(Qt.TextFormat.RichText)
        col.addWidget(self.steps_lbl)
        self.addr = text("", "small", wrap=True)
        self.addr.setTextFormat(Qt.TextFormat.RichText)
        self.addr.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        col.addWidget(self.addr)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.siri_btn = ui.button("Set up Siri", "primary", self._siri, ico="mic")
        self.android_btn = ui.button("Set up Android Shortcuts", "primary", self._android_shortcuts, ico="mic")
        btns.addWidget(self.siri_btn)
        btns.addWidget(self.android_btn)
        btns.addWidget(ui.button("Copy phone key", "", self._copy_key, ico="copy"))
        btns.addWidget(ui.button("New key", "", self._new_key, ico="refresh"))
        btns.addStretch(1)
        col.addLayout(btns)
        col.addStretch(1)
        row.addLayout(col, 1)

        codebox = QWidget()
        codebox.setObjectName("otpbox")
        codebox.setFixedWidth(190)
        codebox.setStyleSheet(f"QWidget#otpbox {{ background: {C['field']}; border: 1px solid {C['line']}; "
                              f"border-radius: 14px; }}")
        cv = QVBoxLayout(codebox)
        cv.setContentsMargins(16, 14, 16, 14)
        cv.setSpacing(4)
        lab = text("Or type this code", "small")
        lab.setStyleSheet(f"color: {C['dim']}; background: transparent; border: 0;")
        cv.addWidget(lab)
        self.otp = QLabel("––– –––")
        self.otp.setStyleSheet(f"color: {C['text']}; font-size: 30px; font-weight: 700; letter-spacing: 2px; "
                               f"font-family: 'JetBrains Mono','DejaVu Sans Mono',monospace; background: transparent; border: 0;")
        self.otp.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        cv.addWidget(self.otp)
        self.otp_bar = QWidget()
        self.otp_bar.setFixedHeight(4)
        cv.addWidget(self.otp_bar)
        self.otp_left = text("", "small")
        self.otp_left.setStyleSheet(f"color: {C['dim']}; background: transparent; border: 0;")
        cv.addWidget(self.otp_left)
        hint = text("Type it in the Delilah app on the phone. Works once.", "small", wrap=True)
        hint.setStyleSheet(f"color: {C['dim']}; background: transparent; border: 0;")
        cv.addWidget(hint)
        cv.addStretch(1)
        row.addWidget(codebox, 0, Qt.AlignmentFlag.AlignTop)
        v.addLayout(row)
        self._otp_timer = QTimer(self.box)
        self._otp_timer.timeout.connect(self._tick_otp)
        self._otp_timer.start(1000)
        self._tick_otp()
        privacy = text("Works with both iPhone and Android on your local Wi-Fi — nothing goes through the internet. "
                       "The six-digit code changes every 10 minutes and works once. “New key” signs out every phone.",
                       "small", wrap=True)
        privacy.setStyleSheet(f"color: {C['dim']};")
        v.addWidget(privacy)
        self.set_platform(self._platform)
        self.refresh()

    def set_platform(self, platform: str):
        self._platform = "android" if platform == "android" else "iphone"
        is_android = self._platform == "android"
        self.siri_btn.setVisible(not is_android)
        self.android_btn.setVisible(is_android)
        if is_android:
            self.steps_lbl.setText(
                "<b>1.</b> Point your <b>Android</b> camera (or Google Lens / QR scanner) at this QR code and open "
                "the link in <b>Chrome</b>.<br>"
                "<b>2.</b> Tap Chrome's <b>⋮ menu → Add to Home screen → Install app</b> so Delilah runs like a "
                "native full-screen Android app (ask questions, send files, sync clipboard, view tasks & money).<br>"
                "<b>3.</b> Optional: tap <b>Set up Android Shortcuts</b> for a Quick Settings voice tile, Android "
                "Share Sheet to Laptop Pill, and automatic battery sync."
            )
        else:
            self.steps_lbl.setText(
                "<b>1.</b> Point your <b>iPhone</b> camera at this QR code and tap the link. Delilah opens in Safari, "
                "ready for questions, files, clipboard, tasks, and notes.<br>"
                "<b>2.</b> In Safari tap <b>Share → Add to Home Screen</b> so she's one tap away like a native app.<br>"
                "<b>3.</b> Optional: tap <b>Set up Siri</b> so “Hey Siri, Ask Delilah” works hands-free."
            )

    def refresh(self):
        import phone_link
        self.qr.setPixmap(_qr_pixmap(phone_link.setup_url()))
        self.addr.setText(f"Address: <b>{phone_link.base_url()}</b> &nbsp;·&nbsp; if the phone can't find it: "
                          f"{phone_link.base_url(by_name=False)}")
        self.note.setText("Checking…")
        run_bg(_ping, lambda ok: self.note.setText("Ready" if ok else "Delilah isn't listening yet: restart her"))

    def _tick_otp(self):
        if not self.box.isVisible() and self.otp.text() != "––– –––":
            return
        import phone_link
        try:
            code, left = phone_link.otp()
        except Exception:
            return
        self.otp.setText(f"{code[:3]} {code[3:]}")
        self.otp_left.setText(f"New code in {left // 60}:{left % 60:02d}")
        frac = left / phone_link.OTP_PERIOD
        col = C["accent"] if left > 60 else "#f59e0b"
        self.otp_bar.setStyleSheet(
            f"background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {col}, stop:{frac:.3f} {col}, "
            f"stop:{min(1.0, frac + 0.001):.3f} {C['line']}, stop:1 {C['line']}); border-radius: 2px; border: 0;")

    def _copy_key(self):
        import phone_link
        QGuiApplication.clipboard().setText(phone_link.key())
        self.page.toast("Phone key copied")

    def _new_key(self):
        import phone_link
        d = ui.Sheet(self.page, "Make a new phone key?",
                     "Every iPhone or Android phone signed in with the current code stops working until it scans "
                     "the new one, and Siri / Android shortcuts will need the new key.", ico="refresh",
                     confirm="Make a new key", danger=True)
        if d.ask() is None:
            return
        phone_link.new_key()
        self.refresh()
        self.page.toast("New key made. Scan the code again on your phone.")

    def _copy_helper(self, d, label: str, value: str):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        t = text(value, "body")
        t.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        h.addWidget(t, 1)
        h.addWidget(ui.button("Copy", "", lambda: (QGuiApplication.clipboard().setText(value),
                                                   self.page.toast(f"{label} copied")), ico="copy"))
        d.add_field(label, w)

    @staticmethod
    def _steps_helper(d, lines: list[str]):
        t = text("<br>".join(f"<b>{i}.</b> {s}" for i, s in enumerate(lines, 1)), "body", wrap=True)
        t.setTextFormat(Qt.TextFormat.RichText)
        d.add_field("", t)

    def _android_shortcuts(self):
        import phone_link
        url, key = phone_link.base_url(), phone_link.key()
        d = ui.Sheet(
            self.page,
            "Android Voice, Share Sheet & Battery Sync",
            "Works with the free open-source HTTP Shortcuts app (Play Store / F-Droid), Tasker, or MacroDroid — "
            "or use the installed Delilah Chrome PWA with zero extra apps.",
            ico="mic", confirm="Done", cancel="", width=580, scroll=520,
        )
        d.add_group("One-Tap Voice Tile / Home Screen Shortcut (HTTP Shortcuts)")
        self._copy_helper(d, "Address", f"{url}/ask?plain=1")
        self._copy_helper(d, "Phone key", key)
        self._steps_helper(d, [
            "Install <b>HTTP Shortcuts</b> (free, open-source on Play Store or F-Droid), tap <b>+</b> → "
            "<b>Regular Shortcut</b>, and name it <b>Ask Delilah</b>.",
            "Set <b>Method</b> to <b>POST</b> and paste the <b>Address</b> above.",
            "Under <b>Request Headers</b>, add <b>X-Delilah-Key</b> and paste your <b>Phone key</b>.",
            "Under <b>Request Body</b> choose <b>Custom Text (JSON)</b>: "
            "<code>{\"text\": \"{voice_prompt}\"}</code> (create a variable with <b>Voice Input</b> or text prompt).",
            "Under <b>Response Handling</b>, choose <b>Toast / Dialog</b> or <b>Speak aloud (TTS)</b>, then add it to "
            "your <b>Android Quick Settings</b> pull-down tray or Home Screen.",
        ])
        d.add_group("Share Links & Text from Any Android App → Laptop Pill")
        self._copy_helper(d, "Share address", f"{url}/share?plain=1")
        self._steps_helper(d, [
            "Create a shortcut named <b>Send to Delilah</b> with <b>POST</b> to the Share address and the same "
            "<b>X-Delilah-Key</b> header.",
            "Enable <b>Receive Share-Sheet text/URLs</b> in HTTP Shortcuts and pass <code>{\"text\": \"{shared_text}\"}</code>.",
            "Now tap <b>Share → Send to Delilah</b> in Chrome, YouTube, or WhatsApp to beam links straight to Delilah's Pill.",
        ])
        d.add_group("Automatic Android Battery & Location Check-In (Tasker / MacroDroid)")
        self._copy_helper(d, "Status address", f"{url}/phone?plain=1")
        self._steps_helper(d, [
            "Send an HTTP <b>POST</b> with header <b>X-Delilah-Key</b> and JSON body "
            "<code>{\"battery\": 85, \"place\": \"home\"}</code> whenever connected to your home Wi-Fi.",
            "Then you can ask <b>“Delilah, what's my phone battery?”</b> hands-free on your laptop.",
        ])
        d.add_group("Send Photos, Files & Clipboard (Zero Setup)")
        self._copy_helper(d, "Upload address", f"{url}/upload?plain=1")
        self._copy_helper(d, "Clipboard send", f"{url}/clip?plain=1")
        self._steps_helper(d, [
            "Open the installed <b>Delilah</b> Android web app → <b>Files</b> to upload photos/files (saved to "
            "<b>Downloads › From Phone</b>) or <b>Clipboard</b> to sync copied text both ways.",
        ])
        d.ask()

    def _siri(self):
        import phone_link
        url, key = phone_link.base_url(), phone_link.key()
        d = ui.Sheet(self.page, "Ask Delilah with Siri",
                     "Make these once in the iPhone's Shortcuts app. Copy the address and key from here; it "
                     "takes about two minutes.", ico="mic", confirm="Done", cancel="", width=560, scroll=520)

        d.add_group("“Hey Siri, Ask Delilah”")
        self._copy_helper(d, "Address", f"{url}/ask?plain=1")
        self._copy_helper(d, "Phone key", key)
        self._steps_helper(d, [
            "Open <b>Shortcuts</b>, tap <b>+</b>, and name it <b>Ask Delilah</b>.",
            "Add the action <b>Dictate Text</b>.",
            "Add <b>Get Contents of URL</b> and paste the address above.",
            "Tap the arrow on that action: set <b>Method</b> to <b>POST</b>. Under <b>Headers</b> add "
            "<b>X-Delilah-Key</b> and paste the phone key. Under <b>Request Body</b> choose <b>JSON</b>, "
            "add a <b>Text</b> field called <b>text</b> and set it to <b>Dictated Text</b>.",
            "Add <b>Speak Text</b> (it fills in <b>Contents of URL</b>).",
            "Now say <b>“Hey Siri, Ask Delilah”</b> and then your question.",
        ])
        d.add_group("Tell her your battery and where you are")
        self._copy_helper(d, "Address", f"{url}/phone?plain=1")
        self._steps_helper(d, [
            "Make a shortcut called <b>Tell Delilah</b>: <b>Get Battery Level</b>, then "
            "<b>Get Contents of URL</b> with the address above, POST, the same key header, and a JSON body with "
            "<b>battery</b> = Battery Level and <b>place</b> = a word like <b>home</b> or <b>work</b>.",
            "In <b>Automation</b>, tap <b>+</b>, choose <b>Arrive</b> (or <b>Leave</b>) for a place, and run "
            "Tell Delilah. Then ask her “how's my phone battery?” on the laptop.",
        ])
        d.add_group("Send links and text to the laptop")
        self._copy_helper(d, "Address", f"{url}/share?plain=1")
        self._steps_helper(d, [
            "Make a shortcut called <b>Send to Delilah</b>, turn on <b>Show in Share Sheet</b> for URLs and text.",
            "Add <b>Get Contents of URL</b> with the address above, POST, the key header, and a JSON body with "
            "<b>text</b> = <b>Shortcut Input</b>.",
            "From any app tap <b>Share → Send to Delilah</b>: it lands on the pill and the laptop's clipboard.",
        ])
        d.add_group("Sync the clipboard in one tap")
        self._copy_helper(d, "Send address", f"{url}/clip?plain=1")
        self._copy_helper(d, "Fetch address", f"{url}/clip/latest")
        self._steps_helper(d, [
            "<b>Copy to laptop:</b> a shortcut with <b>Get Clipboard</b>, then <b>Get Contents of URL</b> with the "
            "send address, POST, the key header, and a JSON body with <b>text</b> = <b>Clipboard</b>.",
            "<b>Paste from laptop:</b> a shortcut with <b>Get Contents of URL</b> (the fetch address, GET, the key "
            "header), then <b>Copy to Clipboard</b>.",
            "Make them one double-tap away: iPhone <b>Settings › Accessibility › Touch › Back Tap</b>.",
            "Without shortcuts: open the Delilah app › <b>Shared › Clipboard</b>, paste to send, tap copy on any item.",
        ])
        d.add_group("Send photos and files from the Share sheet")
        self._copy_helper(d, "Address", f"{url}/upload?plain=1")
        self._steps_helper(d, [
            "Easiest: open the <b>Delilah</b> app from the Home Screen, tap <b>Files</b> and choose photos or files.",
            "Files land in <b>Downloads › From Phone</b> on the laptop, and the pill tells you.",
        ])
        d.ask()


class AndroidLinkCard:
    """Android notifications, calls, KDE Connect / GSConnect, Bluetooth & USB status."""

    def __init__(self, page):
        self.page = page
        self.box, v, self.note = kit.panel("Your Android's notifications, calls & files")
        what = text(
            "Pair your Android phone with <b>KDE Connect</b> (or <b>GSConnect</b> on GNOME) over Wi-Fi, or pair over "
            "<b>Bluetooth</b>. Every notification that arrives on your Android phone (WhatsApp, SMS, calls, apps) "
            "streams straight onto Delilah's Pill and follows your notification rules — urgent ones are read aloud, "
            "and Focus mode holds the rest.",
            "body", wrap=True,
        )
        what.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(what)

        self.status = text("", "small", wrap=True)
        self.status.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(self.status)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        btns.addWidget(ui.button("How to mirror Android notifications", "primary", self._guide, ico="phone"))
        btns.addWidget(ui.button("Open Bluetooth settings", "", _open_os_bluetooth, ico="bluetooth"))
        btns.addWidget(ui.button("Check connection", "", self.refresh, ico="refresh"))
        btns.addStretch(1)
        v.addLayout(btns)

        fine = text(
            "100% local: notifications travel directly between your Android phone and this computer over your own "
            "Wi-Fi or Bluetooth, never through a cloud server.",
            "small", wrap=True,
        )
        fine.setStyleSheet(f"color: {C['dim']};")
        v.addWidget(fine)
        self.refresh()

    def refresh(self):
        run_bg(_detect_android_bridge, self._on_status)

    def _on_status(self, info):
        if not isinstance(info, dict):
            return
        kde_devs = info.get("kde_devs") or []
        adb_devs = info.get("adb_devs") or []
        has_gs = info.get("has_gsconnect")
        has_kc = info.get("has_kdeconnect")
        parts = []
        if kde_devs:
            self.note.setText("Connected")
            parts.append(f"<b>KDE Connect active:</b> {', '.join(kde_devs)}")
        elif has_gs or has_kc:
            self.note.setText("Ready to pair")
            bridge = "GSConnect" if has_gs else "KDE Connect"
            parts.append(f"<b>{bridge}</b> is installed on this computer. Open the <b>KDE Connect</b> app on your "
                         "Android phone on the same Wi-Fi to pair in one tap.")
        else:
            self.note.setText("Setup guide")
            parts.append("Install the free <b>KDE Connect</b> app on Android (plus <b>GSConnect</b> / "
                         "<b>kdeconnect</b> on your computer) to mirror live Android notifications onto Delilah's Pill.")
        if adb_devs:
            parts.append(f"<b>USB / ADB connected:</b> {', '.join(adb_devs)}")
        self.status.setText("<br>".join(parts))

    def _guide(self):
        d = ui.Sheet(
            self.page,
            "Mirror Android Notifications & Calls to Delilah",
            "Takes under two minutes and works wirelessly over your local Wi-Fi.",
            ico="phone", confirm="Done", cancel="", width=560, scroll=440,
        )
        lines = [
            "On your Android phone, install <b>KDE Connect</b> (free & open-source on Google Play or F-Droid).",
            "On this computer, enable <b>GSConnect</b> (GNOME Extension) or install <b>KDE Connect</b> "
            "(Linux: <code>sudo apt install kdeconnect</code>, or KDE Connect from Windows Store / macOS).",
            "Open <b>KDE Connect</b> on your Android phone while on the same Wi-Fi, tap this computer's name, and "
            "tap <b>Request Pairing → Accept</b>.",
            "On Android, tap <b>Notification Sync → Grant permission</b>. Your Android WhatsApp, SMS, call, and app "
            "alerts will immediately appear on Delilah's Pill and follow your voice notification mode.",
        ]
        t = text("<br><br>".join(f"<b>{i}.</b> {s}" for i, s in enumerate(lines, 1)), "body", wrap=True)
        t.setTextFormat(Qt.TextFormat.RichText)
        d.add_field("", t)
        d.ask()


def build(page) -> list[QWidget]:
    """Build the Settings → Your Phone cards with an [iPhone | Android] platform selector."""
    saved_plat = (store.get_setting("phone_platform", "iphone") or "iphone").strip().lower()
    if saved_plat not in ("iphone", "android"):
        saved_plat = "iphone"

    plat_seg = Segmented([("iphone", "iPhone"), ("android", "Android")], current=saved_plat)
    sw_box, sw_v, _ = kit.panel("Phone type", plat_seg)
    sw_desc = text(
        "Delilah connects to both <b>iPhone</b> and <b>Android</b>. Switch tabs here anytime — multiple phones of "
        "either type can stay connected at once.",
        "small", wrap=True,
    )
    sw_desc.setTextFormat(Qt.TextFormat.RichText)
    sw_v.addWidget(sw_desc)

    wifi = WifiCard(page, platform=saved_plat)
    android_card = AndroidLinkCard(page)
    bt_card = None
    try:
        from hub_pages.phone_bt_card import BluetoothCard
        bt_card = BluetoothCard(page)
    except ImportError:
        pass

    # Wrap platform-specific second card inside a single container so SettingsPage tab filtering never un-hides both!
    plat_holder = QWidget()
    pv = QVBoxLayout(plat_holder)
    pv.setContentsMargins(0, 0, 0, 0)
    pv.setSpacing(14)
    if bt_card is not None:
        pv.addWidget(bt_card.box)
    pv.addWidget(android_card.box)

    def _apply_platform(kind: str):
        k = "android" if kind == "android" else "iphone"
        store.set_setting("phone_platform", k)
        if plat_seg.current != k:
            plat_seg.select(k)
        wifi.set_platform(k)
        if bt_card is not None:
            bt_card.box.setVisible(k == "iphone")
        android_card.box.setVisible(k == "android")
        if k == "android":
            android_card.refresh()
        elif bt_card is not None:
            bt_card.refresh()

    plat_seg.changed.connect(_apply_platform)
    _apply_platform(saved_plat)
    page.select_phone_platform = _apply_platform
    return [sw_box, wifi.box, plat_holder]
