"""Delilah Hub: config_catalog, SettingsPage."""
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget,
)

import config
import paths
import ui_kit as ui
from ui_kit import C, EmptyState, IconButton, Segmented, text

from hub_pages import kit
from hub_pages.common import (run_bg, 
    Page, USER_CONFIG_TEMPLATE, _build_notif_mode_buttons, _toml_value, assistant_running, panel,
    remove_user_config_key, save_user_config_keys,
)


# ---------------------------------------------------------------------- Settings
def _kev_ok() -> bool:
    try:
        import decisions
        return decisions.available()
    except Exception:
        return False


def config_catalog():
    """Read config.py's own section headers and comments so every setting gets a plain description."""
    src = (config.BASE / "config.py").read_text().splitlines()
    sections, cur, pending = [], None, []
    i = 0
    while i < len(src):
        ln = src[i]
        if ln.startswith("# ====") and i + 2 < len(src) and src[i + 2].startswith("# ===="):
            title = src[i + 1].lstrip("# ").strip()
            if title.lower().startswith("loading user overrides"):
                break
            cur = {"title": title.split("(")[0].strip(), "items": []}
            sections.append(cur)
            pending = []
            i += 3
            continue
        m = re.match(r"^([A-Z][A-Z0-9_]+)\s*=\s*(.*)$", ln)
        if m and cur is not None and m.group(1) in config._DEFAULTS:
            inline = m.group(2).split("#", 1)[1].strip() if "#" in m.group(2) and not m.group(2).strip().startswith(("'", '"')) else ""
            desc = inline or " ".join(pending).strip()
            cur["items"].append((m.group(1), desc))
            pending = []
        elif ln.startswith("#"):
            pending.append(ln.lstrip("# ").strip())
        elif not ln.strip():
            pending = []
        i += 1
    return sections


def _human(key: str) -> str:
    words = key.lower().split("_")
    unit = {"sec": "(seconds)", "min": "(minutes)"}.get(words[-1]) if len(words) > 1 else None
    if unit:
        words = words[:-1]
    fixes = {"llm": "LLM", "kev": "Kev", "ui": "UI", "tts": "TTS", "url": "URL", "rms": "RMS",
             "lat": "latitude", "lon": "longitude", "min": "minimum", "max": "maximum", "aec": "echo cancel"}
    out = " ".join(fixes.get(w, w) for w in words) + (f" {unit}" if unit else "")
    return out[:1].upper() + out[1:]


def _short_value(v) -> str:
    if isinstance(v, Path):
        return str(v).replace(str(config.BASE), "…").replace(str(Path.home()), "~")
    if isinstance(v, bool):
        return "On" if v else "Off"
    if isinstance(v, (list, tuple)):
        return f"{len(v)} items" if len(v) > 3 else ", ".join(map(str, v))
    if isinstance(v, dict):
        return f"{len(v)} entries"
    return str(v)


def _display_setting(key: str, v) -> str:
    if "API_KEY" in key or "SECRET" in key:
        return "•••••••• (set)" if str(v).strip() else "Not set"
    return _short_value(v)


_ADVANCED_RE = re.compile(
    r"THRESHOLD|VAD_|_RMS|WHISPER|KEV|_URL|THREADS|FUZZ|CONFIDENCE|^LLM|_CTX|_MODEL$|MAX_TOKENS|HISTORY_CHARS|"
    r"_PROMPT$|SEARXNG|CDP|SILENCE|BARGE|NO_SPEECH|ROUTER|MATCH_|AEC|SAMPLE|BLOCK|DEVICE|_MS$|OFFSET|STEPS|"
    r"COMMAND_TIMEOUT|MAX_COMMAND|LOADING_TEXTS|POCKET_VOICE|KOKORO|PIPER|AGENT_MAX|ASK_TIMEOUT|USE_LLM")


def _is_advanced(key: str, default) -> bool:
    return isinstance(default, Path) or bool(_ADVANCED_RE.search(key))


TABS = [("general", "General"), ("phone", "Your Phone"), ("voice", "Voice & hearing"), ("notify", "Notifications"),
        ("features", "Features"), ("health", "Health")]
# which tab each section of config.py belongs on (anything new lands on Features)
SECTION_TAB = {
    "Overlay": "general", "Sounds & loading text": "general",
    "Wake & cancel": "voice", "Listening": "voice", "Voice": "voice", "Speech models": "voice",
    "Proactive Monitors": "notify", "Tasks": "notify",
}
# sidebar entries that can be switched off: (page key, name, what it is)
TOOLS = [("meetings", "Meetings", "Recordings, transcripts and notes from your meetings."),
         ("reader", "Book Reader", "Read books, PDFs and documents aloud with page flip and word highlighting."),
         ("automations", "Automations", "Rules like “when an email arrives from my bank, tell me”."),
         ("news", "News", "Your three news editions a day."),
         ("money", "Finance", "Money in and out, read from your bank alert emails.")]
PHRASE_LISTS = ("WAKE_PHRASES", "CANCEL_PHRASES", "ALARM_STOP_PHRASES", "ALARM_SNOOZE_PHRASES")


def _no_wheel(w: QWidget):
    """Scrolling the page must never change a value the pointer happens to pass over."""
    w.wheelEvent = lambda e: e.ignore()
    return w


