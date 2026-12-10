"""Settings → Your iPhone: connect the phone over Wi-Fi (a code to scan, Siri shortcuts) and over Bluetooth
(the phone's notifications). Built here so settings.py stays readable."""
from __future__ import annotations

import io
import json
import urllib.request

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QGuiApplication, QPixmap
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

import ui_kit as ui
from ui_kit import C, text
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


class WifiCard:
    """The Wi-Fi link: scan, add to Home Screen, optional Siri shortcuts."""

    def __init__(self, page):
        import phone_link
        self.page = page
        self.box, v, self.note = kit.panel("Your iPhone over Wi-Fi")
        row = QHBoxLayout()
        row.setSpacing(18)
        self.qr = QLabel()
        self.qr.setFixedSize(176, 176)
        self.qr.setStyleSheet("background: white; border-radius: 10px;")
        row.addWidget(self.qr, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(8)
        steps = text(
            "<b>1.</b> Point the iPhone's camera at this code and tap the link. Delilah opens on the phone, "
            "ready for questions.<br>"
            "<b>2.</b> In Safari tap <b>Share</b>, then <b>Add to Home Screen</b>, so she's one tap away.<br>"
            "<b>3.</b> Optional: set up <b>Siri</b>, so “Hey Siri, Ask Delilah” works without opening anything.",
            "body", wrap=True)
        steps.setTextFormat(Qt.TextFormat.RichText)
        col.addWidget(steps)
        self.addr = text("", "small", wrap=True)
        self.addr.setTextFormat(Qt.TextFormat.RichText)
        self.addr.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        col.addWidget(self.addr)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        btns.addWidget(ui.button("Set up Siri", "primary", self._siri, ico="mic"))
        btns.addWidget(ui.button("Copy phone key", "", self._copy_key, ico="copy"))
        btns.addWidget(ui.button("New key", "", self._new_key, ico="refresh"))
        btns.addStretch(1)
        col.addLayout(btns)
        col.addStretch(1)
        row.addLayout(col, 1)
        # the sign-in code: for when scanning isn't handy (Home Screen app, broken camera, a reset link)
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
        privacy = text("Only phones on your Wi-Fi that scanned the QR code or typed the current code can reach her, "
                       "and nothing goes through the internet. The code changes every 10 minutes and works once. "
                       "“New key” cuts off every phone.", "small", wrap=True)
        privacy.setStyleSheet(f"color: {C['dim']};")
        v.addWidget(privacy)
        self.refresh()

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
                     "Every phone set up with the current code stops working until it scans the new one, "
                     "and Siri shortcuts need the new key pasted in.", ico="refresh", confirm="Make a new key",
                     danger=True)
        if d.ask() is None:
            return
        phone_link.new_key()
        self.refresh()
        self.page.toast("New key made. Scan the code again on your phone.")

    def _siri(self):
        import phone_link
        url, key = phone_link.base_url(), phone_link.key()
        d = ui.Sheet(self.page, "Ask Delilah with Siri",
                     "Make these once in the iPhone's Shortcuts app. Copy the address and key from here; it "
                     "takes about two minutes.", ico="mic", confirm="Done", cancel="", width=560, scroll=520)

        def copy_row(label: str, value: str):
            w = QWidget()
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            t = text(value, "body")
            t.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            h.addWidget(t, 1)
            h.addWidget(ui.button("Copy", "", lambda: (QGuiApplication.clipboard().setText(value),
                                                       self.page.toast(f"{label} copied")), ico="copy"))
            d.add_field(label, w)

        def steps(lines: list[str]):
            t = text("<br>".join(f"<b>{i}.</b> {s}" for i, s in enumerate(lines, 1)), "body", wrap=True)
            t.setTextFormat(Qt.TextFormat.RichText)
            d.add_field("", t)

        d.add_group("“Hey Siri, Ask Delilah”")
        copy_row("Address", f"{url}/ask?plain=1")
        copy_row("Phone key", key)
        steps(["Open <b>Shortcuts</b>, tap <b>+</b>, and name it <b>Ask Delilah</b>.",
               "Add the action <b>Dictate Text</b>.",
               "Add <b>Get Contents of URL</b> and paste the address above.",
               "Tap the arrow on that action: set <b>Method</b> to <b>POST</b>. Under <b>Headers</b> add "
               "<b>X-Delilah-Key</b> and paste the phone key. Under <b>Request Body</b> choose <b>JSON</b>, "
               "add a <b>Text</b> field called <b>text</b> and set it to <b>Dictated Text</b>.",
               "Add <b>Speak Text</b> (it fills in <b>Contents of URL</b>).",
               "Now say <b>“Hey Siri, Ask Delilah”</b> and then your question."])
        d.add_group("Tell her your battery and where you are")
        copy_row("Address", f"{url}/phone?plain=1")
        steps(["Make a shortcut called <b>Tell Delilah</b>: <b>Get Battery Level</b>, then "
               "<b>Get Contents of URL</b> with the address above, POST, the same key header, and a JSON body with "
               "<b>battery</b> = Battery Level and <b>place</b> = a word like <b>home</b> or <b>work</b>.",
               "In <b>Automation</b>, tap <b>+</b>, choose <b>Arrive</b> (or <b>Leave</b>) for a place, and run "
               "Tell Delilah. Then ask her “how's my phone battery?” on the laptop."])
        d.add_group("Send links and text to the laptop")
        copy_row("Address", f"{url}/share?plain=1")
        steps(["Make a shortcut called <b>Send to Delilah</b>, turn on <b>Show in Share Sheet</b> for URLs and text.",
               "Add <b>Get Contents of URL</b> with the address above, POST, the key header, and a JSON body with "
               "<b>text</b> = <b>Shortcut Input</b>.",
               "From any app tap <b>Share → Send to Delilah</b>: it lands on the pill and the laptop's clipboard."])
        d.add_group("Sync the clipboard in one tap")
        copy_row("Send address", f"{url}/clip?plain=1")
        copy_row("Fetch address", f"{url}/clip/latest")
        steps(["<b>Copy to laptop:</b> a shortcut with <b>Get Clipboard</b>, then <b>Get Contents of URL</b> with the "
               "send address, POST, the key header, and a JSON body with <b>text</b> = <b>Clipboard</b>. What you "
               "copied on the iPhone lands on the laptop's clipboard and in the history.",
               "<b>Paste from laptop:</b> a shortcut with <b>Get Contents of URL</b> (the fetch address, GET, the key "
               "header), then <b>Copy to Clipboard</b>. The laptop's latest copy is now on the iPhone.",
               "Make them one double-tap away: iPhone <b>Settings › Accessibility › Touch › Back Tap</b>, "
               "<b>Double Tap</b> → Copy to laptop, <b>Triple Tap</b> → Paste from laptop.",
               "Without shortcuts: open the Delilah app › <b>Shared › Clipboard</b>, paste to send, tap copy on any item."])
        d.add_group("Send photos and files from the Share sheet")
        copy_row("Address", f"{url}/upload?plain=1")
        steps(["Easiest: open the <b>Delilah</b> app from the Home Screen, tap <b>Files</b> and choose photos or "
               "files. No setup needed.",
               "Or make a shortcut called <b>Send file to Delilah</b> with <b>Show in Share Sheet</b> on for "
               "images, media and files. Add <b>Repeat with Each</b> item in <b>Shortcut Input</b>.",
               "Inside it add <b>Get Details of Files</b> → <b>Name</b>, then <b>Get Contents of URL</b> with the "
               "address above, POST, the key header, a second header <b>X-File-Name</b> = <b>Name</b>, and "
               "<b>Request Body</b> = <b>File</b> → <b>Repeat Item</b>.",
               "Files land in <b>Downloads › From iPhone</b> on the laptop, and the pill tells you."])
        d.ask()


def build(page) -> list[QWidget]:
    """The cards for the Your iPhone tab."""
    cards = [WifiCard(page).box]
    try:
        from hub_pages.phone_bt_card import BluetoothCard
        cards.append(BluetoothCard(page).box)
    except ImportError:
        pass
    return cards
