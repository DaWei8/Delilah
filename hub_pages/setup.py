"""Setting Delilah up: who you are, what you want her to do, her voice, then the downloads.

Shown the first time Delilah is opened on a computer, and again from Settings whenever you want to add
or remove a feature. The models are separate from her code, so this is where you choose which to have.

    SetupWindow(mode="first")    every step
    SetupWindow(mode="manage")   features, voice and install only
    needs_setup()                should the first-run screens be shown?
"""
from __future__ import annotations

import subprocess
import sys

from PyQt6.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPixmap
from PyQt6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QSizePolicy, QStackedWidget,
                             QVBoxLayout, QWidget)

import config
import model_packs as mp
import ui_kit as ui
from ui_kit import C, text

from hub_pages.kit import qc

STEPS = [("welcome", "Welcome"), ("features", "What she can do"), ("voice", "Her voice"),
         ("install", "Install"), ("ready", "Ready")]
FIT_COLOR = {"good": "good", "ok": "warn", "poor": "bad"}


def needs_setup() -> bool:
    """First-run screens are due when setup was never finished and something essential is missing.
    A copy that already has its models (an existing install) is quietly marked as set up."""
    import store
    if store.get_setting("setup_done", ""):
        return False
    if mp.installed("core") and (mp.installed("voice") or config.TTS_ENGINE != "pocket"):
        store.set_setting("setup_done", "existing")
        return False
    return True


def _span(sec) -> str:
    if sec is None:
        return "working out the time left"
    sec = int(sec)
    if sec < 50:
        return "less than a minute left"
    if sec < 3300:
        return f"about {round(sec / 60)} minute{'s' if round(sec / 60) != 1 else ''} left"
    h, m = divmod(round(sec / 60), 60)
    return f"about {h} h {m:02d} min left"


class Bar(QWidget):
    """A thin progress bar."""

    def __init__(self, height: int = 8):
        super().__init__()
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.frac, self.color = 0.0, C["accent"]

    def set(self, frac: float, color: str | None = None):
        self.frac = max(0.0, min(1.0, frac))
        if color:
            self.color = color
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        rad = r.height() / 2
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(C["line"]))
        p.drawRoundedRect(r, rad, rad)
        if self.frac > 0:
            p.setBrush(qc(self.color))
            p.drawRoundedRect(QRectF(0, 0, max(r.height(), r.width() * self.frac), r.height()), rad, rad)
        p.end()


class Portrait(QLabel):
    """Delilah's picture in a circle."""

    def __init__(self, size: int = 96):
        super().__init__()
        self.setFixedSize(size, size)
        face = config.BASE / "assets" / "avatar" / "expressions" / "01_happy.png"
        src = QPixmap(str(face if face.exists() else config.BASE / "assets" / "delilah.png"))
        pm = QPixmap(size * 2, size * 2)
        pm.fill(Qt.GlobalColor.transparent)
        if not src.isNull():
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            clip = QPainterPath()
            clip.addEllipse(0, 0, size * 2, size * 2)
            p.setClipPath(clip)
            p.drawPixmap(0, 0, src.scaled(size * 2, size * 2, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                          Qt.TransformationMode.SmoothTransformation))
            p.end()
        pm.setDevicePixelRatio(2)
        self.setPixmap(pm)


class Pill(QLabel):
    def __init__(self, word: str, color: str):
        super().__init__(word)
        col = C.get(color, C["mute"])
        self.setStyleSheet(f"background: {ui.rgba(col, 0.14)}; color: {C['text']}; border-radius: 10px; "
                           f"padding: 2px 9px; font-size: 12px; font-weight: 600;")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)


