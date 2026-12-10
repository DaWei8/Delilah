"""Delilah Hub: MeetingsPage — Granola-class AI Meeting Notepad, Templates, Ask Chat & `/` Recipes."""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import threading
import time
import urllib.parse

from PyQt6.QtCore import QRectF, Qt, QTimer, QUrl
from PyQt6.QtGui import QColor, QDesktopServices, QPainter
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QFrame, QHBoxLayout, QLineEdit, QMenu, QPlainTextEdit,
    QPushButton, QSizePolicy, QTextBrowser, QVBoxLayout, QWidget,
)

import store
import ui_kit as ui
from ui_kit import C, EmptyState, IconButton, Segmented, text

from hub_pages import kit
from hub_pages.common import Page, run_bg, send_to_delilah
from hub_pages.kit import qc

_STATUS = {
    "recording": ("Recording", "bad"),
    "transcribing": ("Transcribing", "warn"),
    "writing": ("Enhancing notes", "warn"),
    "ready": ("Ready", "good"),
    "failed": ("Failed", "bad"),
}
_SPK_PALETTE = ["#f2b84b", "#34d399", "#a78bfa", "#f472b6", "#fb923c", "#22d3ee"]


def _spk_col(name: str, idx: int | None = None) -> str:
    fixed = {
        "You": "#38bdf8",
        "Them": "#f2b84b",
        "Room": "#34d399",
        "Speaker 1": "#f2b84b",
        "Speaker 2": "#34d399",
        "Speaker 3": "#a78bfa",
        "Speaker 4": "#f472b6",
    }
    if name in fixed:
        return fixed[name]
    seed = sum((i + 1) * ord(ch) for i, ch in enumerate(name or ""))
    return _SPK_PALETTE[seed % len(_SPK_PALETTE)]


class _Doc(QTextBrowser):
    """Auto-height rich text viewer with custom link dispatch (timestamps, tasks, cross-meeting jumps)."""

    def __init__(self, on_link):
        super().__init__()
        self.setOpenLinks(False)
        self.anchorClicked.connect(lambda u: on_link(u.toString()))
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet(f"QTextBrowser {{ background: transparent; color: {C['text']}; border: none; }}")
        self.document().contentsChanged.connect(self._fit)

    def _fit(self):
        w = max(200, self.viewport().width())
        self.document().setTextWidth(w)
        self.setFixedHeight(int(self.document().size().height()) + 10)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()


class _TalkBar(QWidget):
    """Visual horizontal speaker talk-time balance capsule bar (e.g. You 42% · Them 58%)."""

    def __init__(self):
        super().__init__()
        self._parts: list[tuple[str, float, str]] = []
        self.setFixedHeight(10)

    def set_speakers(self, spk: dict[str, int]):
        tot = sum(max(0, v) for v in (spk or {}).values())
        if tot <= 0:
            self._parts = []
            self.setVisible(False)
            return
        self._parts = [(k, v / tot, _spk_col(k, i)) for i, (k, v) in enumerate(spk.items()) if v > 0]
        self.setVisible(True)
        self.update()

    def paintEvent(self, _):
        if not self._parts:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        p.setPen(Qt.PenStyle.NoPen)
        x = 0.0
        gap = 2.0 if len(self._parts) > 1 else 0.0
        avail = max(10.0, w - gap * (len(self._parts) - 1))
        for idx, (_name, frac, col) in enumerate(self._parts):
            seg_w = max(6.0, avail * frac)
            if idx == len(self._parts) - 1:
                seg_w = max(6.0, w - x)
            p.setBrush(qc(col))
            p.drawRoundedRect(QRectF(x, 0.0, seg_w, h), 5.0, 5.0)
            x += seg_w + gap


def _linkify_citations(raw_text: str, default_mid: int | None = None) -> str:
    """Turn `[04:15]` and `[#3 @ 04:15]` in AI answers into clickable audio/meeting links."""
    esc = html.escape(raw_text or "")

    def _parse_sec(ts_str: str) -> float:
        parts = [int(p) for p in ts_str.split(":")]
        if len(parts) == 3:
            return parts[0] * 3600 + parts[1] * 60 + parts[2]
        return parts[0] * 60 + parts[1]

    def _cross_sub(m):
        mid_s, ts_s = m.group(1), m.group(2)
        sec = _parse_sec(ts_s)
        return (
            f"<a href='jump:{mid_s}:{sec:.1f}' style='color:{C['info']}; text-decoration:none; "
            f"font-family:monospace; font-weight:600'>[Meeting #{mid_s} · {ts_s}]</a>"
        )

    def _local_sub(m):
        ts_s = m.group(1)
        sec = _parse_sec(ts_s)
        href = f"play:{sec:.1f}" if default_mid else f"jump:0:{sec:.1f}"
        return (
            f"<a href='{href}' style='color:{C['info']}; text-decoration:none; "
            f"font-family:monospace; font-weight:600'>[{ts_s}]</a>"
        )

    esc = re.sub(r"\[#(\d+)\s*@\s*(\d{1,2}:\d{2}(?::\d{2})?)\]", _cross_sub, esc)
    if default_mid:
        esc = re.sub(r"\[(\d{1,2}:\d{2}(?::\d{2})?)\]", _local_sub, esc)
    return esc.replace("\n", "<br>")