class SettingsPage(Page):
    title = "Settings"
    subtitle = ("Change how Delilah works. Every change saves the moment you make it; the ones Delilah "
                "reads at start-up take effect after a restart.")

    TEMPLATE = USER_CONFIG_TEMPLATE

    def __init__(self):
        super().__init__()
        self.actions.addWidget(ui.button("Cloud Boost", "ghost", self._configure_cloud, ico="spark"))
        self.actions.addWidget(ui.button("Restart Delilah", "primary", self._restart, ico="refresh"))
        self.actions.addWidget(ui.overflow_menu(self, [("Open settings file (advanced)", self._edit),
                                                       ("Open settings folder", lambda: paths.open_url_or_path(config.USER_CONFIG.parent))]))
        self._pending: set[str] = set()
        self._flush: dict[str, object] = {}      # key -> a save that is waiting on its debounce timer
        self._rows: dict[str, QWidget] = {}
        self._health_t, self._catalog = 0.0, None

        # ---- toolbar: sections, search, filters
        bar = ui.AdaptiveBox(breakpoint=900, spacing=10)
        self.tabs = Segmented(TABS)
        self.tabs.changed.connect(lambda _k: self._show_tab())
        bar.box.addWidget(self.tabs, 0, Qt.AlignmentFlag.AlignLeft)
        bar.box.addStretch()
        self.search = ui.SearchField("Find a setting")
        self.search.setMinimumWidth(220)
        self.search.setMaximumWidth(320)
        self.search.textChanged.connect(lambda _: self._show_tab())
        bar.box.addWidget(self.search)
        self.body.addWidget(bar)

        filt = QHBoxLayout()
        filt.setSpacing(10)
        self.advanced = ui.ToggleSwitch(False)
        self.advanced.toggled.connect(lambda _on: self._render_settings())
        filt.addWidget(self.advanced)
        filt.addWidget(text("Show advanced settings", "body"))
        filt.addSpacing(18)
        self.changed_only = ui.ToggleSwitch(False)
        self.changed_only.toggled.connect(lambda _on: self._show_tab())
        filt.addWidget(self.changed_only)
        self.changed_lbl = text("Only what I've changed", "body")
        filt.addWidget(self.changed_lbl)
        filt.addStretch()
        self.filt_w = QWidget()
        self.filt_w.setLayout(filt)
        filt.setContentsMargins(4, 0, 0, 0)
        self.body.addWidget(self.filt_w)

        # ---- "restart to apply": appears after the first change that needs one
        self.restart_bar = QFrame()
        self.restart_bar.setObjectName("linkcard")
        rb = QHBoxLayout(self.restart_bar)
        rb.setContentsMargins(16, 10, 12, 10)
        self.restart_lbl = text("", "body", wrap=True)
        rb.addWidget(self.restart_lbl, 1)
        rb.addWidget(ui.button("Restart now", "primary", self._restart, ico="refresh"))
        self.restart_bar.hide()
        self.body.addWidget(self.restart_bar)

        # ---- the hand-built cards, each on its tab
        self.cards: dict[str, list[QWidget]] = {k: [] for k, _ in TABS}
        box, v, _n = kit.panel("Appearance")
        self.theme_box = QVBoxLayout()           # redrawn on every theme change; the heading stays
        self.theme_box.setSpacing(10)
        v.addLayout(self.theme_box)
        self._card("general", box)
        self._render_themes()
        import pill_ds
        self.pill_w_reset_btn = ui.button("Show all", "ghost", self._reset_pill_widgets)
        pw_box, pw_v, self.pill_w_note = kit.panel("Widgets on the pill", self.pill_w_reset_btn)
        pw_v.addWidget(text(
            "Choose which smart widgets appear on Delilah's floating pill and in its Widgets menu. "
            "You can also toggle these directly from the pill's Widgets → Customize button.",
            "small", wrap=True,
        ))
        self.pill_widget_sw: dict[str, ui.ToggleSwitch] = {}
        pw_grid = ui.FlowGrid(min_col=280, spacing=8, even=True)
        for key, name, what in pill_ds.PILL_WIDGETS:
            pw_grid.add(self._pill_widget_row(key, name, what))
        pw_v.addWidget(pw_grid)
        self._card("general", pw_box)
        self._sync_pill_widget_header()

        box, v, _n = kit.panel("Tools in the sidebar")
        v.addWidget(text("Switch off the ones you don't use. A hidden tool only leaves the sidebar and the search "
                         "box: it keeps working, and Delilah can still open it when you ask.", "small", wrap=True))
        self.tool_sw: dict[str, ui.ToggleSwitch] = {}
        for key, name, what in TOOLS:
            v.addWidget(self._switch_row(key, name, what))
        self._card("general", box)

        # what she can do: the models behind each feature, installed separately from the program
        box, v, self.feat_note = kit.panel("Features and models",
                                           ui.button("Add or remove features", "", self._open_features, ico="plus"))
        self.feat_sum = text("", "small", wrap=True)
        v.addWidget(self.feat_sum)
        self._card("general", box)

        # updates & bug fixes from GitHub
        import updater as _upd_mod
        self.upd_rollback_btn = ui.button("Roll back", "ghost", self._rollback_update, ico="back")
        self.upd_pull_btn = ui.button("Update to latest", "ghost", self._pull_latest_now, ico="export")
        self.upd_btn = ui.button("Check for updates", "primary", self._update_action, ico="refresh")
        box, v, self.upd_note = kit.panel("Updates & bug fixes", self.upd_rollback_btn, self.upd_pull_btn, self.upd_btn)

        ch_bar = ui.AdaptiveBox(breakpoint=620, spacing=10)
        self.upd_channel = Segmented(
            [("latest", "Latest bug fixes"), ("stable", "Stable releases")],
            current=_upd_mod.update_channel(),
        )
        self.upd_channel.changed.connect(self._on_update_channel)
        ch_bar.box.addWidget(self.upd_channel)

        repo_row = QHBoxLayout()
        repo_row.setSpacing(6)
        self.upd_repo_in = QLineEdit(_upd_mod.github_repo())
        self.upd_repo_in.setPlaceholderText("GitHub repo: owner/repo or URL")
        self.upd_repo_in.setMinimumWidth(140)
        self.upd_repo_in.returnPressed.connect(self._save_github_repo)
        self.upd_repo_save = ui.button("Connect", "ghost", self._save_github_repo, ico="check")
        repo_row.addWidget(self.upd_repo_in, 1)
        repo_row.addWidget(self.upd_repo_save)
        ch_bar.box.addLayout(repo_row, 1)
        v.addWidget(ch_bar)

        self.upd_prog = QProgressBar()
        self.upd_prog.setFixedHeight(8)
        self.upd_prog.setTextVisible(False)
        self.upd_prog.setStyleSheet(
            f"QProgressBar {{ background: {C['raised']}; border: none; border-radius: 4px; }}"
            f"QProgressBar::chunk {{ background: {C['accent']}; border-radius: 4px; }}"
        )
        self.upd_prog.hide()
        v.addWidget(self.upd_prog)

        self.upd_sum = text("", "small", wrap=True)
        self.upd_sum.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(self.upd_sum)
        self._upd = {"info": None, "job": None, "state": "idle", "auto_install": False}
        self._upd_timer = QTimer(self)
        self._upd_timer.timeout.connect(self._update_poll)
        self._card("general", box)
        self._show_features()
        self._show_updates()
        try:
            from hub_pages import phone_card
            for w in phone_card.build(self):
                self._card("phone", w)
        except Exception as e:
            print(f"[settings] phone cards: {e!r}", flush=True)
        box, self.hear_box, _n = kit.panel("Hearing your voice")
        self._card("voice", box)
        self._build_hearing()
        box, self.notif_mode_box, _n = kit.panel("How Delilah handles notifications")
        self._card("notify", box)
        _build_notif_mode_buttons(self.notif_mode_box, self, self._on_notif_mode_changed, surface="raised")
        box, hv, self.health_note = kit.panel("Health")
        self.health = kit.ItemList(col_w=10, clickable=False)
        hv.addWidget(self.health)
        self._card("health", box)
        box, cv, self.cap_note = kit.panel("What this computer can handle")
        self.cap_sum = text("", "small", wrap=True)
        cv.addWidget(self.cap_sum)
        self.cap = kit.ItemList(col_w=10, clickable=False)
        cv.addWidget(self.cap)
        self._card("health", box)

        self.list = QVBoxLayout()
        self.list.setSpacing(14)
        self.body.addLayout(self.list)
        self.body.addStretch()
        self._show_tab()

    def _card(self, tab: str, w: QWidget):
        self.cards[tab].append(w)
        self.body.addWidget(w)

    def _pill_widget_row(self, key: str, name: str, what: str) -> QWidget:
        import pill_ds
        w = QFrame()
        w.setStyleSheet(
            f"QFrame {{ background: {C['raised']}; border: 1px solid {C['line']}; border-radius: 10px; }}"
        )
        h = QHBoxLayout(w)
        h.setContentsMargins(12, 8, 12, 8)
        h.setSpacing(10)
        tv = QVBoxLayout()
        tv.setSpacing(1)
        lbl = text(name, "body")
        lbl.setStyleSheet("border: none; background: transparent;")
        sub = text(what, "small", wrap=True)
        sub.setStyleSheet(f"border: none; background: transparent; color: {C['mute']};")
        tv.addWidget(lbl)
        tv.addWidget(sub)
        h.addLayout(tv, 1)
        sw = ui.ToggleSwitch(key not in pill_ds.hidden_pill_widgets())
        sw.setToolTip(f"Show {name} on the pill")
        sw.toggled.connect(lambda on, k=key, n=name: self._set_pill_widget(k, n, on))
        self.pill_widget_sw[key] = sw
        h.addWidget(sw, 0, Qt.AlignmentFlag.AlignVCenter)
        return w

    def _sync_pill_widget_header(self):
        import pill_ds
        hidden = pill_ds.hidden_pill_widgets()
        tot = len(pill_ds.PILL_WIDGETS)
        shown = tot - len(hidden & pill_ds.PILL_WIDGET_KEYS)
        self.pill_w_note.setText(f"{shown} of {tot} shown")
        self.pill_w_reset_btn.setVisible(bool(hidden))

    def _set_pill_widget(self, key: str, name: str, on: bool):
        import pill_ds
        pill_ds.set_pill_widget_hidden(key, not on)
        self._sync_pill_widget_header()
        self.toast(f"Added {name} to the pill." if on else f"Hid {name} from the pill.")

    def _reset_pill_widgets(self):
        from PyQt6.QtCore import QSignalBlocker
        import pill_ds
        pill_ds.reset_pill_widgets()
        for sw in self.pill_widget_sw.values():
            with QSignalBlocker(sw):
                sw.setChecked(True)
        self._sync_pill_widget_header()
        self.toast("All widgets restored to the pill.")

    def _switch_row(self, key: str, name: str, what: str) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 6, 0, 6)
        h.setSpacing(12)
        tv = QVBoxLayout()
        tv.setSpacing(1)
        tv.addWidget(text(name, "body"))
        tv.addWidget(text(what, "small", wrap=True))
        h.addLayout(tv, 1)
        sw = ui.ToggleSwitch(key not in self._hidden())
        sw.setToolTip(f"Show {name} in the sidebar")
        sw.toggled.connect(lambda on, k=key, n=name: self._set_tool(k, n, on))
        self.tool_sw[key] = sw
        h.addWidget(sw, 0, Qt.AlignmentFlag.AlignVCenter)
        return w

    @staticmethod
    def _hidden() -> set:
        import hub
        return hub.hidden_nav()

    def _set_tool(self, key: str, name: str, on: bool):
        import hub
        hub.set_nav_hidden(key, not on)
        win = self.window()
        if hasattr(win, "apply_nav_visibility"):
            win.apply_nav_visibility()
        self.toast(f"{name} is back in the sidebar." if on else f"{name} is hidden from the sidebar.")

    # ------------------------------------------------------------------ which cards and rows are on screen
    def _show_tab(self):
        searching = bool(self.search.text().strip()) or self.changed_only.isChecked()
        tab = self.tabs.current
        for k, ws in self.cards.items():
            for w in ws:
                w.setVisible(k == tab and not searching)
        self.tabs.setEnabled(not searching)
        self.filt_w.setVisible(tab != "health" or searching)
        self._render_settings()
        if tab == "health":
            self._health_t = 0.0
            self.refresh()

    def _edit(self):
        p = config.USER_CONFIG
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(self.TEMPLATE)
        paths.open_url_or_path(p)

    def _on_notif_mode_changed(self):
        _build_notif_mode_buttons(self.notif_mode_box, self, self._on_notif_mode_changed, surface="raised")
        np_pg = self.window().pages.get("notifications") if hasattr(self.window(), "pages") else None
        if np_pg:
            np_pg.refresh()
        import notifications
        config.NOTIFICATION_MODE = notifications.get_notification_mode()
        self._render_settings()

    # ------------------------------------------------------------------ features and updates
    def _show_features(self):
        import model_packs as mp
        ps = [p for p in mp.packs() if p["kind"] != "altvoice"]
        have = [p for p in ps if p["installed"]]
        missing = [p["name"] for p in ps if not p["installed"]]
        self.feat_note.setText(f"{len(have)} of {len(ps)} installed")
        size = sum(p["bytes"] for p in have)
        voice = next((e["name"] for e in mp.VOICE_ENGINES if e["engine"] == config.TTS_ENGINE), "Delilah's voice")
        self.feat_sum.setText(
            f"Each feature runs on its own model, kept apart from the program ({mp.fmt_size(size)} on this computer). "
            + (f"Not installed: {', '.join(missing)}. " if missing else "Everything is installed. ")
            + f"Speaking with: {voice}.")

    def _open_features(self):
        from hub_pages.setup import SetupWindow
        self._setup_win = SetupWindow("manage")
        self._setup_win.setWindowModality(Qt.WindowModality.ApplicationModal)
        self._setup_win.finished.connect(lambda _ok: (self._show_features(), self._after_features()))
        self._setup_win.show()

    def _after_features(self):
        win = self.window()
        if hasattr(win, "apply_nav_visibility"):
            win.apply_nav_visibility()
        self._render_settings()

    def _on_update_channel(self, ch: str):
        import updater
        updater.set_update_channel(ch)
        self._upd.update(state="idle", info=None, error="")
        self._show_updates()

    def _save_github_repo(self):
        import updater
        raw = self.upd_repo_in.text().strip()
        try:
            clean = updater.set_github_repo(raw)
        except ValueError as e:
            self._upd.update(state="failed", error=str(e))
            self._show_updates()
            return
        self.upd_repo_in.setText(clean)
        self._upd.update(state="idle", info=None, error="")
        self.toast(f"Connected to github.com/{clean}" if clean else "Cleared GitHub repository")
        self._show_updates()

    def _pull_latest_now(self):
        """1-click 'Update to latest': checks GitHub and immediately downloads & installs any bug fixes."""
        import updater
        if not updater.configured() and self.upd_repo_in.text().strip():
            self._save_github_repo()
        if not updater.configured():
            self._upd.update(state="failed", error="Enter your GitHub repository (owner/repo) first, then press Update to latest.")
            self._show_updates()
            return
        self._upd["auto_install"] = True
        self._upd["state"] = "idle"
        self._update_action()

    def _rollback_update(self):
        import updater
        back = updater.can_rollback()
        if not back:
            return
        err = updater.rollback()
        if err:
            self._upd.update(state="failed", error=err)
            self._show_updates()
        else:
            self._upd.update(state="installed", info={"version": back.get("from", updater.current())})
            self.toast(f"Restored Delilah {back.get('from', '')} — press Restart to finish")
            self._show_updates()

    def _show_updates(self):
        import updater
        st, info = self._upd["state"], self._upd["info"]
        sha = updater.installed_commit()
        plat = updater.current_platform().capitalize()
        ver_badge = f"Delilah {updater.current()}" + (f" · #{sha[:7]}" if sha else "") + f" · {plat}"
        self.upd_note.setText(ver_badge)

        back = updater.can_rollback()
        self.upd_rollback_btn.setVisible(bool(back) and st not in ("checking", "installing"))
        if back:
            self.upd_rollback_btn.setToolTip(f"Restore saved version {back.get('from', '')}")

        busy = st in ("checking", "installing")
        self.upd_btn.setEnabled(updater.configured() and not busy)
        self.upd_pull_btn.setVisible(updater.configured() and st in ("idle", "failed"))
        self.upd_pull_btn.setEnabled(not busy)
        self.upd_prog.setVisible(st == "installing")

        repo = updater.github_repo()
        src_lbl = f"<b>github.com/{ui.esc(repo)}</b>" if repo else "custom release server"

        if not updater.configured():
            self.upd_btn.setText("Check for updates")
            self.upd_sum.setText(
                "Connect a GitHub repository above (for example <code>owner/delilah</code>) to pull the latest "
                "bug fixes and releases in one click. Personal data, API keys and models stay 100% local."
            )
            return
        if st == "checking":
            self.upd_btn.setText("Checking…")
            self.upd_sum.setText(f"Checking {src_lbl} for new releases and bug fixes…")
        elif st == "available":
            notes = "".join(f"<br>•  {ui.esc(n)}" for n in (info.get("notes") or [])[:8])
            size = f" ({info['size'] / 1e6:.1f} MB)" if info.get("size") else ""
            self.upd_btn.setText(f"Download & install {info['version']}")
            self.upd_sum.setText(
                f"<b>Delilah {ui.esc(info['version'])} is ready from {src_lbl}</b>{size}.{notes}<br>"
                "<span style='opacity:0.8'>Your private databases, settings, API keys and AI models are never touched.</span>"
            )
        elif st == "installing":
            job = self._upd["job"].state
            tot, done_b = int(job.get("total") or 0), int(job.get("done") or 0)
            if tot > 0:
                self.upd_prog.setRange(0, 100)
                self.upd_prog.setValue(min(100, int(100 * done_b / tot)))
                pct = f" ({100 * done_b // tot}% · {done_b / 1e6:.1f}/{tot / 1e6:.1f} MB)"
            else:
                self.upd_prog.setRange(0, 0)
                pct = f" ({done_b / 1e6:.1f} MB)" if done_b else ""
            self.upd_btn.setText("Updating…")
            self.upd_sum.setText({
                "downloading": f"Downloading Delilah {ui.esc(job['version'])}{pct} from GitHub…",
                "checking": "Verifying package integrity & SHA-256 fingerprint…",
                "installing": "Backing up current files and applying update…",
                "finishing": f"Syncing {plat} Python dependencies & desktop launchers…",
            }.get(job["status"], "Applying update…"))
        elif st == "installed":
            self.upd_btn.setText("Restart to apply")
            self.upd_sum.setText(
                f"<b>Delilah {ui.esc(info['version'])} is installed.</b> Press <b>Restart to apply</b> so both the "
                "voice assistant and Hub run the updated code. Your previous version is backed up for 1-click rollback."
            )
        elif st == "failed":
            self.upd_btn.setText("Try again")
            self.upd_sum.setText(f"<span style='color:{C['bad']}'>{ui.esc(self._upd.get('error', 'The update failed.'))}</span>")
        else:
            self.upd_btn.setText("Check for updates")
            when = updater.last_checked()
            ch_txt = "latest bug-fix commits" if updater.update_channel() == "latest" else "tagged stable releases"
            self.upd_sum.setText(
                (f"Connected to {src_lbl} ({ch_txt}). ")
                + (f"Last checked {time.localtime(when).tm_mday} {time.strftime('%B at %H:%M', time.localtime(when))}. " if when
                   else "Not checked yet. ")
                + ("Auto-checks daily without installing automatically." if config.AUTO_UPDATE_CHECK else "Auto-check is off.")
                + (f" Rollback backup ({ui.esc(back['from'])}) available." if back else "")
            )

    def _update_action(self):
        import updater
        if not updater.configured() and self.upd_repo_in.text().strip():
            self._save_github_repo()
        st = self._upd["state"]
        if st == "installed":
            return self._restart_everything()
        if st == "available":
            self._upd["job"] = updater.Update(self._upd["info"])
            self._upd["job"].start()
            self._upd["state"] = "installing"
            self._upd_timer.start(180)
            return self._show_updates()
        self._upd["state"] = "checking"
        self._show_updates()

        def work():
            try:
                return updater.check(force=True)
            except OSError as e:
                return e

        def done(res):
            auto = self._upd.pop("auto_install", False)
            if isinstance(res, Exception):
                self._upd.update(state="failed", error=str(res))
            elif res:
                self._upd.update(state="available", info=res)
                if auto:
                    self._show_updates()
                    return self._update_action()
            else:
                self._upd.update(state="idle", info=None)
                self.toast("You already have the latest version & bug fixes")
            self._show_updates()

        run_bg(work, done)

    def _update_poll(self):
        job = self._upd["job"]
        if job and not job.running():
            self._upd_timer.stop()
            if job.state["status"] == "done":
                self._upd["state"] = "installed"
            else:
                self._upd.update(state="failed", error=job.state["error"])
        self._show_updates()

    def _restart_everything(self):
        """After an update: restart the assistant, then this window, so both run the new code."""
        self._restart()
        # the new Hub starts once this one has gone, or it would just hand over to the old window
        relaunch = ("import subprocess, sys, time; time.sleep(1.5); "
                    f"subprocess.Popen([sys.executable, {str(config.BASE / 'hub.py')!r}, '--page=settings'])")
        subprocess.Popen([sys.executable, "-c", relaunch], start_new_session=True, cwd=str(config.BASE))
        from PyQt6.QtWidgets import QApplication
        QTimer.singleShot(400, QApplication.instance().quit)

    def _restart(self):
        import os
        import shutil
        self._flush_pending()
        try:
            if sys.platform == "darwin":
                uid = os.getuid() if hasattr(os, "getuid") else 501
                plist = Path.home() / "Library" / "LaunchAgents" / "com.delilah.assistant.plist"
                if plist.is_file() and shutil.which("launchctl"):
                    subprocess.Popen(
                        ["launchctl", "kickstart", "-k", f"gui/{uid}/com.delilah.assistant"],
                        start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )
                else:
                    from hub_pages.common import send_to_delilah
                    send_to_delilah("stop listening")
                    relaunch = (
                        "import subprocess, sys, time; time.sleep(1.2); "
                        f"subprocess.Popen([sys.executable, {str(config.BASE / 'assistant.py')!r}], "
                        "start_new_session=True)"
                    )
                    subprocess.Popen([sys.executable, "-c", relaunch], start_new_session=True,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif sys.platform == "win32":
                from hub_pages.common import send_to_delilah
                send_to_delilah("stop listening")
                flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                relaunch = (
                    "import subprocess, sys, time; time.sleep(1.2); "
                    f"subprocess.Popen([sys.executable, {str(config.BASE / 'assistant.py')!r}], "
                    f"creationflags={flags})"
                )
                subprocess.Popen([sys.executable, "-c", relaunch], creationflags=flags,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif shutil.which("systemctl") and subprocess.run(
                ["systemctl", "--user", "is-enabled", "delilah.service"], capture_output=True
            ).returncode == 0:
                subprocess.Popen(["systemctl", "--user", "restart", "delilah.service"], start_new_session=True)
            else:
                subprocess.Popen(
                    ["bash", "-c", f"'{config.BASE}/stop.sh'; sleep 1; setsid '{config.BASE}/run.sh' >/dev/null 2>&1 &"],
                    start_new_session=True,
                )
        except Exception as e:
            self.toast(f"Couldn't restart automatically: {e}")
            return
        self._pending.clear()
        self.restart_bar.hide()
        self.toast("Restarting Delilah…")

    def _configure_cloud(self):
        vals = ui.FormDialog.ask(self, "Smart Cloud Boost (Optional)", [
            ("provider", "Mode (hybrid / local / gemini / groq / openrouter)", "hybrid", False, config.AGENT_PROVIDER),
            ("gemini_key", "Gemini API Key (free at aistudio.google.com)", "Paste key or leave blank", False, config.GEMINI_API_KEY),
            ("groq_key", "Groq API Key (free at console.groq.com)", "Paste key or leave blank", False, config.GROQ_API_KEY),
            ("openrouter_key", "OpenRouter API Key (openrouter.ai/keys; NVIDIA Nemotron, free)", "Paste key or leave blank",
             False, config.OPENROUTER_API_KEY),
        ], "Save")
        if vals is None:
            return
        prov = (vals["provider"] or "hybrid").strip().lower()
        if prov not in ("hybrid", "local", "gemini", "groq", "openrouter"):
            self.toast(f"“{prov}” isn't a mode; using hybrid.")
            prov = "hybrid"
        for key, val in (("AGENT_PROVIDER", prov), ("GEMINI_API_KEY", vals["gemini_key"].strip()),
                         ("GROQ_API_KEY", vals["groq_key"].strip()),
                         ("OPENROUTER_API_KEY", vals["openrouter_key"].strip())):
            self._save_setting(key, val, quiet=True)
        self._health_t = 0.0
        self.refresh()
        self._render_settings()
        self._restart()

    # ---- hearing your voice: your words + what she learned from your corrections
    def _build_hearing(self):
        import store
        v = self.hear_box
        v.addWidget(text("Names and words to listen for", "body"))
        v.addWidget(text("People, places, products and jargon you use, separated by commas. Your contacts "
                         "are included automatically. Also used for meeting notes.", "small", wrap=True))
        self.vocab_edit = QLineEdit(store.get_setting("meeting_vocab", "") or "")
        self.vocab_edit.setPlaceholderText("e.g. Tunde, Chioma, Paystack, Ikeja, OKRs")

        def save_vocab():
            new = " ".join(self.vocab_edit.text().split())
            if new != (store.get_setting("meeting_vocab", "") or ""):
                store.set_setting("meeting_vocab", new)
                self.toast("Saved. Delilah uses the new words within 10 minutes.")
        self.vocab_edit.editingFinished.connect(save_vocab)
        v.addWidget(self.vocab_edit)
        v.addWidget(ui.divider())
        v.addWidget(text("Words she learned from your corrections", "body"))
        v.addWidget(text("When she mishears you, say “no, I said …” (or type it in the pill). She runs what you "
                         "meant and remembers the mistake. Remove anything she learned wrong.", "small", wrap=True))
        self.fix_list = QVBoxLayout()
        self.fix_list.setSpacing(4)
        v.addLayout(self.fix_list)
        self._render_fixes()

    def _render_fixes(self):
        import speech_fixes
        ui.clear_layout(self.fix_list)
        try:
            rows = speech_fixes.all_fixes()
        except Exception:
            rows = []
        if not rows:
            self.fix_list.addWidget(text("Nothing yet.", "faint"))
            return
        for r in rows[:30]:
            h = QHBoxLayout()
            h.setSpacing(8)
            h.addWidget(text(f"“{r['heard']}”", "mono"))
            h.addWidget(text("→", "faint"))
            h.addWidget(text(r["fixed"], "body"), 1)
            note = ("fixed every time" if r["active"] and not r["needs_more"] else
                    "fixed in the same phrase" if r["active"] else "learning: correct it again to confirm")
            if r["count"] > 1:
                note += f" · corrected {r['count']}×"
            h.addWidget(text(note, "faint"))
            h.addWidget(IconButton("trash", "Forget this", lambda _=False, i=r["id"]: (
                speech_fixes.delete(i), self._render_fixes(), self.toast("Forgotten.")), size=28))
            row = QWidget()
            row.setLayout(h)
            row.layout().setContentsMargins(0, 0, 0, 0)
            self.fix_list.addWidget(row)

    def _render_themes(self):
        ui.clear_layout(self.theme_box)
        self.theme_box.addWidget(text("The colours of the Hub and of Delilah's pill. Applies straight away.", "small", wrap=True))
        row = ui.FlowGrid(min_col=108, spacing=8, even=False)
        cur = getattr(config, "THEME", "blue")
        for key, th in ui.THEMES.items():
            active = (key == cur)
            btn = QPushButton(th["label"])
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            pm = QPixmap(18, 18)
            pm.fill(Qt.GlobalColor.transparent)
            pt = QPainter(pm)
            pt.setRenderHint(QPainter.RenderHint.Antialiasing)
            pt.setPen(QPen(QColor(C["line2"]), 1.2))
            pt.setBrush(QColor(th["swatch"]))
            pt.drawEllipse(1, 1, 16, 16)
            if active:
                pt.setPen(QPen(QColor("#ffffff" if QColor(th["swatch"]).lightness() < 170 else "#111111"), 1.8))
                pt.drawLine(5, 9, 8, 12)
                pt.drawLine(8, 12, 13, 6)
            pt.end()
            btn.setIcon(QIcon(pm))
            btn.setIconSize(QSize(18, 18))
            border = f"2px solid {C['accent']}" if active else f"1px solid {C['line2']}"
            bg = ui.rgba(C["accent"], 0.12) if active else C["raised"]
            btn.setStyleSheet(
                f"QPushButton {{ background: {bg}; color: {C['text']}; border: {border}; border-radius: 12px; "
                f"padding: 0 12px; min-height: 40px; max-height: 40px; font-weight: {600 if active else 500}; }}"
                f"QPushButton:hover {{ border-color: {C['accent']}; background: {C['hover']}; }}"
            )
            btn.setToolTip("In use" if active else f"Switch to {th['label']}")
            btn.clicked.connect(lambda _=False, k=key: self.window().apply_theme(k) if hasattr(self.window(), "apply_theme") else None)
            row.add(btn)
        self.theme_box.addWidget(row)

    def refresh(self):
        from PyQt6.QtCore import QSignalBlocker
        import pill_ds
        p_hidden = pill_ds.hidden_pill_widgets()
        for key, sw in self.pill_widget_sw.items():
            want = key not in p_hidden
            if sw.isChecked() != want:
                with QSignalBlocker(sw):
                    sw.setChecked(want)
        self._sync_pill_widget_header()
        for key, sw in self.tool_sw.items():                 # another window may have changed these
            want = key not in self._hidden()
            if sw.isChecked() != want:
                with QSignalBlocker(sw):
                    sw.setChecked(want)
        if self.tabs.current != "health" or time.time() - self._health_t < 10:
            return
        self._health_t = time.time()
        running = assistant_running()
        is_linux = sys.platform.startswith("linux")
        if is_linux:
            try:
                ext = subprocess.run(["gdbus", "call", "--session", "--dest", "org.delilah.Context", "--object-path",
                                      "/org/delilah/Context", "--method", "org.delilah.Context.FocusedWindow"],
                                     capture_output=True, timeout=2).returncode == 0
            except Exception:
                ext = False
            win_detail = ("Delilah can see which app you're using." if ext else
                          "Log out and back in once to switch on the GNOME extension.")
            cal = (config.BASE / "vendor" / "gi" / "ECal-2.0.typelib").exists()
            cal_label = "GNOME Calendar"
            cal_detail = ("Connected. Events Delilah adds appear in GNOME Calendar." if cal else
                          "Calendar support files are missing (vendor/gi); local & Google Calendar sync still work.")
        else:
            ext = True
            win_detail = f"Active natively on {paths.os_label()}."
            import gcal
            gst = gcal.status()
            cal = True
            cal_label = "Calendar"
            cal_detail = (
                f"Connected to Google Calendar ({', '.join(gst.get('accounts') or [])})."
                if gst.get("google")
                else "Local calendar active. Connect Google Calendar in Apps or Planner to sync."
            )
        kev = _kev_ok()
        import cloud_llm
        cprov = cloud_llm.active_provider()
        cname = {"gemini": "Gemini Flash", "groq": "Groq", "openrouter": "NVIDIA Nemotron (OpenRouter)"}
        vprov = cloud_llm.vision_provider()
        cloud_detail = (
            f"{cname.get(cprov, cprov)} active for hard reasoning"
            + (f" & screen vision{'' if vprov == cprov else ' (via ' + cname.get(vprov, vprov) + ')'}." if vprov else ".")
            if cprov else "100% Local (Qwen 1.5B). Optional: add a free Gemini/Groq/OpenRouter key via Cloud Boost."
        )
        start_hint = "Open Delilah.app or click Restart Delilah." if sys.platform == "darwin" else (
            "Open Delilah or click Restart Delilah." if sys.platform == "win32" else
            "Start it with run.sh or Restart Delilah."
        )
        checks = [
            ("Assistant", running, "Listening for “Hey Delilah” or “Hey Sam”." if running else f"Not running. {start_hint}"),
            ("Local AI model", config.LLM_MODEL.exists(), f"{config.LLM_MODEL.name}, running on this computer."),
            ("Cloud Boost", True if cprov else None, cloud_detail),
            ("Window awareness", ext, win_detail),
            (cal_label, cal, cal_detail),
            ("Decision model (Kev)", True if kev else (None if not config.USE_KEV else False),
             "Running locally." if kev else ("Off. Turn on with use_kev = true." if not config.USE_KEV else
                                             "Not running yet; Delilah starts it.")),
            ("Settings file", not config.WARNINGS, str(config.USER_CONFIG).replace(str(Path.home()), "~")
             + (" reads cleanly." if not config.WARNINGS else " has a problem (below).")),
        ] + [("Setting problem", False, w) for w in config.WARNINGS]
        rows = []
        for name, ok, detail in checks:
            col, word, ico = ("good", "OK", "check") if ok else (("mute", "Off", "power") if ok is None else ("warn", "Needs attention", "alert"))
            rows.append({"title": name, "sub": detail, "icon": ico, "color": col, "pill": (word, col), "tip": detail})
        self.health.set_rows(rows)
        self._show_capability()
        bad = sum(1 for _n, ok, _d in checks if ok is False)
        self.health_note.setText(f"{bad} need{'s' if bad == 1 else ''} attention" if bad else "Everything is working")

    def _show_capability(self):
        import capability
        s = capability.system(fresh=True)
        cs = capability.checks(s)
        self.cap_note.setText(capability.describe(s))
        strain = [c["name"] for c in cs if c["level"] == "poor" and c["on"]]
        self.cap_sum.setText(
            "Delilah looked at this computer's memory, processor and graphics card. "
            + (f"It will struggle with: {', '.join(strain)}. Switching that off will make her quicker."
               if strain else "Everything that is switched on suits it.")
            + f" {s['free_gb']:g} GB of memory is free right now.")
        rows = []
        for c in cs:
            col = {"good": "good", "ok": "warn", "poor": "bad" if c["on"] else "mute"}[c["level"]]
            state = "" if c["on"] else "  ·  switched off"
            rows.append({"title": c["name"], "sub": c["why"], "tip": c["why"],
                         "icon": {"good": "check", "ok": "info", "poor": "alert" if c["on"] else "power"}[c["level"]],
                         "color": col, "pill": (c["word"] + state, col)})
        self.cap.set_rows(rows)

    # ------------------------------------------------------------------ the generated settings
    def _changed_keys(self) -> list[str]:
        return [k for sec in (self._catalog or []) for k, _d in sec["items"] if getattr(config, k) != config._DEFAULTS[k]]

    def _render_settings(self):
        if self._catalog is None:
            self._catalog = config_catalog()
        self._flush_pending()                    # a number still on its debounce timer is saved first
        q = self.search.text().strip().lower()
        only_changed = self.changed_only.isChecked()
        adv = self.advanced.isChecked()
        tab = self.tabs.current
        ui.clear_layout(self.list)
        self._rows = {}
        n_changed = len(self._changed_keys())
        self.changed_lbl.setText(f"Only what I've changed ({n_changed})" if n_changed else "Only what I've changed")
        shown = hidden_adv = 0
        for sec in self._catalog:
            sec_tab = SECTION_TAB.get(sec["title"], "features")
            if not (q or only_changed) and sec_tab != tab:
                continue
            items = []
            for key, desc in sec["items"]:
                default = config._DEFAULTS[key]
                v = getattr(config, key)
                changed = v != default
                if only_changed and not changed:
                    continue
                if q and q not in key.lower() and q not in desc.lower() and q not in _human(key).lower():
                    continue
                if not (adv or q or only_changed) and _is_advanced(key, default) and not changed:
                    hidden_adv += 1
                    continue
                items.append((key, desc, v, changed))
            if not items:
                continue
            box, v, note = kit.panel(sec["title"])
            note.setText(f"{len(items)} setting{'s' if len(items) != 1 else ''}")
            v.setSpacing(0)
            for i, (key, desc, val, changed) in enumerate(items):
                if i:
                    v.addWidget(ui.divider())
                v.addWidget(self._setting_row(key, desc, val, changed))
                shown += 1
            self.list.addWidget(box)
        if tab == "health" and not (q or only_changed):
            return
        if not shown:
            if q:
                self.list.addWidget(EmptyState("settings", "No setting matches that", "Try another word."))
            elif only_changed:
                self.list.addWidget(EmptyState("settings", "Nothing changed yet", "Every setting is on its default."))
        elif hidden_adv and not (q or only_changed):
            more = ui.button(f"Show {hidden_adv} advanced setting{'s' if hidden_adv != 1 else ''} here", "link",
                             lambda: (self.advanced.setChecked(True), self._render_settings()))
            self.list.addWidget(more, 0, Qt.AlignmentFlag.AlignLeft)

    # ---- one row: plain name, what it does, and a control that saves on change
    @staticmethod
    def _fit_for(key: str) -> dict | None:
        """What Delilah's look at this computer says about the job this setting switches."""
        if key != "USE_KEV":                     # the other jobs are covered by the card on the Health tab
            return None
        try:
            import capability
            return capability.for_setting(key)
        except Exception:
            return None

    def _setting_row(self, key: str, desc: str, v, changed: bool) -> QWidget:
        default = config._DEFAULTS[key]
        editor = self._editor(key, v, default)
        reset = IconButton("refresh", f"Back to the default ({_display_setting(key, default)})",
                           lambda _=False, k=key: self._save_setting(k, None, rerender=True), size=30)
        reset.setVisible(changed and editor is not None)
        meta = (desc or "").strip()
        extra = ("Pick it under General, in Appearance." if key == "THEME" else
                 "Pick it at the top of Notifications." if key == "NOTIFICATION_MODE" else
                 "Edit it in the settings file." if editor is None and not isinstance(default, Path) else "")
        if extra:
            meta = (meta + ("" if meta.endswith((".", "!", "?")) else ".") + " " if meta else "") + extra
        row = QWidget()
        lay = QVBoxLayout(row)
        lay.setContentsMargins(0, 10, 0, 10)
        ab = ui.AdaptiveBox(breakpoint=600, spacing=10)
        tv = QVBoxLayout()
        tv.setSpacing(2)
        name = QHBoxLayout()
        name.setSpacing(7)
        name.addWidget(text(_human(key), "body"))
        dot = QLabel()
        dot.setFixedSize(7, 7)
        dot.setStyleSheet(f"background: {C['accent']}; border-radius: 3px;")
        dot.setToolTip("Changed from the default")
        dot.setVisible(changed)
        name.addWidget(dot, 0, Qt.AlignmentFlag.AlignVCenter)
        name.addStretch()
        tv.addLayout(name)
        if meta:
            tv.addWidget(text(meta, "small", wrap=True))
        fit = self._fit_for(key)
        if fit:
            col = C[{"good": "good", "ok": "warn", "poor": "bad"}[fit["level"]]]
            lb = text(f"<b style='color:{col}'>On this computer: {fit['word'].lower()}.</b> {fit['why']}", "small", wrap=True)
            lb.setTextFormat(Qt.TextFormat.RichText)
            tv.addWidget(lb)
        ab.box.addLayout(tv, 1)
        ctl = QHBoxLayout()
        ctl.setSpacing(8)
        ctl.addWidget(reset, 0, Qt.AlignmentFlag.AlignVCenter)
        if editor is not None:
            ctl.addWidget(editor, 0, Qt.AlignmentFlag.AlignVCenter)
        else:
            val = ui.Elided(_display_setting(key, v), "mono")
            val.setMaximumWidth(340)
            val.setToolTip(_display_setting(key, v))
            ctl.addWidget(val, 0, Qt.AlignmentFlag.AlignVCenter)
        ab.box.addLayout(ctl)
        lay.addWidget(ab)
        row.setToolTip(f"{key.lower()} in the settings file")
        row._reset_btn, row._dot, row._key, row._editable = reset, dot, key, editor is not None
        self._rows[key] = row
        return row

    def _editor(self, key: str, v, default):
        if key in ("THEME", "NOTIFICATION_MODE") or isinstance(default, Path):
            return None
        save = lambda val, k=key: self._save_setting(k, val)
        if key in config.MULTI_CHOICES:
            w = ui.FlowGrid(min_col=104, spacing=8, max_cols=3, even=False)
            w.setMinimumWidth(240)
            boxes = []
            for opt in config.MULTI_CHOICES[key]:
                cb = QCheckBox(opt.replace("_", " "))
                cb.setChecked(opt in (v or []))
                boxes.append((opt, cb))
                w.add(cb)
            for _, cb in boxes:
                cb.stateChanged.connect(lambda _=0, b=boxes: save([o for o, c in b if c.isChecked()]))
            return w
        if key in config.CHOICES:
            w = _no_wheel(QComboBox())
            opts = list(config.CHOICES[key])
            if v not in opts:
                opts.insert(0, v)
            w.addItems([str(o) for o in opts])
            w.setCurrentText(str(v))
            w.setMinimumWidth(170)
            w.activated.connect(lambda i, ww=w: save(ww.itemText(i)))
            return w
        if isinstance(default, bool):
            w = ui.ToggleSwitch(bool(v))
            w.toggled.connect(save)
            return w
        if isinstance(default, (int, float)) and not isinstance(default, bool):
            lo, hi = next(((a, b) for k, a, b in config.RANGES if k == key),
                          (0, max(100, abs(default) * 20)))
            import math
            # about 50 clicks from one end to the other, on a round step
            step = 10 ** math.floor(math.log10(max(1e-6, (hi - lo) / 50)))
            if isinstance(default, int):
                w = ui.Stepper(int(v), int(lo), int(hi), max(1, int(step)))
            else:
                w = ui.Stepper(float(v), float(lo), float(hi), step, max(2, -math.floor(math.log10(step))))
            _no_wheel(w)
            w.setFixedWidth(150)
            w.setKeyboardTracking(False)
            w.setToolTip(f"Between {lo:g} and {hi:g}")
            tmr = QTimer(w)
            tmr.setSingleShot(True)
            tmr.setInterval(450)

            def commit(ww=w, k=key, t=tmr):
                t.stop()
                self._flush.pop(k, None)
                self._save_setting(k, ww.value())
            tmr.timeout.connect(commit)

            def touched(_=0, k=key, t=tmr):
                self._flush[k] = commit           # so nothing is lost if the page redraws first
                t.start()
            w.valueChanged.connect(touched)
            return w
        if default is None:      # optional number, blank = automatic
            w = QLineEdit("" if v is None else f"{v:g}")
            w.setPlaceholderText("Automatic")
            w.setFixedWidth(160)

            def _num(ww=w, k=key):
                t = ww.text().strip().replace(",", ".")
                if not t:
                    return self._save_setting(k, None)
                try:
                    val = float(t)
                except ValueError:
                    ww.setText("" if getattr(config, k) is None else f"{getattr(config, k):g}")
                    return self.toast("Please type a number, or leave it empty for automatic.")
                lim = 90 if k.endswith("_LAT") else 180 if k.endswith("_LON") else None
                if lim and abs(val) > lim:
                    ww.setText("" if getattr(config, k) is None else f"{getattr(config, k):g}")
                    return self.toast(f"That should be between -{lim} and {lim}.")
                self._save_setting(k, val)
            w.editingFinished.connect(_num)
            return w
        if isinstance(default, str):
            w = QLineEdit(v or "")
            w.setMinimumWidth(180)
            w.setMaximumWidth(280)
            w.editingFinished.connect(lambda ww=w, k=key: self._save_setting(k, ww.text().strip()))
            if not re.search(r"KEY|PASSWORD|TOKEN|SECRET", key):
                return w
            w.setEchoMode(QLineEdit.EchoMode.Password)
            w.setPlaceholderText("Paste here")
            holder = QWidget()
            h = QHBoxLayout(holder)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(4)
            h.addWidget(w)
            eye = IconButton("eye", "Show what's typed", size=30)

            def peek(_=False, ww=w, b=eye):
                show = ww.echoMode() == QLineEdit.EchoMode.Password
                ww.setEchoMode(QLineEdit.EchoMode.Normal if show else QLineEdit.EchoMode.Password)
                b.setIcon(ui.icon("eye_off" if show else "eye", C["dim"], 16))
                b.setToolTip("Hide it" if show else "Show what's typed")
            eye.clicked.connect(peek)
            h.addWidget(eye)
            return holder
        if isinstance(default, list):
            return ui.button(f"Edit list ({len(v or [])})", "", lambda _=False, k=key: self._edit_list(k))
        if key == "ALIASES":
            return ui.button(f"Edit nicknames ({len(v or {})})", "", self._edit_aliases)
        return None

    def _flush_pending(self):
        for commit in list(self._flush.values()):
            try:
                commit()
            except RuntimeError:                 # its widget is already gone
                pass
        self._flush.clear()

    def _edit_list(self, key: str):
        cur = getattr(config, key) or []
        vals = ui.FormDialog.ask(self, _human(key), [
            ("items", "One per line", "", True, "\n".join(str(x) for x in cur))], "Save")
        if vals is None:
            return
        self._save_setting(key, [ln.strip() for ln in vals["items"].splitlines() if ln.strip()], rerender=True)

    def _edit_aliases(self):
        raw = config.USER_CONFIG.read_text() if config.USER_CONFIG.exists() else ""
        if re.search(r"^\s*\[aliases\]", raw, re.M):
            self.toast("Your settings file has its own [aliases] section; edit it there.")
            return self._edit()
        cur = config.ALIASES or {}
        vals = ui.FormDialog.ask(self, "App nicknames", [
            ("items", "One per line: what you say = the app to open", "my editor = visual studio code", True,
             "\n".join(f"{k} = {x}" for k, x in cur.items()))], "Save")
        if vals is None:
            return
        out = {}
        for ln in vals["items"].splitlines():
            if "=" in ln:
                k, _, x = ln.partition("=")
                if k.strip() and x.strip():
                    out[k.strip().lower()] = x.strip().lower()
        self._save_setting("ALIASES", out, rerender=True)

    @staticmethod
    def _check(key: str, value, default):
        """The same rules config.py applies when it loads the file, applied before saving, so what is
        on screen is what Delilah will actually use. Returns the cleaned value or raises ValueError."""
        if value is None:
            return None
        if isinstance(default, list):
            value = [str(x).strip() for x in value if str(x).strip()]
            if key in PHRASE_LISTS:
                value = list(dict.fromkeys(x.lower() for x in value))
            if key == "WAKE_PHRASES" and not value:
                raise ValueError("Delilah needs at least one wake phrase")
            if key in ("WAKE_PHRASES", "CANCEL_PHRASES"):
                other = getattr(config, "CANCEL_PHRASES" if key == "WAKE_PHRASES" else "WAKE_PHRASES")
                both = sorted(set(value) & set(other))
                if both:
                    raise ValueError(f"“{both[0]}” can't both wake Delilah and cancel her")
            if key in config.MULTI_CHOICES:
                value = [x for x in config.MULTI_CHOICES[key] if x in value]
            return value
        if isinstance(default, dict):
            return value
        if default is None:
            return float(value)
        value = config._coerce(key, value, default)
        if key in config.CHOICES and value not in config.CHOICES[key]:
            raise ValueError(f"choose one of: {', '.join(config.CHOICES[key])}")
        for k, lo, hi in config.RANGES:
            if k == key and not lo <= value <= hi:
                raise ValueError(f"must be between {lo:g} and {hi:g}")
        if key == "SEARCH_URL" and "{}" not in value:
            raise ValueError("the address needs {} where the search words go")
        return value

    def _save_setting(self, key: str, value, rerender: bool = False, quiet: bool = False):
        default = config._DEFAULTS[key]
        old = getattr(config, key)
        try:
            value = self._check(key, value, default)
            if isinstance(default, dict) and isinstance(value, dict):
                # user file keeps only what differs from the built-ins; config merges them back
                diff = {k: x for k, x in value.items() if default.get(k) != x}
                value = {**default, **diff}
                if value == old:
                    return
                if diff:
                    save_user_config_keys({key.lower(): f"{key.lower()} = {_toml_value(diff)}"})
                else:
                    remove_user_config_key(key.lower())
            elif value is None or value == default:
                value = default
                if value == old and type(value) is type(old):
                    return
                remove_user_config_key(key.lower())
            else:
                if value == old and type(value) is type(old):
                    return                       # nothing changed: no write, no toast
                save_user_config_keys({key.lower(): f"{key.lower()} = {_toml_value(value)}"})
        except Exception as e:
            self.toast(f"{_human(key)} not saved: {e}")
            self._render_settings()              # put the control back to what is really saved
            return
        setattr(config, key, value)
        self._pending.add(key)
        n = len(self._pending)
        self.restart_lbl.setText(f"{n} change{'s' if n != 1 else ''} saved. Restart Delilah so she starts using "
                                 f"{'them' if n != 1 else 'it'}.")
        self.restart_bar.show()
        n_changed = len(self._changed_keys())
        self.changed_lbl.setText(f"Only what I've changed ({n_changed})" if n_changed else "Only what I've changed")
        row = self._rows.get(key)
        if rerender or row is None:
            self._render_settings()
        else:
            try:
                row._reset_btn.setVisible(value != default and row._editable)
                row._dot.setVisible(value != default)
            except RuntimeError:
                pass
        fit = self._fit_for(key) if value is True else None
        if fit and fit["level"] == "poor":
            self.toast(f"{_human(key)} is on, but this computer will be slower for it. You can switch it back off here.")
        elif not quiet:
            self.toast(f"{_human(key)} saved" if value != default else f"{_human(key)} is back to its default")