class PackRow(QFrame):
    """One feature: a switch, what it gives you, its size, and how it suits this computer."""
    changed = pyqtSignal()
    remove_asked = pyqtSignal(str)

    def __init__(self, p: dict, on: bool, manage: bool):
        super().__init__()
        self.p = p
        self.locked = p["kind"] in ("required", "voice")
        self.setObjectName("setuprow")
        h = QHBoxLayout(self)
        h.setContentsMargins(16, 12, 14, 12)
        h.setSpacing(14)
        self.sw = ui.ToggleSwitch(True if self.locked else on)
        self.sw.setEnabled(not self.locked)
        self.sw.toggled.connect(self._toggled)
        h.addWidget(self.sw, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(3)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(text(p["name"], "heading"))
        if self.locked:
            top.addWidget(Pill("Always installed", "accent"))
        if p["fit"]:
            pill = Pill(p["fit_word"] + " on this computer", FIT_COLOR[p["fit"]])
            pill.setToolTip(p["fit_why"])
            top.addWidget(pill)
        top.addStretch()
        top.addWidget(text("Installed" if p["installed"] else mp.fmt_size(p["bytes_left"]), "faint"))
        col.addLayout(top)
        col.addWidget(text(p["gives"], "small", wrap=True))
        self.without = text("", "faint", wrap=True)
        col.addWidget(self.without)
        if p["fit"] == "poor" and not p["installed"]:
            col.addWidget(text(p["fit_why"], "faint", wrap=True))
        if manage and p["installed"] and not self.locked:
            rm = ui.button("Remove from this computer", "link", lambda: self.remove_asked.emit(p["id"]))
            rm.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            col.addWidget(rm, 0, Qt.AlignmentFlag.AlignLeft)
        h.addLayout(col, 1)
        self._toggled(self.sw.isChecked(), quiet=True)

    def on(self) -> bool:
        return self.sw.isChecked()

    def set_on(self, on: bool):
        if not self.locked and self.sw.isChecked() != on:
            self.sw.setChecked(on)                 # set from code: the switch only signals real clicks
            self._toggled(on, quiet=True)

    def _toggled(self, on: bool, quiet: bool = False):
        self.without.setText("" if on or self.locked else "Without it: " + self.p["without"])
        self.without.setVisible(bool(self.without.text()))
        if not quiet:
            self.changed.emit()


class Choice(QFrame):
    """A large either/or tile."""
    picked = pyqtSignal(str)

    def __init__(self, key: str, title: str, sub: str, tag: str = ""):
        super().__init__()
        self.key = key
        self.setObjectName("optiontile")
        self.setProperty("surface", "raised")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        h = QHBoxLayout(self)
        h.setContentsMargins(16, 13, 16, 13)
        h.setSpacing(12)
        self.radio = QLabel()
        self.radio.setObjectName("optionradio")
        self.radio.setFixedSize(18, 18)
        h.addWidget(self.radio, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(8)
        t = QLabel(title)
        t.setObjectName("optiontitle")
        top.addWidget(t)
        if tag:
            top.addWidget(Pill(tag, "accent"))
        top.addStretch()
        col.addLayout(top)
        col.addWidget(text(sub, "small", wrap=True))
        h.addLayout(col, 1)

    def set_active(self, on: bool):
        for w in (self, self.radio):
            if bool(w.property("active")) != on:
                w.setProperty("active", on)
                ui.repolish(w)
        for w in self.findChildren(QLabel):
            ui.repolish(w)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.picked.emit(self.key)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.picked.emit(self.key)
        else:
            super().keyPressEvent(e)


class SetupWindow(QWidget):
    finished = pyqtSignal(bool)          # True when setup was completed

    def __init__(self, mode: str = "first", parent=None):
        super().__init__(parent)
        self.mode = mode
        self.manage = mode == "manage"
        self.steps = [s for s in STEPS if not (self.manage and s[0] in ("welcome", "ready"))]
        self.job: mp.Installer | None = None
        self.i = 0
        self.engine = config.TTS_ENGINE if config.TTS_ENGINE in ("pocket", "kokoro", "piper", "system") else "pocket"
        self._done = False
        self.setWindowTitle("Set up Delilah" if not self.manage else "Delilah's features")
        self.setObjectName("setupwin")
        self.resize(980, 700)
        self.setMinimumSize(820, 600)
        self.setStyleSheet(
            f"QWidget#setupwin {{ background: {C['bg']}; }}"
            f"QFrame#setuprail {{ background: {C['panel']}; border: none; border-right: 1px solid {C['line']}; }}"
            f"QFrame#setuprow {{ background: {C['panel']}; border: 1px solid {C['line']}; border-radius: 16px; }}"
            f"QFrame#setupnote {{ background: {ui.rgba(C['warn'], 0.10)}; border: 1px solid {ui.rgba(C['warn'], 0.35)};"
            f" border-radius: 14px; }}"
            f"QFrame#setupcard {{ background: {C['panel']}; border: 1px solid {C['line']}; border-radius: 16px; }}"
            f"QFrame#setuprow QLabel, QFrame#setupnote QLabel, QFrame#setupcard QLabel {{ background: transparent; }}"
            f"QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; }}"
            f"QLabel#steplbl {{ color: {C['mute']}; font-size: 14px; }}"
            f"QLabel#steplbl[now=\"true\"] {{ color: {C['text']}; font-weight: 600; }}"
            f"QLabel#steplbl[past=\"true\"] {{ color: {C['dim']}; }}")

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- left rail: who this is, and where you are
        rail = QFrame()
        rail.setObjectName("setuprail")
        rail.setFixedWidth(232)
        rv = QVBoxLayout(rail)
        rv.setContentsMargins(24, 28, 20, 22)
        rv.setSpacing(6)
        rv.addWidget(Portrait(72))
        rv.addSpacing(10)
        rv.addWidget(text("Delilah", "title"))
        import version
        rv.addWidget(text(f"Version {version.VERSION}", "faint"))
        rv.addSpacing(22)
        self.step_rows = []
        for i, (_k, name) in enumerate(self.steps):
            row = QHBoxLayout()
            row.setSpacing(10)
            dot = QLabel()
            dot.setFixedSize(22, 22)
            dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl = QLabel(name)
            lbl.setObjectName("steplbl")
            row.addWidget(dot)
            row.addWidget(lbl, 1)
            rv.addLayout(row)
            rv.addSpacing(6)
            self.step_rows.append((dot, lbl, i))
        rv.addStretch()
        rv.addWidget(text("Everything Delilah hears and learns stays on this computer.", "faint", wrap=True))
        root.addWidget(rail)

        # ---- the step on show
        main = QVBoxLayout()
        main.setContentsMargins(40, 34, 40, 24)
        main.setSpacing(0)
        self.title = text("", "display", wrap=True)
        self.sub = text("", "body", wrap=True)
        self.sub.setStyleSheet(f"color: {C['dim']};")
        main.addWidget(self.title)
        main.addSpacing(6)
        main.addWidget(self.sub)
        main.addSpacing(20)
        self.stack = QStackedWidget()
        main.addWidget(self.stack, 1)
        main.addSpacing(16)
        foot = QHBoxLayout()
        foot.setSpacing(10)
        self.note = text("", "small", wrap=True)
        self.note.setTextFormat(Qt.TextFormat.RichText)
        foot.addWidget(self.note, 1)
        self.back = ui.button("Back", "", self._back)
        self.back.setMinimumWidth(96)
        self.next = ui.button("Continue", "primary", self._next)
        self.next.setMinimumWidth(170)
        self.next.setDefault(True)
        foot.addWidget(self.back)
        foot.addWidget(self.next)
        main.addLayout(foot)
        root.addLayout(main, 1)

        self.pages = {}
        for key, _n in self.steps:
            w = getattr(self, f"_build_{key}")()
            self.pages[key] = w
            self.stack.addWidget(w)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.i = 0
        self._show()

    # ------------------------------------------------------------------ pages
    @staticmethod
    def _scroll(layout) -> QScrollArea:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        v = QVBoxLayout(inner)
        v.setContentsMargins(0, 0, 12, 0)
        v.addLayout(layout)
        v.addStretch()
        sc.setWidget(inner)
        return sc

    def _build_welcome(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)
        v.addWidget(text("What should I call you?", "micro"))
        import persona
        self.name = QLineEdit(persona.user_name(full=True))
        self.name.setPlaceholderText("Your first name")
        self.name.setMaximumWidth(360)
        self.name.returnPressed.connect(self._next)
        v.addWidget(self.name)
        v.addSpacing(10)
        for ico, head, body in (
                ("eye_off", "Private by design", "Your voice, email, files and history are processed on this computer. "
                                              "Nothing is sent anywhere unless you ask for a web lookup."),
                ("sparkles", "You choose what she can do", "Her abilities come as separate models. On the next screen you "
                                                        "pick the ones you want, and you can change your mind later."),
                ("disk", "One download, then she works offline", "Setup needs the internet to fetch the models. "
                                                                     "After that, Delilah runs without it.")):
            card = QFrame()
            card.setObjectName("setupcard")
            h = QHBoxLayout(card)
            h.setContentsMargins(16, 12, 16, 12)
            h.setSpacing(14)
            try:
                h.addWidget(ui.icon_label(ico, C["accent"], 20), 0, Qt.AlignmentFlag.AlignTop)
            except Exception:
                pass
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(text(head, "heading"))
            col.addWidget(text(body, "small", wrap=True))
            h.addLayout(col, 1)
            v.addWidget(card)
        v.addStretch()
        return w

    def _build_features(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)
        import capability
        head = QFrame()
        head.setObjectName("setupcard")
        hh = QHBoxLayout(head)
        hh.setContentsMargins(16, 10, 10, 10)
        hh.setSpacing(10)
        col = QVBoxLayout()
        col.setSpacing(1)
        col.addWidget(text("This computer", "micro"))
        d = capability.describe()
        col.addWidget(text(d[:1].upper() + d[1:] + ".", "body"))
        hh.addLayout(col, 1)
        rec = ui.button("Use recommended", "primary", lambda: self._preset("recommended"))
        ess = ui.button("Just the essentials", "ghost", lambda: self._preset("essentials"))
        rec.setToolTip("Everything that will run acceptably on this computer.")
        ess.setToolTip("Only what Delilah needs to hear and speak: built-in commands, no language model.")
        for b in (ess, rec):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            hh.addWidget(b)
        v.addWidget(head)
        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(10)
        v.addWidget(self._scroll(self.rows_box), 1)
        self.rows: dict[str, PackRow] = {}
        self._fill_rows()
        return w

    def _fill_rows(self, keep: dict | None = None):
        ui.clear_layout(self.rows_box)
        self.rows = {}
        rec = set(mp.recommended())
        for p in mp.packs():
            if p["kind"] == "altvoice":
                continue
            on = keep[p["id"]] if keep and p["id"] in keep else (p["installed"] or p["id"] in rec)
            row = PackRow(p, on, self.manage)
            row.changed.connect(lambda pid=p["id"]: self._row_changed(pid))
            row.remove_asked.connect(self._remove)
            self.rows[p["id"]] = row
            self.rows_box.addWidget(row)

    def _preset(self, which: str):
        rec = set(mp.recommended())
        for pid, row in self.rows.items():
            row.set_on(pid in rec if which == "recommended" else row.p["installed"])
        self._totals()

    def _row_changed(self, pid: str):
        row = self.rows[pid]
        needs = row.p.get("needs")
        if row.on() and needs and needs in self.rows:
            self.rows[needs].set_on(True)                      # the thing it builds on comes with it
        if not row.on():
            for other in self.rows.values():
                if other.p.get("needs") == pid:
                    other.set_on(False)
        self._totals()

    def _remove(self, pid: str):
        p = mp.pack(pid)
        if not ui.Sheet.confirm(self, f"Remove {p['name']}?",
                                f"This frees {mp.fmt_size(mp.size(p))}. {p['without']} You can install it again later.",
                                confirm="Remove"):
            return
        err = mp.remove(pid)
        if err:
            ui.toast(self, err)
        keep = {k: r.on() for k, r in self.rows.items()}
        keep[pid] = False
        self._fill_rows(keep)
        self._totals()

    def _build_voice(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        self.voice_tiles = {}
        own = Choice("pocket", "Delilah's voice",
                     "Warm and natural, and she begins speaking while she is still thinking. "
                     f"Installed automatically ({mp.fmt_size(mp.size(mp.pack('voice')))}).", "Recommended")
        other = Choice("other", "Use a different voice engine",
                       "For when you'd like something lighter, or already have a voice you prefer.")
        for t in (own, other):
            t.picked.connect(self._voice_pick)
            v.addWidget(t)
        self.voice_tiles = {"pocket": own, "other": other}
        self.alt_box = QWidget()
        av = QVBoxLayout(self.alt_box)
        av.setContentsMargins(0, 4, 0, 0)
        av.setSpacing(10)
        warn = QFrame()
        warn.setObjectName("setupnote")
        wv = QVBoxLayout(warn)
        wv.setContentsMargins(16, 12, 16, 12)
        wv.setSpacing(4)
        wv.addWidget(text("What you give up", "heading"))
        for line in mp.OWN_VOICE_DRAWBACKS:
            wv.addWidget(text("•  " + line, "small", wrap=True))
        wv.addWidget(text("Her own voice is still installed, so you can switch back at any time in Settings.",
                          "faint", wrap=True))
        av.addWidget(warn)
        self.engine_tiles = {}
        import voice as _voice
        for e in mp.VOICE_ENGINES[1:]:
            if e["engine"] == "system" and not _voice.system_voice_available():
                continue
            p = mp.pack(e["pack"]) if e["pack"] else None
            size = ("installed" if p and mp.installed(p["id"]) else mp.fmt_size(mp.size(p)) + " to download") if p \
                else "nothing to download"
            tile = Choice(e["engine"], e["name"], f"{e['note']}  ·  {size}")
            tile.picked.connect(self._engine_pick)
            self.engine_tiles[e["engine"]] = tile
            av.addWidget(tile)
        v.addWidget(self.alt_box)
        v.addStretch()
        self._voice_sync()
        return w

    def _voice_pick(self, key: str):
        if key == "pocket":
            self.engine = "pocket"
        elif self.engine == "pocket":
            self.engine = next(iter(self.engine_tiles), "pocket")
        self._voice_sync()

    def _engine_pick(self, key: str):
        self.engine = key
        self._voice_sync()

    def _voice_sync(self):
        own = self.engine == "pocket"
        self.voice_tiles["pocket"].set_active(own)
        self.voice_tiles["other"].set_active(not own)
        self.alt_box.setVisible(not own)
        for k, t in self.engine_tiles.items():
            t.set_active(k == self.engine)
        self._totals()

    def _build_install(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)
        card = QFrame()
        card.setObjectName("setupcard")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(18, 16, 18, 16)
        cv.setSpacing(8)
        self.dl_head = text("", "heading")
        self.dl_bar = Bar(10)
        self.dl_line = text("", "small", wrap=True)
        cv.addWidget(self.dl_head)
        cv.addWidget(self.dl_bar)
        cv.addWidget(self.dl_line)
        v.addWidget(card)
        self.dl_rows_box = QVBoxLayout()
        self.dl_rows_box.setSpacing(8)
        v.addWidget(self._scroll(self.dl_rows_box), 1)
        self.dl_rows = {}
        return w

    def _build_ready(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        v.addWidget(text("Try saying", "micro"))
        self.ready_box = QVBoxLayout()
        self.ready_box.setSpacing(8)
        v.addLayout(self.ready_box)
        v.addStretch()
        v.addWidget(text("You can add or remove features, change her voice and check for updates in Settings.",
                         "faint", wrap=True))
        return w

    # ------------------------------------------------------------------ what was chosen
    def chosen(self) -> list[str]:
        ids = [pid for pid, row in self.rows.items() if row.on()]
        if "voice" not in ids:
            ids.append("voice")                               # her own voice always comes along
        if self.engine != "pocket":
            e = next(e for e in mp.VOICE_ENGINES if e["engine"] == self.engine)
            if e["pack"]:
                ids.append(e["pack"])
        return ids

    def _totals(self):
        if not getattr(self, "rows", None) or self.key() == "install":
            return
        left = sum(mp.size(mp.pack(i), remaining=True) for i in self.chosen())
        free = mp.free_bytes()
        if not left:
            msg = "Nothing to download: everything you've chosen is already here."
        elif left + 300 * (1 << 20) > free:
            msg = (f"<b style='color:{C['bad']}'>{mp.fmt_size(left)} to download, but only {mp.fmt_size(free)} is free.</b> "
                   "Switch something off, or free some space.")
        else:
            msg = f"<b>{mp.fmt_size(left)}</b> to download  ·  {mp.fmt_size(free)} free on this disk"
        self.note.setText(msg)
        self.next.setEnabled(not left or left + 300 * (1 << 20) <= free)

    # ------------------------------------------------------------------ moving between steps
    def key(self) -> str:
        return self.steps[self.i][0]

    def _show(self):
        key = self.key()
        self.stack.setCurrentWidget(self.pages[key])
        for dot, lbl, i in self.step_rows:
            now, past = i == self.i, i < self.i
            lbl.setProperty("now", now)
            lbl.setProperty("past", past)
            ui.repolish(lbl)
            col = C["accent"] if now or past else C["line2"]
            dot.setText("✓" if past else str(i + 1))
            dot.setStyleSheet(
                f"border-radius: 11px; font-size: 12px; font-weight: 700; "
                + (f"background: {col}; color: {C['accent_ink']};" if now or past
                   else f"background: transparent; color: {C['mute']}; border: 1.5px solid {col};"))
        import persona
        name = (self.name.text().strip().split() or [""])[0] if hasattr(self, "name") else persona.user_name()
        heads = {
            "welcome": ("Hello, I'm Delilah.", "I'm a voice assistant that lives on your computer. "
                                               "Setting me up takes a few minutes, most of it downloading."),
            "features": ("What would you like me to do?" if not self.manage else "Delilah's features",
                         "Each feature needs its own model. Switch on the ones you want; I've marked how well each "
                         "will run here."),
            "voice": ("My voice", "My own voice is always installed, because it's part of who I am. "
                                  "You can use a different voice engine if you'd rather."),
            "install": ("Getting everything ready", "Keep this window open. If the connection drops, what has "
                                                    "arrived is kept and the download carries on from there."),
            "ready": (f"I'm ready{', ' + name if name else ''}.", "Say my name, wait for the chime, then ask."),
        }
        self.title.setText(heads[key][0])
        self.sub.setText(heads[key][1])
        self.back.setVisible(self.i > 0 and key not in ("install", "ready"))
        self.next.setEnabled(True)
        self.note.setText("")
        if key == "welcome":
            self.next.setText("Get started")
            self.name.setFocus()
        elif key in ("features", "voice"):
            last_choice = key == "voice"
            self.next.setText("Install" if last_choice else "Continue")
            self._totals()
        elif key == "install":
            self._begin_install()
        elif key == "ready":
            self.next.setText("Start Delilah")
            self._fill_ready()

    def _back(self):
        if self.i > 0:
            self.i -= 1
            self._show()

    def _next(self):
        key = self.key()
        if key == "welcome":
            import persona
            persona.set_user_name(self.name.text())
        elif key == "install":
            st = self.job.state["status"] if self.job else "idle"
            if st == "running":
                return self._cancel_install()
            if st in ("failed", "cancelled"):
                return self._begin_install()
            if self.manage:
                return self._finish()
        elif key == "ready":
            return self._finish()
        if self.i < len(self.steps) - 1:
            self.i += 1
            self._show()

    # ------------------------------------------------------------------ installing
    def _begin_install(self):
        ids = self.chosen()
        mp.set_voice(self.engine)
        self.job = mp.Installer(ids)
        ui.clear_layout(self.dl_rows_box)
        self.dl_rows = {}
        for pid in self.job.ids:
            p = mp.pack(pid)
            row = QFrame()
            row.setObjectName("setuprow")
            h = QHBoxLayout(row)
            h.setContentsMargins(16, 10, 16, 10)
            h.setSpacing(12)
            col = QVBoxLayout()
            col.setSpacing(5)
            col.addWidget(text(p["name"], "body"))
            bar = Bar(5)
            col.addWidget(bar)
            h.addLayout(col, 1)
            state = text("", "faint")
            state.setMinimumWidth(150)
            state.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            h.addWidget(state)
            self.dl_rows_box.addWidget(row)
            self.dl_rows[pid] = (bar, state)
        self.back.hide()
        self.job.start()
        self.timer.start(200)
        self._poll()

    def _cancel_install(self):
        if self.job:
            self.job.cancel()

    def _poll(self):
        if not self.job:
            return
        st = self.job.state
        total, done = st["total"], min(st["done"], st["total"])
        for pid, (bar, lbl) in self.dl_rows.items():
            ps = st["packs"][pid]
            frac = 1.0 if ps["status"] == "done" else (ps["done"] / ps["total"] if ps["total"] else 0.0)
            col = C["good"] if ps["status"] == "done" else C["bad"] if ps["status"] == "failed" else C["accent"]
            bar.set(frac, col)
            lbl.setText({"waiting": "Waiting", "done": "Ready", "failed": "Stopped",
                         "verifying": "Checking the download"}.get(
                ps["status"], f"{mp.fmt_size(ps['done'])} of {mp.fmt_size(ps['total'])}"))
        status = st["status"]
        if status == "running":
            cur = mp.pack(st["current"])["name"] if st["current"] else ""
            self.dl_head.setText(f"Downloading {cur}" if cur else "Starting")
            self.dl_bar.set(done / total if total else 0.0, C["accent"])
            speed = f"{st['speed'] / (1 << 20):.1f} MB a second" if st["speed"] > 1 else "connecting"
            self.dl_line.setText(f"{mp.fmt_size(done)} of {mp.fmt_size(total)}  ·  {speed}  ·  {_span(st['eta'])}"
                                 if total else "Checking what is already here")
            self.next.setText("Pause")
            self.next.setEnabled(True)
            self.note.setText("")
            return
        self.timer.stop()
        if status == "done":
            self.dl_head.setText("Everything is installed")
            self.dl_bar.set(1.0, C["good"])
            self.dl_line.setText("All downloads were checked and are in place." if total else
                                 "Everything you chose was already on this computer.")
            self.next.setText("Done" if self.manage else "Continue")
            self._installed_ok = True
            if not self.manage:
                QTimer.singleShot(700, self._advance_after_install)
        else:
            paused = status == "cancelled"
            self.dl_head.setText("Paused" if paused else "The download stopped")
            self.dl_bar.set(done / total if total else 0.0, C["warn"] if paused else C["bad"])
            self.dl_line.setText("What has arrived is kept. Carry on whenever you like." if paused else st["error"])
            self.next.setText("Carry on" if paused else "Try again")
            self.back.setVisible(True)

    def _advance_after_install(self):
        if self.key() == "install" and self.job and self.job.state["status"] == "done":
            self.i += 1
            self._show()

    # ------------------------------------------------------------------ finishing
    def _fill_ready(self):
        ui.clear_layout(self.ready_box)
        wake = (config.WAKE_PHRASES[0] if getattr(config, "WAKE_PHRASES", None) else "Delilah").capitalize()
        lines = [f"“{wake}, set a timer for ten minutes.”", f"“{wake}, remind me to call Mum at five.”"]
        if mp.installed("brain"):
            lines.append(f"“{wake}, what does this error mean?”  (with some text selected)")
        if mp.installed("meetings"):
            lines.append(f"“{wake}, start recording this meeting.”")
        lines.append(f"“{wake}, open the Hub.”")
        for ln in lines:
            card = QFrame()
            card.setObjectName("setupcard")
            h = QHBoxLayout(card)
            h.setContentsMargins(16, 10, 16, 10)
            h.addWidget(text(ln, "body", wrap=True))
            self.ready_box.addWidget(card)

    def _finish(self):
        import store
        import version
        store.set_setting("setup_done", version.VERSION)
        mp.sync_features()
        self._done = True
        if not self.manage:
            start_assistant()
        self.finished.emit(True)
        self.close()

    def closeEvent(self, e):
        if self.job and self.job.running():
            self.job.cancel()
        if not self._done:
            self.finished.emit(False)
        super().closeEvent(e)


def start_assistant():
    """Start Delilah listening, if she isn't already."""
    from hub_pages.common import assistant_running
    if assistant_running():
        return
    try:
        if sys.platform.startswith("linux"):
            subprocess.Popen(["bash", "-c", f"setsid '{config.BASE}/run.sh' >/dev/null 2>&1 &"], start_new_session=True)
        else:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen([sys.executable, str(config.BASE / "assistant.py")], cwd=str(config.BASE),
                             creationflags=flags, start_new_session=(sys.platform != "win32"))
    except Exception as ex:
        print(f"[setup] couldn't start the assistant: {ex}", flush=True)