class MeetingsPage(Page):
    title = "Meetings"
    subtitle = (
        "Bot-free AI notepad: jot rough thoughts during calls, pick a meeting template, get instant "
        "enhanced notes with timestamped proof, run /recipes, or ask across your entire meeting history."
    )

    def __init__(self):
        super().__init__()
        import meetings
        self.m = meetings

        # Header actions: Take notes (with template quick-start), Prep Me, Refresh
        start_btn = ui.button("Take notes", "primary", None, ico="record")
        menu = QMenu(start_btn)
        menu.addAction("Online call (my mic + call audio)", lambda: self._start("take notes"))
        menu.addAction("In-person meeting (room mic)", lambda: self._start("take notes in person"))
        tpl_menu = menu.addMenu("Start call with template…")
        for tpl in self.m.list_templates():
            tpl_menu.addAction(tpl["name"], lambda k=tpl["key"]: self._start_with_template(k))
        start_btn.setMenu(menu)
        self.actions.addWidget(start_btn)
        self.prep_btn = ui.button("Prep me", "ghost", self._toggle_prep, ico="calendar")
        self.actions.addWidget(self.prep_btn)
        self.actions.addWidget(IconButton("refresh", "Refresh", lambda: self.refresh(True)))

        # ---- LIVE RECORDING + GRANOLA SCRATCHPAD CARD ------------------------------------
        self.live = QFrame()
        self.live.setObjectName("panel")
        self.live.setStyleSheet(f"QFrame#panel {{ border: 1px solid {ui.rgba(C['bad'], 0.48)}; }}")
        lv = QVBoxLayout(self.live)
        lv.setContentsMargins(18, 14, 18, 14)
        lv.setSpacing(10)

        lh = ui.AdaptiveBox(breakpoint=720, spacing=10)
        lh_left = QHBoxLayout()
        lh_left.setSpacing(10)
        dot = QFrame()
        dot.setFixedSize(10, 10)
        dot.setStyleSheet(f"background: {C['bad']}; border-radius: 5px; border: none;")
        lh_left.addWidget(dot)
        self.live_title = ui.Elided("", "heading")
        lh_left.addWidget(self.live_title, 1)
        self.live_time = text("", "heading")
        lh_left.addWidget(self.live_time)
        lh.box.addLayout(lh_left, 1)

        lh_right = QHBoxLayout()
        lh_right.setSpacing(8)
        self.live_tpl = QComboBox()
        self.live_tpl.setToolTip("Meeting template for AI enhancement")
        for tpl in self.m.list_templates():
            self.live_tpl.addItem(tpl["name"], tpl["key"])
        self.live_tpl.activated.connect(self._on_live_tpl_changed)
        lh_right.addWidget(self.live_tpl)
        lh_right.addWidget(ui.button("Mark", "ghost", lambda: send_to_delilah("mark that"), ico="star"))
        lh_right.addWidget(ui.button("Stop & enhance", "danger", lambda: send_to_delilah("stop taking notes"), ico="stop"))
        lh.box.addLayout(lh_right)
        lv.addWidget(lh)

        lv.addWidget(text("LIVE NOTEPAD · Jot rough shorthand or bullets; Delilah expands them with the transcript", "micro"))
        self.live_jots = QPlainTextEdit()
        self.live_jots.setPlaceholderText(
            "- Jot key numbers, subtle reactions, or action items here while talking…\n"
            "- Your words stay distinct in bold primary ink; AI fills in the surrounding context."
        )
        self.live_jots.setFixedHeight(105)
        self.live_jots.setStyleSheet(
            f"QPlainTextEdit {{ background: {C['bg']}; color: {C['text']}; border: 1px solid {C['line']}; "
            f"border-radius: 10px; padding: 8px 10px; font-size: 13.5px; }}"
        )
        self._live_jot_timer = QTimer(self)
        self._live_jot_timer.setSingleShot(True)
        self._live_jot_timer.setInterval(550)
        self._live_jot_timer.timeout.connect(self._flush_live_jots)
        self.live_jots.textChanged.connect(lambda: self._live_jot_timer.start())
        lv.addWidget(self.live_jots)

        self.live_lines = text("", "small", wrap=True)
        lv.addWidget(self.live_lines)
        self.live.setVisible(False)
        self.body.addWidget(self.live)

        # ---- HOME VIEW -------------------------------------------------------------------
        self.home = QWidget()
        hv = QVBoxLayout(self.home)
        hv.setContentsMargins(0, 0, 0, 0)
        hv.setSpacing(self.body.spacing())

        self.k_count = kit.StatTile("Meetings", "meeting", "accent")
        self.k_time = kit.StatTile("Time in meetings", "clock", "info")
        self.k_actions = kit.StatTile("Action items", "todo", "warn")
        self.k_decisions = kit.StatTile("Decisions", "check", "good")
        hv.addWidget(kit.tile_row(self.k_count, self.k_time, self.k_actions, self.k_decisions, min_col=170))

        # Pre-call "Prep Me" card (toggled via Prep me button)
        self.prep_card, prep_v, _ = kit.panel(
            "Pre-call cheat sheet",
            IconButton("close", "Hide prep", lambda: self.prep_card.setVisible(False), size=28),
        )
        self.prep_doc = _Doc(self._link)
        prep_v.addWidget(self.prep_doc)
        self.prep_card.setVisible(False)
        hv.addWidget(self.prep_card)

        # "Ask Across All Meetings" (Ask Granola global intelligence bar)
        ask_all_card, aav, _ = kit.panel("Ask across all meetings")
        aav.addWidget(text(
            "Search qualitatively across your entire call history — pricing objections, promised dates, feature requests.",
            "small", wrap=True,
        ))
        aa_row = QHBoxLayout()
        aa_row.setSpacing(8)
        self.ask_all_in = QLineEdit()
        self.ask_all_in.setPlaceholderText("Ask anything across past meetings… e.g. “What deadlines or action items are still open?”")
        self.ask_all_in.returnPressed.connect(self._run_ask_all)
        aa_row.addWidget(self.ask_all_in, 1)
        self.ask_all_btn = ui.button("Ask", "primary", self._run_ask_all, ico="spark")
        aa_row.addWidget(self.ask_all_btn)
        aav.addLayout(aa_row)

        aa_chips = ui.FlowGrid(min_col=165, spacing=6)
        for lbl, prompt_q in (
            ("Open commitments", "What commitments and action items were promised recently?"),
            ("Key numbers && budgets", "What figures, budgets, or prices were discussed across meetings?"),
            ("Unresolved questions", "What open questions or risks are still unresolved?"),
        ):
            b = QPushButton(lbl)
            b.setObjectName("chip")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, pq=prompt_q: (self.ask_all_in.setText(pq), self._run_ask_all()))
            aa_chips.add(b)
        aav.addWidget(aa_chips)
        self.ask_all_doc = _Doc(self._link)
        self.ask_all_doc.setVisible(False)
        aav.addWidget(self.ask_all_doc)
        hv.addWidget(ask_all_card)

        # Options panel
        self.opt_btn = ui.button("Options", "ghost", self._toggle_opts, ico="settings")
        opt_box, pv, _ = kit.panel("How Delilah takes notes", self.opt_btn)
        self.summary = text("", "small", wrap=True)
        pv.addWidget(self.summary)
        self.opts = QWidget()
        ov = QVBoxLayout(self.opts)
        ov.setContentsMargins(0, 6, 0, 0)
        ov.setSpacing(10)
        ov.addWidget(ui.divider())
        ov.addWidget(text("Names and words to listen for", "micro"))
        self.vocab = QLineEdit()
        self.vocab.setPlaceholderText("e.g. Tunde, Chioma, Paystack, Dalhousie, naira, OKRs")
        self.vocab.editingFinished.connect(self._save_vocab)
        ov.addWidget(self.vocab)
        ov.addWidget(ui.divider())

        ov.addWidget(text("Note synthesis speed & engine", "micro"))
        cur_mode = (store.get_setting("meeting_model", "") or "fast").strip().lower()
        if cur_mode not in ("instant", "fast", "deep"):
            cur_mode = "fast"
        self.speed_seg = Segmented([
            ("instant", "Instant (Live + 1.5B)"),
            ("fast", "Fast (Live + 3B · Recommended)"),
            ("deep", "Deep (Turbo Re-transcribe + 7B)"),
        ], current=cur_mode)
        self.speed_seg.changed.connect(self._save_speed_mode)
        ov.addWidget(ui.hscroll(self.speed_seg))

        self.switches = {}
        for key, lbl, default in (
            ("speaker_id", "Local Speaker Identity: separate voices by vocal range & voiceprint and remember renamed speakers", True),
            ("offer", "Offer to take notes when a calendar meeting starts or a call begins", True),
            ("auto_stop", "Automatically stop and enhance notes when the call ends", True),
            ("tasks", "Add my action items straight to the Planner", True),
            ("delete_audio", "Granola Privacy Mode: delete audio files once notes are ready (keep transcript & notes only)", False),
        ):
            r = QHBoxLayout()
            r.setSpacing(12)
            sw = ui.ToggleSwitch(self.m.opt(key, default))
            sw.toggled.connect(lambda on, k=key: self._save_opt(k, on))
            self.switches[key] = sw
            r.addWidget(sw)
            r.addWidget(text(lbl, "body", wrap=True), 1)
            ov.addLayout(r)

        ov.addWidget(ui.divider())
        vp_hdr = QHBoxLayout()
        vp_hdr.setSpacing(8)
        vp_hdr.addWidget(text("Saved local voiceprints (100% on-device)", "micro"), 1)
        self.vp_clear_btn = ui.button("Forget all", "ghost", self._clear_all_voiceprints)
        vp_hdr.addWidget(self.vp_clear_btn)
        ov.addLayout(vp_hdr)
        self.vp_box = QVBoxLayout()
        self.vp_box.setContentsMargins(0, 0, 0, 0)
        self.vp_box.setSpacing(6)
        ov.addLayout(self.vp_box)

        self.opts.setVisible(False)
        pv.addWidget(self.opts)
        hv.addWidget(opt_box)

        # Past meetings list
        self.search = ui.SearchField("Find a meeting")
        self.search.setMaximumWidth(240)
        self.search.textChanged.connect(lambda _: self.refresh(True))
        list_card, lpv, self.list_note = kit.panel("Meetings", self.search)
        self.list_box = QVBoxLayout()
        self.list_box.setSpacing(2)
        lpv.addLayout(self.list_box)
        hv.addWidget(list_card)
        self.body.addWidget(self.home)

        # ---- MEETING DETAIL VIEW (GRANOLA NOTEPAD + TEMPLATES + ASK/RECIPES) -------------
        self.detail = QWidget()
        dv = QVBoxLayout(self.detail)
        dv.setContentsMargins(0, 0, 0, 0)
        dv.setSpacing(12)

        top = ui.AdaptiveBox(breakpoint=680, spacing=8)
        back_row = QHBoxLayout()
        back_row.addWidget(ui.button("All meetings", "ghost", self._back, ico="back"))
        back_row.addStretch()
        top.box.addLayout(back_row)
        self.d_actions = QHBoxLayout()
        self.d_actions.setSpacing(6)
        top.box.addLayout(self.d_actions)
        dv.addWidget(top)

        # Header card: title, meta, visual talk-time bar, speaker pills, template switcher
        head = QFrame()
        head.setObjectName("panel")
        hd = QVBoxLayout(head)
        hd.setContentsMargins(18, 16, 18, 14)
        hd.setSpacing(8)
        self.d_title = text("", "title", wrap=True)
        hd.addWidget(self.d_title)
        self.d_meta = text("", "small", wrap=True)
        hd.addWidget(self.d_meta)
        self.talk_bar = _TalkBar()
        hd.addWidget(self.talk_bar)
        self.spk_lbl = _Doc(self._link)
        hd.addWidget(self.spk_lbl)
        self.d_status = text("", "small", wrap=True)
        hd.addWidget(self.d_status)

        tpl_row = QHBoxLayout()
        tpl_row.setSpacing(8)
        tpl_row.addWidget(text("Template:", "micro"))
        self.tpl_bar_holder = QHBoxLayout()
        self.tpl_bar_holder.setContentsMargins(0, 0, 0, 0)
        tpl_row.addLayout(self.tpl_bar_holder, 1)
        tpl_row.addWidget(ui.button("+ Template", "ghost", self._new_custom_template))
        hd.addLayout(tpl_row)
        dv.addWidget(head)

        # Horizontal view selector (never wraps vertically)
        self.view_seg = Segmented([
            ("all", "Notepad & Enhanced"),
            ("jots", "My Jots Only"),
            ("chat", "Ask & /Recipes"),
            ("transcript", "Transcript"),
        ], current="all")
        self.view_seg.changed.connect(self._apply_detail_view)
        dv.addWidget(ui.hscroll(self.view_seg))

        # 1) Human Jots Scratchpad card ("Jot + Enhance")
        self.enhance_btn = ui.button("Enhance with AI", "primary", self._re_enhance_current, ico="spark")
        self.jots_card, jv, self.jots_note = kit.panel("My Jots (Human Notes)", self.enhance_btn)
        self.detail_jots = QPlainTextEdit()
        self.detail_jots.setPlaceholderText(
            "- Add or refine your own rough bullets, observations, or numbers here…\n"
            "- Click 'Enhance with AI' to weave them into the structured notes without re-transcribing."
        )
        self.detail_jots.setFixedHeight(115)
        self.detail_jots.setStyleSheet(
            f"QPlainTextEdit {{ background: {C['bg']}; color: {C['text']}; border: 1px solid {C['line']}; "
            f"border-radius: 10px; padding: 8px 10px; font-size: 13.5px; }}"
        )
        self._detail_jot_timer = QTimer(self)
        self._detail_jot_timer.setSingleShot(True)
        self._detail_jot_timer.setInterval(600)
        self._detail_jot_timer.timeout.connect(self._flush_detail_jots)
        self.detail_jots.textChanged.connect(lambda: self._detail_jot_timer.start())
        jv.addWidget(self.detail_jots)
        dv.addWidget(self.jots_card)

        # 2) AI-Enhanced Structured Notes card
        self.notes_card = QFrame()
        self.notes_card.setObjectName("panel")
        nv = QVBoxLayout(self.notes_card)
        nv.setContentsMargins(18, 14, 18, 16)
        self.notes_doc = _Doc(self._link)
        nv.addWidget(self.notes_doc)
        dv.addWidget(self.notes_card)

        # 3) "Ask This Meeting" & Granola `/` Recipes card
        chat_acts = QHBoxLayout()
        chat_acts.setSpacing(6)
        chat_acts.addWidget(ui.button("Copy last", "ghost", self._copy_last_chat, ico="copy"))
        chat_acts.addWidget(ui.button("+ Recipe", "ghost", self._new_custom_recipe))
        chat_acts.addWidget(IconButton("trash", "Clear chat history", self._clear_meeting_chat, size=30))
        chat_hdr_w = QWidget()
        chat_hdr_w.setLayout(chat_acts)
        self.chat_card, cv, _ = kit.panel("Ask this meeting & /Recipes", chat_hdr_w)
        self.recipe_box = QVBoxLayout()
        self.recipe_box.setContentsMargins(0, 0, 0, 0)
        cv.addLayout(self.recipe_box)

        ask_row = QHBoxLayout()
        ask_row.setSpacing(8)
        self.ask_in = QLineEdit()
        self.ask_in.setPlaceholderText("Ask about this meeting, or type /followup, /coach, /prd, /prep, /whatsapp…")
        self.ask_in.returnPressed.connect(self._run_meeting_ask)
        ask_row.addWidget(self.ask_in, 1)
        self.ask_btn = ui.button("Run", "primary", self._run_meeting_ask, ico="send")
        ask_row.addWidget(self.ask_btn)
        cv.addLayout(ask_row)
        self.chat_doc = _Doc(self._link)
        cv.addWidget(self.chat_doc)
        dv.addWidget(self.chat_card)

        # 4) Full Timestamped Transcript card
        self.find = ui.SearchField("Find in transcript")
        self.find.setMaximumWidth(260)
        self.find.returnPressed.connect(self._find)
        self.tr_card, tv, _ = kit.panel("Transcript", self.find)
        self.tr_doc = _Doc(self._link)
        tv.addWidget(self.tr_doc)
        dv.addWidget(self.tr_card)

        self.detail.setVisible(False)
        self.body.addWidget(self.detail)
        self.body.addStretch()

        self._sel: int | None = None
        self._live_mid: int | None = None
        self._loading_jots = False
        self._sig = None
        self._d_sig = None
        self._tpl_seg: Segmented | None = None
        self._last_chat_answer = ""
        self.vocab.setText(self._get_vocab())
        self._rebuild_recipe_chips()
        self._rebuild_voiceprints()

    # ---- options & templates -------------------------------------------------------------
    def _get_vocab(self) -> str:
        return store.get_setting("meeting_vocab", "") or ""

    def _save_vocab(self):
        store.set_setting("meeting_vocab", " ".join(self.vocab.text().split()))
        self._update_summary()

    def _save_opt(self, key: str, on: bool):
        store.set_setting(f"meeting_{key}", "1" if on else "0")
        self._update_summary()

    def _save_speed_mode(self, mode_key: str):
        store.set_setting("meeting_model", mode_key)
        self._update_summary()

    def _toggle_opts(self):
        show = not self.opts.isVisible()
        if show:
            self._rebuild_voiceprints()
        self.opts.setVisible(show)
        self.opt_btn.setText("Done" if show else "Options")

    def _rebuild_voiceprints(self):
        ui.clear_layout(self.vp_box)
        profiles = self.m.speaker_profiles()
        self.vp_clear_btn.setVisible(len(profiles) >= 2)
        if not profiles:
            self.vp_box.addWidget(text(
                "No voiceprints saved yet. Click any speaker name (e.g. Speaker 1) in a meeting transcript "
                "to rename them — Delilah saves their local voiceprint and recognizes them automatically next time.",
                "small", wrap=True,
            ))
            return
        grid = ui.FlowGrid(min_col=215, spacing=6, even=False)
        for p in profiles:
            nm = p["name"]
            f0_s = f" · ~{int(round(p['f0_hz']))} Hz" + (f" ({p['range']})" if p.get("range") else "") if p.get("f0_hz", 0) > 40 else ""
            mc = p.get("meetings_count", 1)
            lbl = f"● {nm}{f0_s} · {mc} mtg{'s' if mc != 1 else ''}   ✕"
            btn = QPushButton(lbl)
            btn.setObjectName("chip")
            btn.setToolTip(f"Click to forget local voiceprint for {nm}")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, target=nm: self._forget_voiceprint(target))
            grid.add(btn)
        self.vp_box.addWidget(grid)

    def _forget_voiceprint(self, name: str):
        if ui.Confirm.ask(self, f"Forget {name}'s voiceprint?",
                          f"Delilah will remove {name}'s saved voice vector from this computer."):
            self.m.forget_speaker_profile(name)
            self._rebuild_voiceprints()
            self._update_summary()
            self.toast(f"Forgot local voiceprint for {name}.")

    def _clear_all_voiceprints(self):
        if ui.Confirm.ask(self, "Forget all saved voiceprints?",
                          "All locally learned speaker voiceprints will be removed from this computer."):
            self.m.clear_speaker_profiles()
            self._rebuild_voiceprints()
            self._update_summary()
            self.toast("Cleared all saved voiceprints.")

    def _update_summary(self):
        bits = ["Offers on call start" if self.m.opt("offer") else "Manual start"]
        if self.m.opt("speaker_id", True):
            n_vp = len(self.m.speaker_profiles())
            bits.append(f"Local Speaker ID ({n_vp} voiceprint{'s' if n_vp != 1 else ''})" if n_vp else "Local Speaker ID")
        if self.m.opt("tasks"):
            bits.append("action items → Planner")
        mode = (store.get_setting("meeting_model", "") or "fast").strip().lower()
        bits.append({"instant": "Instant 1.5B", "deep": "Deep Turbo + 7B"}.get(mode, "Fast Live + 3B"))
        if self.m.opt("delete_audio", False):
            bits.append("privacy: transcript-only (audio auto-deleted)")
        n = len([w for w in self._get_vocab().split(",") if w.strip()])
        if n:
            bits.append(f"{n} custom term{'s' if n != 1 else ''}")
        self.summary.setText("  ·  ".join(bits))

    def _start(self, cmd: str):
        if send_to_delilah(cmd):
            self.toast("Recording started — jot rough bullets in the Live Notepad above.")
            self.refresh(True)
        else:
            self.toast("Delilah isn't running. Start her, then try again.")

    def _start_with_template(self, tpl_key: str):
        store.set_setting("meeting_default_template", tpl_key)
        if send_to_delilah("take notes"):
            QTimer.singleShot(450, lambda: self._apply_pending_default_tpl(tpl_key))
            self.toast(f"Started notes with {self.m.get_template(tpl_key)['name']} template.")
            self.refresh(True)
        else:
            self.toast("Delilah isn't running. Start her, then try again.")

    def _apply_pending_default_tpl(self, tpl_key: str):
        rows = self.m.all_meetings(3)
        rec = next((r for r in rows if r["status"] == "recording"), None)
        if rec:
            self.m.set_meeting_template(rec["id"], tpl_key)
            self.refresh(True)

    def _on_live_tpl_changed(self, idx: int):
        key = self.live_tpl.itemData(idx)
        if self._live_mid and key:
            self.m.set_meeting_template(self._live_mid, str(key))
            self.toast(f"Template set to {self.live_tpl.currentText()}.")

    def _flush_live_jots(self):
        if self._loading_jots or not self._live_mid:
            return
        txt = self.live_jots.toPlainText()
        self._check_slash_template_shortcut(self._live_mid, txt, is_live=True)
        self.m.save_user_notes(self._live_mid, txt)

    def _flush_detail_jots(self):
        if self._loading_jots or not self._sel:
            return
        txt = self.detail_jots.toPlainText()
        self._check_slash_template_shortcut(self._sel, txt, is_live=False)
        self.m.save_user_notes(self._sel, txt)
        self.jots_note.setText("Saved")

    def _check_slash_template_shortcut(self, mid: int, txt: str, is_live: bool):
        """Granola `/` shortcut inside notepad: typing `/sales` or `/1:1` on a line switches the template."""
        aliases = {
            "/general": "general", "/1:1": "one_on_one", "/1on1": "one_on_one",
            "/sales": "sales_discovery", "/client": "sales_discovery", "/interview": "interview",
            "/standup": "standup_sprint", "/sprint": "standup_sprint", "/prd": "product_prd",
            "/product": "product_prd", "/lecture": "lecture_study", "/study": "lecture_study",
        }
        for line in txt.splitlines():
            tok = line.strip().lower()
            if tok in aliases:
                tkey = aliases[tok]
                cleaned = "\n".join(l for l in txt.splitlines() if l.strip().lower() != tok)
                self._loading_jots = True
                try:
                    editor = self.live_jots if is_live else self.detail_jots
                    editor.setPlainText(cleaned)
                finally:
                    self._loading_jots = False
                self.m.set_meeting_template(mid, tkey)
                self.toast(f"Switched template to {self.m.get_template(tkey)['name']}.")
                if not is_live and self._tpl_seg and tkey in self._tpl_seg.buttons:
                    self._tpl_seg.select(tkey)
                break

    # ---- Pre-call "Prep Me" & Cross-Meeting Ask ------------------------------------------
    def _toggle_prep(self):
        if self.prep_card.isVisible():
            self.prep_card.setVisible(False)
            return
        self._render_prep(self.m.prep_brief(include_calendar=False))
        self.prep_card.setVisible(True)
        run_bg(lambda: self.m.prep_brief(include_calendar=True), self._render_prep)

    def _render_prep(self, info):
        if not isinstance(info, dict):
            return
        h = ["<div style='font-size:13.5px; line-height:150%'>"]
        up = info.get("upcoming")
        if up:
            st = dt.datetime.fromtimestamp(up["start"]).strftime("%H:%M")
            h.append(f"<p style='margin:0 0 8px 0'><b>Next on calendar:</b> {html.escape(up.get('title', 'Meeting'))} at {st}</p>")
        if info.get("open_tasks"):
            h.append("<p style='margin:6px 0 3px 0'><b>Open meeting tasks in Planner:</b></p><ul style='margin:0 0 8px 0'>")
            for t in info["open_tasks"]:
                h.append(f"<li>{html.escape(t['title'])}</li>")
            h.append("</ul>")
        if info.get("questions"):
            h.append("<p style='margin:6px 0 3px 0'><b>Unresolved questions from recent calls:</b></p><ul style='margin:0 0 8px 0'>")
            for q in info["questions"]:
                h.append(
                    f"<li>{html.escape(q['text'])} "
                    f"<a href='jump:{q['mid']}:{q['t']:.1f}' style='color:{C['info']}; text-decoration:none; font-family:monospace'>"
                    f"[{html.escape(q['meeting'][:24])} · {self.m.fmt_t(q['t'])}]</a></li>"
                )
            h.append("</ul>")
        if info.get("decisions"):
            h.append("<p style='margin:6px 0 3px 0'><b>Recent decisions:</b></p><ul style='margin:0'>")
            for d in info["decisions"]:
                h.append(
                    f"<li>{html.escape(d['text'])} "
                    f"<a href='jump:{d['mid']}:{d['t']:.1f}' style='color:{C['info']}; text-decoration:none; font-family:monospace'>"
                    f"[{html.escape(d['meeting'][:24])} · {self.m.fmt_t(d['t'])}]</a></li>"
                )
            h.append("</ul>")
        if len(h) == 1:
            h.append(f"<p style='color:{C['mute']}'>No past meeting decisions or open meeting tasks yet.</p>")
        h.append("</div>")
        self.prep_doc.setHtml("".join(h))

    def _run_ask_all(self):
        q = self.ask_all_in.text().strip()
        if not q:
            return
        self.ask_all_btn.setEnabled(False)
        self.ask_all_btn.setText("Searching…")
        self.ask_all_doc.setVisible(True)
        self.ask_all_doc.setHtml(f"<p style='color:{C['mute']}'>Searching across your meeting library…</p>")

        def _work():
            return self.m.ask_meetings(q, mid=None)

        def _done(res):
            self.ask_all_btn.setEnabled(True)
            self.ask_all_btn.setText("Ask")
            ans = (res or {}).get("answer") if isinstance(res, dict) else str(res)
            self.ask_all_doc.setHtml(
                f"<div style='font-size:13.5px; line-height:150%; padding-top:6px'>"
                f"{_linkify_citations(ans or 'No answer.', None)}</div>"
            )

        run_bg(_work, _done)

    # ---- list & live refresh (zero N+1 queries) ------------------------------------------
    def refresh(self, force: bool = False):
        m = self.m
        rows = m.all_meetings(100)
        rec = next((r for r in rows if r["status"] == "recording"), None)
        busy = [(r["id"], r["status"], round(r["progress"] or 0, 2)) for r in rows if r["status"] != "ready"]
        sig = (
            len(rows), tuple(busy), rows[0]["id"] if rows else 0,
            tuple((r["title"], r.get("template"), r.get("has_jots"), r.get("n_decisions"), r.get("n_actions")) for r in rows[:25]),
        )
        self._live(rec)
        if self._sel is not None:
            self._show_detail(self._sel, force)
            if sig == self._sig and not force:
                return
        if sig == self._sig and not force:
            return
        self._sig = sig
        self._update_summary()

        week = time.time() - 7 * 86400
        mins = sum(((r["ended"] or time.time()) - r["started"]) / 60 for r in rows)
        wk = [r for r in rows if r["started"] >= week]
        self.k_count.set(str(len(rows)), f"{len(wk)} in the last 7 days" if wk else "None in the last 7 days")
        self.k_time.set(
            f"{int(mins // 60)} h {int(mins % 60)} min" if mins >= 60 else f"{int(mins)} min",
            f"About {int(mins / len(rows))} min each" if rows else "Nothing recorded yet",
        )
        n_act = sum(r.get("n_actions", 0) for r in rows)
        n_dec = sum(r.get("n_decisions", 0) for r in rows)
        self.k_actions.set(str(n_act), "Synced to Planner" if m.opt("tasks") else "Not added to Planner")
        self.k_decisions.set(str(n_dec), "Timestamp-linked to audio")

        ui.clear_layout(self.list_box)
        q = self.search.text().strip().lower()
        shown = [r for r in rows if not q or q in (r["title"] or "").lower()]
        self.list_note.setText(f"{len(shown)} of {len(rows)}" if q else "")
        if not shown:
            self.list_box.addWidget(EmptyState(
                "meeting", "No meeting matches that" if rows else "No meetings yet",
                "Try another word from the title, or use 'Ask across all meetings' above." if rows else
                "Press 'Take notes' above (or say 'Delilah, take notes') to open the live AI notepad.",
            ))
            return
        months: dict[str, list[dict]] = {}
        for r in shown:
            months.setdefault(dt.datetime.fromtimestamp(r["started"]).strftime("%B %Y"), []).append(r)
        for name, grp in months.items():
            h = QHBoxLayout()
            h.setContentsMargins(8, 10, 8, 0)
            h.setSpacing(8)
            h.addWidget(text(name, "micro"))
            h.addWidget(text(str(len(grp)), "faint"))
            h.addStretch()
            self.list_box.addLayout(h)
            lst = kit.ItemList(col_w=70)
            lst.set_rows([self._row(r) for r in grp])
            lst.clicked.connect(self._open)
            lst.action.connect(self._row_action)
            self.list_box.addWidget(lst)

    def _live(self, rec: dict | None):
        self.live.setVisible(rec is not None)
        if rec is None:
            self._live_mid = None
            return
        if self._live_mid != rec["id"]:
            self._live_mid = rec["id"]
            self._loading_jots = True
            try:
                self.live_jots.setPlainText(self.m.get_user_notes(rec["id"]))
                idx = self.live_tpl.findData(rec.get("template") or "general")
                if idx >= 0:
                    self.live_tpl.setCurrentIndex(idx)
            finally:
                self._loading_jots = False
        el = int(time.time() - rec["started"])
        self.live_title.setText(f"Taking notes · {rec['title']}")
        self.live_time.setText(f"{el // 60}:{el % 60:02d}")
        ls = self.m.lines(rec["id"], "live")[-3:]
        self.live_lines.setText(
            "\n".join(f"{x['speaker']}: {x['text']}" for x in ls)
            or "Live captions appear here every 7 seconds…"
        )

    def _row(self, r: dict) -> dict:
        start = dt.datetime.fromtimestamp(r["started"])
        dur = int(((r["ended"] or time.time()) - r["started"]) // 60)
        tpl_name = self.m.get_template(r.get("template", "general"))["name"]
        bits = [f"{start:%a} {start.day} {start:%b, %H:%M}", f"{dur} min", "Call" if r["mode"] == "online" else "In person"]
        if r.get("template", "general") != "general":
            bits.append(tpl_name)
        if r.get("has_jots"):
            bits.append("✎ Your jots")
        st, pill = r["status"], None
        if st == "ready":
            d, a = r.get("n_decisions", 0), r.get("n_actions", 0)
            bits += [f"{d} decision{'s' if d != 1 else ''}", f"{a} action{'s' if a != 1 else ''}"]
        else:
            lbl, tone = _STATUS.get(st, (st, "dim"))
            if st in ("transcribing", "writing"):
                lbl = f"{r['stage'] or lbl} {int(100 * (r['progress'] or 0))}%"
            pill = (lbl, tone)
            if st == "failed" and r["error"]:
                bits.append(r["error"])
        acts = [("trash", "Delete this meeting", "del")]
        if st == "ready":
            acts = [("copy", "Copy Markdown notes", "copy"), ("edit", "Rename", "rename")] + acts
        return {
            "title": r["title"], "sub": "  ·  ".join(bits), "data": r["id"], "pill": pill, "actions": acts,
            "icon": "record" if r["mode"] == "online" else "meeting",
            "color": {"ready": "accent", "failed": "bad", "recording": "bad"}.get(st, "warn"),
            "right": f"{start.day} {start:%b}", "tip": "Open Granola notepad, recipes & transcript",
        }

    def _row_action(self, key: str, mid):
        if key == "copy":
            self._copy(mid)
        elif key == "rename":
            self._rename(mid)
        elif ui.Confirm.ask(self, "Delete this meeting?", "The recording, transcript and notes are removed for good."):
            self.m.delete(mid)
            self.toast("Meeting deleted.")
            self.refresh(True)

    # ---- Meeting Detail View -------------------------------------------------------------
    def _open(self, mid: int):
        self._sel = mid
        self._d_sig = None
        self.find.clear()
        self.home.setVisible(False)
        self.detail.setVisible(True)
        self._load_detail_jots(mid)
        self._show_detail(mid, True)

    def _load_detail_jots(self, mid: int):
        self._loading_jots = True
        try:
            self.detail_jots.setPlainText(self.m.get_user_notes(mid))
            self.jots_note.setText("")
        finally:
            self._loading_jots = False

    def _back(self):
        self.m.stop_playback()
        self._sel = None
        self.detail.setVisible(False)
        self.home.setVisible(True)
        self.refresh(True)

    def _apply_detail_view(self, vkey: str):
        self.jots_card.setVisible(vkey in ("all", "jots"))
        self.notes_card.setVisible(vkey in ("all",))
        self.chat_card.setVisible(vkey in ("all", "chat"))
        self.tr_card.setVisible(vkey in ("all", "transcript"))

    def _rebuild_template_switcher(self, current_tpl: str):
        ui.clear_layout(self.tpl_bar_holder)
        opts = [(t["key"], t["name"]) for t in self.m.list_templates()]
        cur = current_tpl if any(k == current_tpl for k, _ in opts) else "general"
        seg = Segmented(opts, current=cur)
        seg.changed.connect(self._switch_detail_template)
        self._tpl_seg = seg
        self.tpl_bar_holder.addWidget(ui.hscroll(seg))

    def _switch_detail_template(self, tpl_key: str):
        if not self._sel:
            return
        self._flush_detail_jots()
        tpl_name = self.m.get_template(tpl_key)["name"]
        self.toast(f"Re-formatting notes as '{tpl_name}' (keeping transcript)…")
        self.m.reformat_notes(self._sel, template_key=tpl_key)
        self._show_detail(self._sel, True)

    def _re_enhance_current(self):
        if not self._sel:
            return
        self._flush_detail_jots()
        mt = self.m.get(self._sel) or {}
        self.toast("Weaving your jots into the enhanced notes…")
        self.m.reformat_notes(self._sel, template_key=mt.get("template") or "general")
        self._show_detail(self._sel, True)

    def _rebuild_recipe_chips(self):
        ui.clear_layout(self.recipe_box)
        grid = ui.FlowGrid(min_col=205, spacing=6, even=False)
        for r in self.m.list_recipes():
            btn = QPushButton(f"/{r['slug']} · {r['name']}")
            btn.setObjectName("chip")
            btn.setToolTip(r["desc"])
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, s=r["slug"]: self._trigger_recipe(s))
            grid.add(btn)
        self.recipe_box.addWidget(grid)

    def _show_detail(self, mid: int, force: bool = False):
        mt = self.m.get(mid)
        if not mt:
            self._back()
            return
        sig = (
            mt["status"], round(mt["progress"] or 0, 2), mt["title"],
            mt.get("template"), len(json.dumps(mt.get("notes") or {})),
        )
        if sig == self._d_sig and not force:
            if mt["status"] == "recording":
                self._render_transcript(mt)
            return
        self._d_sig = sig

        start = dt.datetime.fromtimestamp(mt["started"])
        dur = int(((mt["ended"] or time.time()) - mt["started"]) // 60)
        n = mt["notes"] or {}
        tpl_lbl = n.get("template_name") or self.m.get_template(mt.get("template", "general"))["name"]
        has_audio = self.m.audio_file(mid) is not None

        self.d_title.setText(mt["title"])
        self.d_meta.setText(
            f"{start:%A} {start.day} {start:%B %Y, %H:%M}  ·  {dur} min  ·  "
            f"{'Online call' if mt['mode'] == 'online' else 'In person'}  ·  {tpl_lbl}"
            + ("" if has_audio else "  ·  Transcript-only (audio purged)")
        )

        spk = n.get("speakers") or {}
        self.talk_bar.set_speakers(spk)
        if spk:
            smeta = self.m.speaker_meta(mid)
            tot_s = max(1, sum(spk.values()))
            pills = []
            for idx, (k, secs) in enumerate(spk.items()):
                col = _spk_col(k, idx)
                pct = round(100 * secs / tot_s)
                meta_k = smeta.get(k) or {}
                badge = f" <span style='color:{C['good']}' title='Local voiceprint saved'>✓</span>" if meta_k.get("enrolled") else ""
                ptag = f" · ~{int(round(meta_k['f0_hz']))} Hz" if meta_k.get("f0_hz", 0) > 40 else ""
                pills.append(
                    f"<a href='spk:{html.escape(k)}' style='color:{col}; text-decoration:none'>"
                    f"<b>● {html.escape(k)}</b></a>{badge} "
                    f"<span style='color:{C['mute']}'>{pct}% ({self.m.fmt_t(secs)}{ptag})</span>"
                )
            hint_lbl = "(click speaker to rename && save voiceprint)" if self.m.opt("speaker_id", True) else "(click speaker to rename)"
            self.spk_lbl.setVisible(True)
            self.spk_lbl.setHtml(
                f"<div style='font-size:12.5px'>" + "&nbsp;&nbsp;·&nbsp;&nbsp;".join(pills) +
                f"&nbsp;&nbsp;<span style='color:{C['mute']}'>{hint_lbl.replace('&&', '&amp;')}</span></div>"
            )
        else:
            self.spk_lbl.setVisible(False)

        self._rebuild_template_switcher(mt.get("template") or "general")

        st = mt["status"]
        if st in ("transcribing", "writing"):
            self.d_status.setText(f"{mt['stage'] or 'Working'}: {int(100 * (mt['progress'] or 0))}% done…")
        elif st == "failed":
            self.d_status.setText(f"Error: {mt['error']}. Use ⋮ → Re-enhance notes to retry.")
        elif st == "recording":
            self.d_status.setText("Recording live. Captions update automatically below.")
        else:
            self.d_status.setText("")
        self.d_status.setVisible(bool(self.d_status.text()))

        ui.clear_layout(self.d_actions)
        acts = []
        if has_audio:
            acts += [
                ("play", "Play audio from start", lambda: self._play_at(mid, 0.0)),
                ("pause", "Stop audio playback", self.m.stop_playback),
            ]
        acts += [
            ("copy", "Copy Markdown notes", lambda: self._copy(mid)),
            ("export", "Open Markdown file", lambda: self._export(mid)),
            ("mail", "Draft follow-up email", lambda: self._email(mid)),
            ("edit", "Rename meeting", lambda: self._rename(mid)),
        ]
        for ico, tip, cb in acts:
            self.d_actions.addWidget(IconButton(ico, tip, cb, size=36))
        more_items = [
            ("Re-enhance notes (fast, keep transcript)", self._re_enhance_current),
            ("Deep re-transcribe audio", lambda: self._rewrite(mid, deep=True)),
            None,
            ("Delete this meeting", lambda: self._delete(mid), True),
        ]
        self.d_actions.addWidget(ui.overflow_menu(self, more_items))

        self._render_notes(mt)
        self._render_chat_history(mid)
        self._render_transcript(mt)
        self._apply_detail_view(self.view_seg.current or "all")

    def _render_notes(self, mt: dict):
        n = mt["notes"] or {}
        fmt = self.m.fmt_t
        mute, acc, txt_col = C["mute"], C["info"], C["text"]
        has_audio = self.m.audio_file(mt["id"]) is not None

        def ts(t):
            val = float(t or 0)
            if has_audio:
                return f"<a href='play:{val:.1f}' style='color:{acc}; text-decoration:none; font-family:monospace'>{fmt(val)}</a>"
            return f"<span style='color:{mute}; font-family:monospace'>{fmt(val)}</span>"

        def esc(x):
            return html.escape(str(x or ""))

        h = ["<div style='font-size:14px; line-height:155%'>"]
        if mt["status"] != "ready" and not n:
            h.append(f"<p style='color:{mute}'>Enhanced notes will appear here as soon as Delilah finishes.</p></div>")
            self.notes_doc.setHtml("".join(h))
            return

        if n.get("overview"):
            h.append(f"<h3 style='margin:0 0 6px 0'>Overview</h3><p style='margin-top:0'>{esc(n['overview'])}</p>")

        # Granola signature visual distinction: Your human jots in bold primary ink + AI transcript expansion in soft gray!
        if n.get("human_enhanced"):
            h.append("<h3 style='margin:16px 0 6px 0'>Your Notes · AI-Enhanced</h3>")
            h.append("<table width='100%' cellspacing='0' cellpadding='5'>")
            for x in n["human_enhanced"]:
                exp = (
                    f"<div style='color:{mute}; font-size:13px; margin-top:2px'>{esc(x['expanded'])}</div>"
                    if x.get("expanded") else ""
                )
                badge = (
                    f"<span style='background:{ui.rgba(C['accent'], 0.16)}; color:{C['accent']}; "
                    f"font-size:10.5px; font-weight:700; padding:1px 6px; border-radius:6px'>YOUR JOT</span>&nbsp; "
                )
                h.append(
                    f"<tr><td width='58' valign='top'>{ts(x.get('t', 0))}</td>"
                    f"<td valign='top'>{badge}<b style='color:{txt_col}'>{esc(x.get('jot'))}</b>{exp}</td></tr>"
                )
            h.append("</table>")

        def block(title, items, render):
            if not items:
                return
            h.append(f"<h3 style='margin:16px 0 6px 0'>{title}</h3><table width='100%' cellspacing='0' cellpadding='4'>")
            for i, it in enumerate(items):
                h.append(f"<tr><td width='58' valign='top'>{ts(it.get('t', 0))}</td><td valign='top'>{render(i, it)}</td></tr>")
            h.append("</table>")

        def action(i, a):
            owner = esc(a.get("owner"))
            col = _spk_col(a.get("owner") or "")
            due = f" <span style='color:{mute}'>· {esc(a['due'])}</span>" if a.get("due") else ""
            added = (
                f" <span style='color:{C['good']}'>· in Planner</span>" if a.get("task_id")
                else f" <a href='task:{i}' style='color:{acc}; text-decoration:none'>· + Planner</a>"
            )
            return f"<b style='color:{col}'>{owner}</b>&nbsp; {esc(a.get('task'))}{due}{added}"

        block("Decisions", n.get("decisions"), lambda _i, d: esc(d["text"]))
        block("Action items", n.get("actions"), action)
        block("Facts &amp; figures", n.get("facts"), lambda _i, f: esc(f["text"]))
        block("Open questions", n.get("questions"), lambda _i, q: esc(q["text"]))
        block(
            "Moments you marked", n.get("highlights"),
            lambda _i, x: (f"<b>{esc(x['note'])}</b><br>" if x.get("note") else "")
            + f"<span style='color:{mute}'>{esc(x.get('said'))}</span>",
        )
        if n.get("sections"):
            h.append("<h3 style='margin:16px 0 6px 0'>Structured Notes</h3>")
            for s_ in n["sections"]:
                h.append(f"<p style='margin:10px 0 2px 0'><b>{esc(s_['topic'])}</b>&nbsp; {ts(s_['t'])}</p><ul style='margin-top:2px'>")
                pts = s_["points"] if isinstance(s_["points"], list) else [s_["points"]]
                h += [f"<li style='color:{C['dim']}'><span style='color:{txt_col}'>{esc(p)}</span></li>" for p in pts]
                h.append("</ul>")
        tip_txt = "Click any timestamp to hear that exact moment." if has_audio else "Timestamps match the transcript below."
        h.append(f"<p style='color:{mute}; font-size:12px; margin-top:12px'>{tip_txt}</p></div>")
        self.notes_doc.setHtml("".join(h))

    # ---- Ask This Meeting & `/` Recipes --------------------------------------------------
    def _render_chat_history(self, mid: int):
        hist = self.m.chat_history(mid, limit=20)
        if not hist:
            self._last_chat_answer = ""
            self.chat_doc.setHtml(
                f"<p style='color:{C['mute']}; font-size:13px'>"
                "Click a <b>/recipe</b> chip above (follow-up email, coaching, PRD, WhatsApp recap) or ask any question "
                "grounded in this meeting's transcript.</p>"
            )
            return
        blocks = ["<div style='font-size:13.5px; line-height:152%'>"]
        for msg in hist:
            if msg["role"] == "user":
                blocks.append(
                    f"<p style='margin:10px 0 3px 0; color:{C['accent']}'><b>You:</b> {html.escape(msg['text'])}</p>"
                )
            else:
                self._last_chat_answer = msg["text"]
                blocks.append(
                    f"<div style='margin:0 0 10px 0; padding:8px 12px; background:{ui.rgba(C['field'], 0.6)}; "
                    f"border-radius:10px'>{_linkify_citations(msg['text'], mid)}</div>"
                )
        blocks.append("</div>")
        self.chat_doc.setHtml("".join(blocks))

    def _trigger_recipe(self, slug: str):
        self.ask_in.setText(f"/{slug}")
        self._run_meeting_ask()

    def _run_meeting_ask(self):
        if not self._sel:
            return
        q = self.ask_in.text().strip()
        if not q:
            return
        mid = self._sel
        self.ask_in.clear()
        self.ask_btn.setEnabled(False)
        self.ask_btn.setText("Working…")
        self.chat_doc.setHtml(f"<p style='color:{C['mute']}'>Running “{html.escape(q)}” against meeting notes & transcript…</p>")

        def _work():
            return self.m.ask_meetings(q, mid=mid)

        def _done(_res):
            self.ask_btn.setEnabled(True)
            self.ask_btn.setText("Run")
            if self._sel == mid:
                self._render_chat_history(mid)

        run_bg(_work, _done)

    def _copy_last_chat(self):
        if not self._last_chat_answer:
            self.toast("Run a /recipe or question first.")
            return
        QApplication.clipboard().setText(self._last_chat_answer)
        self.toast("Copied recipe / answer to clipboard.")

    def _clear_meeting_chat(self):
        if not self._sel:
            return
        self.m.clear_chat(self._sel)
        self._render_chat_history(self._sel)
        self.toast("Cleared meeting chat.")

    def _new_custom_template(self):
        vals = ui.FormDialog.ask(
            self,
            "New Meeting Template",
            [
                ("name", "Template name", "e.g. Investor Update, Design Critique", False, ""),
                ("secs", "Section headings (comma-separated)", "e.g. Context, Key Feedback, Risks, Next Steps", False, ""),
                ("focus", "AI instructions / focus", "e.g. Emphasize metrics, objections, and concrete design trade-offs", False, ""),
            ],
            "Save Template",
        )
        if vals and vals["name"].strip():
            key = self.m.save_custom_template(vals["name"], vals["secs"], vals["focus"])
            self.live_tpl.clear()
            for tpl in self.m.list_templates():
                self.live_tpl.addItem(tpl["name"], tpl["key"])
            if self._sel:
                self._switch_detail_template(key)
            else:
                self.toast(f"Saved template '{vals['name'].strip()}'.")

    def _new_custom_recipe(self):
        vals = ui.FormDialog.ask(
            self,
            "New /Recipe Shortcut",
            [
                ("slug", "Command name", "e.g. objections, linear_tickets, investor_memo", False, ""),
                ("prompt", "Prompt instructions", "e.g. Extract every feature request as a Linear ticket with Acceptance Criteria", True, ""),
            ],
            "Save /Recipe",
        )
        if vals and vals["slug"].strip() and vals["prompt"].strip():
            slug = self.m.save_custom_recipe(vals["slug"], vals["prompt"])
            self._rebuild_recipe_chips()
            self.toast(f"Saved /{slug} recipe.")

    # ---- Transcript & Link Actions -------------------------------------------------------
    def _render_transcript(self, mt: dict):
        ls = self.m.lines(mt["id"])
        if not ls:
            self.tr_doc.setHtml(f"<p style='color:{C['mute']}'>No speech recorded yet.</p>")
            return
        has_audio = self.m.audio_file(mt["id"]) is not None
        speakers = sorted({x["speaker"] for x in ls})
        h = [
            "<div style='font-size:13.5px; line-height:152%'>",
            f"<p style='color:{C['mute']}; font-size:12px'>Click a speaker name to rename everywhere: ",
        ]
        for idx, s in enumerate(speakers):
            h.append(
                f"<a href='spk:{html.escape(s)}' style='color:{_spk_col(s, idx)}; text-decoration:none'>"
                f"<b>{html.escape(s)}</b></a>&nbsp;&nbsp;"
            )
        h.append("</p>")
        marked = [x["t"] for x in self.m.marks(mt["id"])]
        for x in ls:
            star = "★ " if any(x["t0"] - 6 <= t <= x["t1"] + 6 for t in marked) else ""
            col = _spk_col(x["speaker"])
            ts_html = (
                f"<a href='play:{x['t0']:.1f}' style='color:{C['mute']}; text-decoration:none; font-family:monospace'>"
                f"{self.m.fmt_t(x['t0'])}</a>" if has_audio
                else f"<span style='color:{C['mute']}; font-family:monospace'>{self.m.fmt_t(x['t0'])}</span>"
            )
            h.append(
                f"<p style='margin:0 0 7px 0'>{ts_html}&nbsp;&nbsp;"
                f"<b style='color:{col}'>{star}{html.escape(x['speaker'])}</b>&nbsp; {html.escape(x['text'])}</p>"
            )
        h.append("</div>")
        self.tr_doc.setHtml("".join(h))

    def _find(self):
        q = self.find.text().strip()
        if q and not self.tr_doc.find(q):
            self.tr_doc.moveCursor(self.tr_doc.textCursor().MoveOperation.Start)
            if not self.tr_doc.find(q):
                self.toast(f"“{q}” isn't in the transcript.")

    def _play_at(self, mid: int, t: float):
        if self.m.play(mid, t):
            self.toast(f"Playing from {self.m.fmt_t(t)}. Press stop to pause.")
        else:
            self.toast("Audio file was purged (Privacy Mode: transcript-only).")

    def _link(self, url: str):
        mid = self._sel
        if url.startswith("play:") and mid:
            self._play_at(mid, float(url[5:]))
        elif url.startswith("jump:"):
            parts = url.split(":")
            if len(parts) == 3:
                target_mid, sec = int(parts[1]), float(parts[2])
                if target_mid > 0:
                    self._open(target_mid)
                    if self.m.audio_file(target_mid):
                        self._play_at(target_mid, sec)
        elif url.startswith("task:") and mid:
            mt = self.m.get(mid)
            n = mt["notes"]
            i = int(url[5:])
            a = n["actions"][i]
            tid = store.add_todo(f"{a['task']}" + (f" ({a['owner']})" if not self.m._is_mine(a["owner"]) else ""))
            store.update_todo(tid, origin="meeting", reason=f"from {mt['title']} at {self.m.fmt_t(a['t'])}")
            a["task_id"] = tid
            self.m._update(mid, notes=json.dumps(n))
            self.toast("Added to your Planner.")
            self._show_detail(mid, True)
        elif url.startswith("spk:") and mid:
            old = url[4:]
            lbl_hint = "Name (Delilah remembers this voice locally)" if self.m.opt("speaker_id", True) else "Name"
            vals = ui.FormDialog.ask(self, f"Rename {old}", [("name", lbl_hint, "e.g. Tunde", False, "")], "Rename & Remember")
            if vals and vals["name"].strip():
                new_nm = vals["name"].strip()
                info = self.m.rename_speaker(mid, old, new_nm) or {}
                self._rebuild_voiceprints()
                self._update_summary()
                if info.get("enrolled"):
                    f0_txt = f" (~{int(round(info['f0_hz']))} Hz)" if info.get("f0_hz", 0) > 40 else ""
                    self.toast(f"{old} → {new_nm} · Local voiceprint saved{f0_txt}.")
                else:
                    self.toast(f"{old} is now {new_nm}.")
                self._show_detail(mid, True)

    def _copy(self, mid: int):
        path = self.m.write_markdown(mid)
        QApplication.clipboard().setText(path.read_text(encoding="utf-8"))
        self.toast("Markdown notes and transcript copied.")

    def _export(self, mid: int):
        path = self.m.write_markdown(mid)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _email(self, mid: int):
        mt = self.m.get(mid)
        n = mt["notes"] or {}
        mail_lines = ["Hi all,", "", f"Here are the notes from {mt['title']}.", ""]
        if n.get("overview"):
            mail_lines += [n["overview"], ""]
        if n.get("decisions"):
            mail_lines += ["Decisions:"] + [f"- {d['text']}" for d in n["decisions"]] + [""]
        if n.get("actions"):
            mail_lines += ["Action items:"] + [
                f"- {a['owner']}: {a['task']}" + (f" ({a['due']})" if a.get("due") else "")
                for a in n["actions"]
            ] + [""]
        if n.get("questions"):
            mail_lines += ["Still open:"] + [f"- {q['text']}" for q in n["questions"]] + [""]
        url = (
            "mailto:?subject=" + urllib.parse.quote(f"Notes: {mt['title']}")
            + "&body=" + urllib.parse.quote("\n".join(mail_lines))
        )
        QDesktopServices.openUrl(QUrl(url))
        self.toast("Follow-up drafted in your email app.")

    def _rename(self, mid: int):
        mt = self.m.get(mid)
        vals = ui.FormDialog.ask(self, "Rename meeting", [("t", "Title", "", False, mt["title"])], "Rename")
        if vals and vals["t"].strip():
            self.m._update(mid, title=vals["t"].strip()[:90])
            self.m.write_markdown(mid)
            if self._sel == mid:
                self._show_detail(mid, True)
            self.refresh(True)

    def _rewrite(self, mid: int, deep: bool = False):
        self._flush_detail_jots()
        self.m._update(mid, status="transcribing", progress=0.05, stage="Re-transcribing audio")
        threading.Thread(target=self.m.process, args=(mid, None, None, deep), daemon=True).start()
        self.toast("Re-transcribing audio and enhancing notes…")
        self._show_detail(mid, True)

    def _delete(self, mid: int):
        if ui.Confirm.ask(self, "Delete this meeting?", "The recording, transcript and notes are removed for good."):
            self.m.delete(mid)
            self.toast("Meeting deleted.")
            self._back()
