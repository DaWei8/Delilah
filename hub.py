#!/usr/bin/env python3
"""Delilah Hub: see and manage everything Delilah does and stores.

Built on ui_kit.py (Delilah's design system). Pages:
  Today      Overview · To-Do · Alarms & Reminders · Calendar
  Knowledge  Knowledge Base · Memory · Browser
  System     History · Data · Logs · Settings
Reads the same local databases as the assistant, so it works whether or not she is running.

This file is the window (sidebar, top bar, navigation, command palette). Each page lives in
hub_pages/<page>.py; shared helpers (Page template, run_bg, settings file I/O) are in hub_pages/common.py.

    .venv/bin/python hub.py [--page=history]
"""

import datetime as dt
import json
import os
import subprocess
import sys
import time

# Delilah's browser is a tool, not a daily browser: keep Chromium small. At most two page processes,
# low-memory mode, no background downloads/sync/translate, a 64 MB disk cache.
LEAN_BROWSER_FLAGS = ("--no-sandbox --renderer-process-limit=2 --process-per-site --enable-low-end-device-mode "
                      "--disable-background-networking --disable-component-update --disable-sync "
                      "--disable-default-apps --disable-breakpad --disk-cache-size=67108864 "
                      "--disable-features=MediaRouter,OptimizationHints,Translate,BackForwardCache")
os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "") + " " +
                                            LEAN_BROWSER_FLAGS).strip()

from importlib import import_module
from PyQt6.QtCore import QCoreApplication, QEvent, QSize, Qt, QTimer
from PyQt6.QtGui import QFontMetrics, QIcon, QKeySequence, QShortcut
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import (
    QApplication, QBoxLayout, QButtonGroup, QDialog, QFrame, QHBoxLayout, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMenu, QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QToolButton, QVBoxLayout,
    QWidget,
)

QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

import config
import store
import timers as tdb
import ui_kit as ui
from ui_kit import ACCENT, C, Chip, Dot, IconButton, Segmented, text

from hub_pages.common import _sync_theme_globals, assistant_running, label, run_bg, save_user_config_keys
from hub_pages.widgets import AudioWaveform, OrbGroup, StateOrb

SOCKET_NAME = "delilah-hub"

PAGE_SPECS: dict[str, tuple[str, str]] = {
    "overview": ("hub_pages.overview", "OverviewPage"),
    "inbox": ("hub_pages.inbox", "InboxPage"),
    "planner": ("hub_pages.schedule", "SchedulePage"),
    "work": ("hub_pages.work", "WorkPage"),
    "meetings": ("hub_pages.meetings", "MeetingsPage"),
    "automations": ("hub_pages.automations", "AutomationsPage"),
    "clipboard": ("hub_pages.clipboard", "ClipboardPage"),
    "connections": ("hub_pages.connections", "ConnectionsPage"),
    "reader": ("hub_pages.reader", "ReaderPage"),
    "browser": ("hub_pages.browser", "BrowserPage"),
    "news": ("hub_pages.news", "NewsPage"),
    "money": ("hub_pages.money", "MoneyPage"),
    "kb": ("hub_pages.knowledge", "KnowledgePage"),
    "memory": ("hub_pages.memory", "MemoryPage"),
    "personality": ("hub_pages.personality", "PersonalityPage"),
    "contacts": ("hub_pages.contacts", "ContactsPage"),
    "data": ("hub_pages.data", "DataPage"),
    "logs": ("hub_pages.logs", "LogsPage"),
    "devices": ("hub_pages.devices", "DevicesPage"),
    "history": ("hub_pages.history", "HistoryPage"),
    "storage": ("hub_pages.system", "SystemPage"),
    "settings": ("hub_pages.settings", "SettingsPage"),
}


def _create_page(key: str) -> QWidget:
    if key == "browser":
        try:
            import PyQt6.QtWebEngineWidgets  # noqa: F401
        except Exception:
            pass
    mod_name, cls_name = PAGE_SPECS[key]
    cls = getattr(import_module(mod_name), cls_name)
    return cls()


class _LazyPages(dict):
    """On-demand page dictionary: constructs pages only when accessed, keeping `.loaded` for fast theme/tick passes."""

    def __init__(self, loader):
        super().__init__()
        self._loader = loader
        self.loaded: dict[str, QWidget] = {}

    def register_ready(self, key: str, widget: QWidget):
        self.loaded[key] = widget
        super().__setitem__(key, widget)

    def __getitem__(self, key: str):
        if key in self.loaded:
            return self.loaded[key]
        if key in PAGE_SPECS:
            return self._loader(key)
        return super().__getitem__(key)

    def get(self, key: str, default=None):
        if key in self.loaded:
            return self.loaded[key]
        if key in PAGE_SPECS:
            try:
                return self._loader(key)
            except Exception:
                return default
        return super().get(key, default)


# ---------------------------------------------------------------------- window
QSS = ui.QSS
NAV = [
    ("Today", [("overview", "Overview", True, "overview"), ("inbox", "Inbox", True, "mail"),
               ("planner", "Planner", True, "calendar"),
               ("work", "Work Analytics", True, "overview")]),
    ("Tools", [("meetings", "Meetings", True, "meeting"),
               ("reader", "Book Reader", True, "book"),
               ("automations", "Automations", True, "bolt"),
               ("clipboard", "Clipboard", True, "clipboard"),
               ("apps", "Apps", None, "apps"),
               ("news", "News", True, "news"),
               ("money", "Finance", True, "wallet")]),   # key stays "money": saved links and voice commands use it
    ("System", [("library", "Knowledge & Data", None, "kb"),
                ("devices", "Devices", True, "bluetooth"),
                ("history", "History", True, "history"), ("storage", "System Performance", True, "cpu"),   # key stays "storage": saved links use it
                ("settings", "Settings", True, "settings")]),
]
# Nav items whose class is None are tab groups: one sidebar entry, one tab per page.
# Each tab keeps its own key, so show_page("memory") / pages["kb"] work as before.
TAB_GROUPS = {
    "apps": [("connections", "Connected apps", "connections"),
             ("browser", "Browser", "browser")],
    "library": [("kb", "Knowledge base", "kb"), ("memory", "Memory", "memory"),
                ("personality", "Personality", "personality"), ("contacts", "Contacts", "contacts"),
                ("data", "Data", "data"), ("logs", "Logs", "logs")],
}
PAGES = [(k, name, cls) for _, items in NAV for k, name, cls, _ in items]


def _scroll_wrap(page: QWidget) -> QWidget:
    if not getattr(type(page), "scrolls", True):
        return page
    sc = QScrollArea()
    sc.setWidgetResizable(True)
    sc.setFrameShape(QFrame.Shape.NoFrame)
    sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    sc.setWidget(page)
    sc.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
    return sc


# Pages that stay alive behind a tab group but get no tab of their own. Delilah opens them when she needs
# them (WhatsApp drafts, app sign-ins, showing a web page); you never have to go looking for them.
HIDDEN_TABS = {"browser"}
# Sidebar entries you can switch off in Settings (everything under Tools except Apps). A hidden tool
# only leaves the sidebar and the search palette: it keeps working, and its page still opens when
# Delilah or a link asks for it.
HIDEABLE_NAV = [k for g, items in NAV if g == "Tools" for k, _n, _c, _i in items if k != "apps"]


def hidden_nav() -> set[str]:
    try:
        return set(json.loads(store.get_setting("hub_hidden_nav", "[]") or "[]")) & set(HIDEABLE_NAV)
    except Exception:
        return set()


def set_nav_hidden(key: str, hidden: bool):
    cur = hidden_nav()
    (cur.add if hidden else cur.discard)(key)
    store.set_setting("hub_hidden_nav", json.dumps(sorted(cur)))


class TabGroup(QWidget):
    """Several pages behind one sidebar entry, switched by a pill tab row above them (materialized lazily per tab)."""

    def __init__(self, tab_specs: list[tuple[str, str]], loader):
        super().__init__()
        self._loader = loader
        self._keys = [k for k, _l in tab_specs]
        self.pages: dict[str, QWidget] = {}
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        vis_specs = [(k, lbl) for k, lbl in tab_specs if k not in HIDDEN_TABS]
        self.seg = Segmented(vis_specs)
        self._current = self.seg.current
        self.seg.changed.connect(self._show)
        # the tab row scrolls sideways on narrow windows instead of squashing
        bar_sc = QScrollArea()
        bar_sc.setWidgetResizable(True)
        bar_sc.setFrameShape(QFrame.Shape.NoFrame)
        bar_sc.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        bar_sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        bar_in = QWidget()
        bar_in.setObjectName("navcanvas")
        bh = QHBoxLayout(bar_in)
        bh.setContentsMargins(0, 0, 0, 4)
        bh.addWidget(self.seg)
        bh.addStretch()
        bar_sc.setWidget(bar_in)
        bar_sc.setFixedHeight(self.seg.sizeHint().height() + 18)
        bar_sc.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        self._bar_sc = bar_sc
        self._bar_row = QHBoxLayout()
        if len(vis_specs) > 1:
            self._bar_row.setContentsMargins(40, 18, 40, 0)
            self._bar_row.addStretch(1)
            self._bar_row.addWidget(bar_sc, 100)
            self._bar_row.addStretch(1)
            v.addLayout(self._bar_row)
        else:
            bar_sc.hide()
        self.stack = QStackedWidget()
        self._idx = {}
        self._placeholders: dict[str, QWidget] = {}
        for k, _l in tab_specs:
            ph = QWidget()
            self.stack.addWidget(ph)
            self._idx[k] = self.stack.count() - 1
            self._placeholders[k] = ph
        v.addWidget(self.stack, 1)

    def ensure_tab(self, key: str) -> QWidget:
        if key in self.pages:
            return self.pages[key]
        pg = _create_page(key)
        wrapped = _scroll_wrap(pg)
        idx = self._idx[key]
        old = self.stack.widget(idx)
        self.stack.insertWidget(idx, wrapped)
        self.stack.removeWidget(old)
        old.deleteLater()
        self.pages[key] = pg
        return pg

    @property
    def current(self) -> str:
        return self._current

    def current_page(self) -> QWidget:
        key = self._current or self._keys[0]
        return self._loader(key)

    def select(self, key: str):
        if key not in self._idx:
            return
        if key in self.seg.buttons:
            self.seg.select(key)
        else:   # a page with no tab: nothing in the row is selected, so any tab click leaves it again
            for b in self.seg.buttons.values():
                b.setChecked(False)
            self.seg.current = None
        self._show(key)

    def _show(self, key: str):
        self._current = key
        pg = self._loader(key)
        self.stack.setCurrentIndex(self._idx[key])
        b = self.seg.buttons.get(key)
        if b is not None:
            QTimer.singleShot(0, lambda b=b: self._bar_sc.ensureWidgetVisible(b, 24, 0))
        col = getattr(pg, "column", None)   # line the tabs up with the page's reading column
        self._bar_sc.setMaximumWidth(col.maximumWidth() if col is not None else 16777215)
        try:
            pg.refresh()
        except Exception:
            pass

    def resizeEvent(self, e):
        super().resizeEvent(e)
        w = self.width()
        side = 40 if w >= 960 else 24 if w >= 620 else 16
        self._bar_row.setContentsMargins(side, 18 if w >= 620 else 12, side, 0)
# Old page names still work (voice commands, links): calendar, alarms and reminders share one page
PAGE_ALIASES = {"finance": "money", "finances": "money", "spending": "money", "budget": "money", "transactions": "money", "meeting": "meetings", "notes": "meetings", "meeting notes": "meetings", "todo": "planner", "tasks": "planner", "alarms": "planner", "to-do": "planner",
                "automation": "automations", "workflows": "automations", "email": "inbox", "mail": "inbox", "gmail": "inbox", "notifications": "inbox", "headlines": "news", "messages": "inbox", "calendar": "planner", "schedule": "planner", "reminders": "planner", "timers": "planner"}


class NavItem(QPushButton):
    """Pill nav button: icon + name + count; icon only when the sidebar is collapsed."""

    def __init__(self, key, name, ico):
        super().__init__()
        self.setObjectName("nav")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.key, self.ico, self.label = key, ico, name
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 0, 14, 0)
        h.setSpacing(12)
        self.icon_lbl = ui.icon_label(ico, C["dim"], 20)
        h.addWidget(self.icon_lbl)
        self.name = text(name, "body")
        self.name.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.icon_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        h.addWidget(self.name, 1)
        self.count = text("", "navcount")
        self.count.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        h.addWidget(self.count)
        self._h = h
        self.toggled.connect(self._style)
        self._style(False)

    def _style(self, on):
        col = C["sel_ink"] if on else C["dim"]
        self.icon_lbl.setPixmap(ui.icon(self.ico, col, 20).pixmap(20, 20))
        self.name.setStyleSheet(f"color: {col}; font-weight: {600 if on else 450}; background: transparent;")

    def set_compact(self, compact: bool):
        self.name.setVisible(not compact)
        self.count.setVisible(not compact)
        self._h.setContentsMargins(0 if compact else 14, 0, 0 if compact else 14, 0)
        self._h.setAlignment(self.icon_lbl, Qt.AlignmentFlag.AlignHCenter if compact else Qt.AlignmentFlag(0))
        self.setToolTip(self.label if compact else "")

    def set_count(self, n):
        self.count.setText(str(n) if n else "")


class QuickTile(QPushButton):
    """Square-ish sidebar shortcut: icon on top, label + glyph below (reference: Explore / Create)."""

    def __init__(self, ico: str, label: str, glyph: str, dashed: bool = False, cb=None):
        super().__init__()
        self.setObjectName("quicktile")
        self.setProperty("dashed", "true" if dashed else "false")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(label)
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 10, 12, 10)
        v.setSpacing(6)
        self.ic = ui.icon_label(ico, C["text"], 20)
        v.addWidget(self.ic)
        h = QHBoxLayout()
        h.setSpacing(4)
        self.lbl = text(label, "quicklabel")
        self.glyph = ui.icon_label(glyph, C["dim"], 16)
        h.addWidget(self.lbl, 1)
        h.addWidget(self.glyph)
        v.addLayout(h)
        self._v = v
        for w in (self.ic, self.lbl, self.glyph):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        if cb:
            self.clicked.connect(cb)

    def set_compact(self, compact: bool):
        self.lbl.setVisible(not compact)
        self.glyph.setVisible(not compact)
        self._v.setAlignment(self.ic, Qt.AlignmentFlag.AlignHCenter if compact else Qt.AlignmentFlag(0))
        self.setMinimumHeight(52 if compact else 68)


class CommandPalette(QDialog):
    """Spotlight-style Ctrl+K palette to jump to pages, trigger quick actions, or run any command."""

    def __init__(self, hub_win: "Hub"):
        super().__init__(hub_win)
        self.hub_win = hub_win
        self.setWindowTitle("Command Palette")
        self.setModal(True)
        self.setMinimumWidth(560)
        self.setStyleSheet(
            f"QDialog {{ background: {C['surface']}; border: 1px solid {C['line']}; border-radius: 12px; }}"
            f"QListWidget {{ background: {C['bg']}; border: 1px solid {C['line']}; border-radius: 8px; padding: 4px; outline: none; }}"
            f"QListWidget::item {{ padding: 9px 12px; border-radius: 6px; color: {C['text']}; }}"
            f"QListWidget::item:selected {{ background: {ACCENT}; color: {C['accent_ink']}; }}"
        )
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 16, 16, 14)
        v.setSpacing(10)

        self.q_in = QLineEdit()
        self.q_in.setPlaceholderText("Jump to a page, run an action, or ask Delilah…")
        self.q_in.setMinimumHeight(40)
        self.q_in.textChanged.connect(self._rebuild)
        self.q_in.returnPressed.connect(self._trigger)
        self.q_in.installEventFilter(self)
        v.addWidget(self.q_in)

        self.lst = QListWidget()
        self.lst.setMinimumHeight(300)
        self.lst.itemActivated.connect(lambda _it: self._trigger())
        v.addWidget(self.lst)
        v.addWidget(text("↑↓ select · Enter run · Esc close", "faint"))

        self._rebuild()
        self.q_in.setFocus()

    def _actions(self) -> list[tuple[str, str, object]]:
        items: list[tuple[str, str, object]] = [
            ("Play Daily Briefing", "Weather, open tasks & today's schedule",
             lambda: self.hub_win.pages["overview"]._play_briefing()),
            ("Save Clipboard to Knowledge Base", "Store copied text as a searchable KB note",
             lambda: self.hub_win.pages["overview"]._clip_to_kb()),
            ("Add Clipboard as To-Do", "Turn copied line into a task",
             lambda: self.hub_win.run_command_text("add my clipboard to my to-do list")),
            ("Re-index Knowledge Base", "Scan connected folders for updates",
             lambda: self.hub_win.pages["kb"]._reindex()),
            ("Open WhatsApp Web", "Switch to Browser & load web.whatsapp.com",
             lambda: (self.hub_win.show_page("browser"),
                      self.hub_win.pages["browser"].open_login("https://web.whatsapp.com"))),
            ("Configure Cloud Boost (Gemini / Groq / OpenRouter)", "Optional free cloud reasoning & vision",
             lambda: (self.hub_win.show_page("settings"), self.hub_win.pages["settings"]._configure_cloud())),
            ("Edit Settings (config.toml)", "Open your user configuration overrides",
             lambda: self.hub_win.pages["settings"]._edit()),
        ]
        gone = hidden_nav()
        for group, nav_items in NAV:
            for key, name, _cls, _ico in nav_items:
                if key in gone:
                    continue
                items.append((f"Go to {name}", group, lambda k=key: self.hub_win.show_page(k)))
                for sk, sl, _sc in TAB_GROUPS.get(key, []):
                    if sk in HIDDEN_TABS:
                        continue
                    items.append((f"Go to {sl}", name, lambda k=sk: self.hub_win.show_page(k)))
        for tkey, th in ui.THEMES.items():
            items.append((f"Theme: {th['label']}", "Switch Hub & Delilah color theme",
                          lambda k=tkey: self.hub_win.apply_theme(k)))
        return items

    def _rebuild(self):
        q = self.q_in.text().strip()
        ql = q.lower()
        self.lst.clear()
        for title, sub, cb in self._actions():
            if not ql or ql in title.lower() or ql in sub.lower():
                it = QListWidgetItem(f"{title}   —   {sub}")
                it.setData(Qt.ItemDataRole.UserRole, cb)
                self.lst.addItem(it)
        if q:
            it = QListWidgetItem(f"Ask Delilah: “{q}”")
            it.setData(Qt.ItemDataRole.UserRole, lambda cmd=q: self.hub_win.run_command_text(cmd))
            self.lst.addItem(it)
        if self.lst.count():
            self.lst.setCurrentRow(0)

    def _trigger(self):
        it = self.lst.currentItem()
        if not it:
            return
        cb = it.data(Qt.ItemDataRole.UserRole)
        self.accept()
        if callable(cb):
            cb()

    def eventFilter(self, obj, ev):
        if obj is self.q_in and ev.type() == QEvent.Type.KeyPress:
            k = ev.key()
            if k in (Qt.Key.Key_Down, Qt.Key.Key_Up) and self.lst.count():
                row = self.lst.currentRow()
                nxt = min(self.lst.count() - 1, row + 1) if k == Qt.Key.Key_Down else max(0, row - 1)
                self.lst.setCurrentRow(nxt)
                return True
        return super().eventFilter(obj, ev)


class Hub(QMainWindow):
    def __init__(self, initial_page: str = "overview"):
        super().__init__()
        tdb.init_db()
        self.setWindowTitle("Delilah Hub")
        app_icon = config.BASE / "assets" / "delilah.png"
        if app_icon.exists():
            self.setWindowIcon(QIcon(str(app_icon)))
        self.resize(1280, 840)
        self.setMinimumSize(560, 520)
        root = QWidget()
        root.setObjectName("root")
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # sidebar: a floating frosted card (brand pill, quick tiles, pill nav, status)
        side = QWidget()
        side.setObjectName("sidewrap")
        self.side = side
        swl = QVBoxLayout(side)
        swl.setContentsMargins(16, 16, 0, 16)
        sidecard = QFrame()
        sidecard.setObjectName("sidecard")
        swl.addWidget(sidecard)
        sl = QVBoxLayout(sidecard)
        sl.setContentsMargins(12, 12, 12, 12)
        sl.setSpacing(10)

        brandbar = QFrame()
        brandbar.setObjectName("brandbar")
        brandbar.setMinimumHeight(58)
        bh = QHBoxLayout(brandbar)
        bh.setContentsMargins(12, 6, 6, 6)
        bh.setSpacing(10)
        side_orb = StateOrb(34)
        bh.addWidget(side_orb)
        self.brand_name = text("Delilah", "brandname")
        bh.addWidget(self.brand_name)
        # live voice waveform beside the name; in the collapsed sidebar it takes the menu button's
        # place while Delilah is listening or speaking (click it to expand the sidebar)
        self.waveform = AudioWaveform(ink="primary_ink")
        self.waveform.setToolTip("Delilah's voice")
        self.waveform.mode_changed.connect(lambda _m: self._update_brand())
        self.waveform.clicked.connect(lambda: self._compact and self._toggle_sidebar())
        bh.addWidget(self.waveform)
        bh.addStretch(1)
        self._brand_gap = bh.itemAt(bh.count() - 1).spacerItem()
        self.menu_btn = QToolButton()
        self.menu_btn.setObjectName("brandmenu")
        self.menu_btn.setIcon(ui.icon("menu", C["primary_ink"], 22))
        self.menu_btn.setIconSize(QSize(22, 22))
        self.menu_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.menu_btn.setToolTip("Collapse or expand the sidebar")
        self.menu_btn.clicked.connect(self._toggle_sidebar)
        bh.addWidget(self.menu_btn)
        self._bh = bh
        sl.addWidget(brandbar)

        self.quick_tiles = [
            QuickTile("search", "Search", "forward", cb=self._open_palette),
            QuickTile("todo", "New task", "plus", dashed=True, cb=self._new_task),
        ]
        qrow = QHBoxLayout()
        qrow.setSpacing(8)
        for qt in self.quick_tiles:
            qrow.addWidget(qt, 1)
        self._qrow = qrow
        sl.addLayout(qrow)

        nav_sc = QScrollArea()
        nav_sc.setWidgetResizable(True)
        nav_sc.setFrameShape(QFrame.Shape.NoFrame)
        nav_sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        nav_sc.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)   # wheel still scrolls
        navw = QWidget()
        navw.setObjectName("navcanvas")
        nl = QVBoxLayout(navw)
        nl.setContentsMargins(0, 0, 2, 0)
        nl.setSpacing(8)
        nav_sc.setWidget(navw)
        sl.addWidget(nav_sc, 1)

        self.stack = QStackedWidget()
        self.pages = _LazyPages(self._ensure_page)
        self.nav_items, self._index = {}, {}
        self._nav_groups = []
        self._tab_group_key: dict[str, str] = {}
        self._tab_groups_built: dict[str, TabGroup] = {}
        self._slot_placeholders: dict[str, QWidget] = {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        for gname, items in NAV:
            glbl = text(gname, "navgroup")
            self._nav_groups.append(glbl)
            nl.addWidget(glbl)
            for key, name, cls, ico in items:
                it = NavItem(key, name, ico)
                it.clicked.connect(lambda _=False, k=key: self.show_page(k))
                group.addButton(it)
                self.nav_items[key] = it
                nl.addWidget(it)
                ph = QWidget()
                self.stack.addWidget(ph)
                idx_slot = self.stack.count() - 1
                self._index[key] = idx_slot
                self._slot_placeholders[key] = ph
                if cls is None:   # tab group: built lazily on first visit
                    for sk, _sl, _sc in TAB_GROUPS[key]:
                        self._index[sk] = idx_slot
                        self._tab_group_key[sk] = key
                        self.nav_items[sk] = it
        nl.addStretch()
        self.status_wrap = QWidget()
        self.status_box = QVBoxLayout(self.status_wrap)
        self.status_box.setContentsMargins(6, 4, 6, 0)
        self.status_box.setSpacing(6)
        sl.addWidget(self.status_wrap)
        self.mode_switch = Segmented([("blue", "Dark"), ("white", "Light")],
                                     current="white" if ui.CURRENT_THEME == "white" else "blue")
        self.mode_switch.changed.connect(lambda k: self.apply_theme(k))
        sl.addWidget(self.mode_switch)
        self._force_compact = None   # None: follow the window width; True/False: the menu button's choice
        self._compact = None

        # main column: top bar (search pill + round buttons) over the pages
        main_col = QWidget()
        main_col.setObjectName("navcanvas")
        ml = QVBoxLayout(main_col)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(0)
        topbar = QFrame()
        topbar.setObjectName("topbar")
        tbl = QHBoxLayout(topbar)
        tbl.setContentsMargins(24, 16, 24, 6)
        tbl.setSpacing(10)
        self._tbl = tbl
        self.search_pill = QPushButton()
        self.search_pill.setObjectName("searchpill")
        self.search_pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.search_pill.setToolTip("Search pages and actions, or ask Delilah (Ctrl+K)")
        self.search_pill.setMaximumWidth(560)
        self.search_pill.clicked.connect(self._open_palette)
        sp = QHBoxLayout(self.search_pill)
        sp.setContentsMargins(16, 6, 6, 6)
        sp.setSpacing(10)
        s_ic = ui.icon_label("search", C["text"], 20)
        self.search_hint = text("Search or ask Delilah", "searchhint")
        task_btn = QPushButton("+ Task")
        task_btn.setObjectName("pillprimary")
        task_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        task_btn.setToolTip("Add a task")
        task_btn.clicked.connect(self._new_task)
        for w in (s_ic, self.search_hint):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        sp.addWidget(s_ic)
        sp.addWidget(self.search_hint, 1)
        sp.addWidget(task_btn)
        # the search pill sits in the middle of the bar: a spacer on the left mirrors whatever is on the right
        self._top_left = QWidget()
        self._top_left.setFixedWidth(0)
        tbl.addWidget(self._top_left)
        tbl.addStretch(1)
        tbl.addWidget(self.search_pill, 100)
        tbl.addStretch(1)
        self._top_right = QWidget()
        tr = QHBoxLayout(self._top_right)
        tr.setContentsMargins(0, 0, 0, 0)
        tr.setSpacing(10)
        self.cmd_state = text("", "faint")
        tr.addWidget(self.cmd_state)
        # date + time card, same height as the search pill; ticks over on the minute
        self.clock_wrap = QFrame()
        self.clock_wrap.setObjectName("clockcard")
        self.clock_wrap.setFixedHeight(52)
        ck = QHBoxLayout(self.clock_wrap)
        ck.setContentsMargins(16, 0, 18, 0)
        ck.setSpacing(12)
        dbox = QVBoxLayout()
        dbox.setSpacing(0)
        self.day_lbl = text("", "clockday")
        self.date_lbl = text("", "clockdate")
        dbox.addStretch()
        dbox.addWidget(self.day_lbl)
        dbox.addWidget(self.date_lbl)
        dbox.addStretch()
        ck.addLayout(dbox)
        sep = QFrame()
        sep.setObjectName("clocksep")
        sep.setFixedSize(1, 26)
        ck.addWidget(sep, 0, Qt.AlignmentFlag.AlignVCenter)
        self.clock_lbl = text("", "clocktime")
        ck.addWidget(self.clock_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        tr.addWidget(self.clock_wrap)
        tbl.addWidget(self._top_right)
        self._tick_clock()
        self._clock_timer = QTimer(self)
        self._clock_timer.timeout.connect(self._tick_clock)
        self._clock_timer.start(1000)
        ml.addWidget(topbar)

        # Live Action Trace strip (driven by Delilah over the UI Command Bus)
        self.trace_bar = QFrame()
        self.trace_bar.setObjectName("tracebar")
        self.trace_bar.setStyleSheet(self._trace_qss())
        tl = QHBoxLayout(self.trace_bar)
        tl.setContentsMargins(16, 8, 10, 8)
        tl.setSpacing(10)
        self.trace_dot = Dot(ACCENT, 8)
        self.trace_title = text("", "small")
        self.trace_title.setStyleSheet(f"color: {C['text']}; font-weight: 600;")
        self.trace_detail = text("", "faint")
        self.trace_steps = QHBoxLayout()
        self.trace_steps.setSpacing(6)
        tl.addWidget(self.trace_dot)
        tl.addWidget(self.trace_title)
        tl.addWidget(self.trace_detail, 1)
        tl.addLayout(self.trace_steps)
        tl.addWidget(ui.button("×", "ghost", lambda: self.trace_bar.hide()))
        self.trace_bar.hide()
        trace_wrap = QHBoxLayout()
        trace_wrap.setContentsMargins(24, 8, 24, 0)
        trace_wrap.addWidget(self.trace_bar)
        ml.addLayout(trace_wrap)

        ml.addWidget(self.stack, 1)
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self._open_palette)
        for i, (key, *_r) in enumerate(PAGES[:9]):
            QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self, activated=lambda k=key: self.show_page(k))

        lay.addWidget(side)
        lay.addWidget(main_col, 1)
        self.setCentralWidget(root)

        self.orb = OrbGroup(side_orb)
        self.cmd_in = None
        self._apply_responsive()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(2500)
        self._last_kb_watch = 0.0
        self._last_badges_t = 0.0
        start_key = PAGE_ALIASES.get(initial_page or "overview", initial_page or "overview")
        if start_key not in self._index:
            start_key = "overview"
        self._pending_initial_page = start_key
        self.nav_items[start_key].setChecked(True)
        QTimer.singleShot(16, lambda k=start_key: self.show_page(k))
        QTimer.singleShot(180, self._update_shell)
        QTimer.singleShot(4000, self._update_notice)

    def _ensure_tab_group(self, gkey: str) -> TabGroup:
        tg = self._tab_groups_built.get(gkey)
        if tg is not None:
            return tg
        tg = TabGroup([(sk, sl) for sk, sl, _s in TAB_GROUPS[gkey]], self._ensure_page)
        idx = self._index[gkey]
        old = self.stack.widget(idx)
        self.stack.insertWidget(idx, tg)
        self.stack.removeWidget(old)
        old.deleteLater()
        self._slot_placeholders.pop(gkey, None)
        self._tab_groups_built[gkey] = tg
        self.pages.register_ready(gkey, tg)
        return tg

    def _ensure_page(self, key: str) -> QWidget:
        if key in self.pages.loaded:
            return self.pages.loaded[key]
        if key in TAB_GROUPS:
            return self._ensure_tab_group(key)
        gkey = self._tab_group_key.get(key)
        if gkey is not None:
            tg = self._ensure_tab_group(gkey)
            pg = tg.ensure_tab(key)
            self.pages.register_ready(key, pg)
            return pg
        pg = _create_page(key)
        wrapped = _scroll_wrap(pg)
        idx = self._index[key]
        old = self.stack.widget(idx)
        self.stack.insertWidget(idx, wrapped)
        self.stack.removeWidget(old)
        old.deleteLater()
        self._slot_placeholders.pop(key, None)
        self.pages.register_ready(key, pg)
        if key == "overview" and hasattr(pg, "big_orb") and hasattr(self, "orb"):
            self.orb.add(pg.big_orb)
            self.cmd_in = pg.ask_in
            pg.ask_in.returnPressed.connect(self._run_quick_cmd)
            pg.send_btn.clicked.connect(self._run_quick_cmd)
        return pg

    def _update_notice(self):
        """Once after an update say what's new; otherwise, once a day, look for a newer version and mention it.
        Nothing is ever installed from here: that takes a press of Update in Settings."""
        import updater
        try:
            new = updater.just_updated()
            if new:
                notes = new.get("notes") or []
                return ui.toast(self, f"Delilah is now {new['version']}" + (f": {notes[0]}" if notes else ""),
                                "What's new", lambda: self.show_page("settings"))
            if not (config.AUTO_UPDATE_CHECK and updater.configured()) or time.time() - updater.last_checked() < 86400:
                return
        except Exception:
            return

        def work():
            try:
                return updater.check(force=True)
            except Exception:
                return None

        def done(info):
            if isinstance(info, dict):
                ui.toast(self, f"Delilah {info['version']} is available", "See update", lambda: self.show_page("settings"))

        run_bg(work, done)

    # --------------------------------------------------------------- UI Command Bus
    def _balance_topbar(self):
        """Keep the left spacer as wide as the clock side, so the search pill stays centred."""
        tr = self._top_right.layout()
        tr.activate()
        self._top_left.setFixedWidth(tr.sizeHint().width() if any(
            tr.itemAt(i).widget().isVisibleTo(self._top_right) and (tr.itemAt(i).widget() is not self.cmd_state
                                                                   or self.cmd_state.text())
            for i in range(tr.count())) else 0)

    def _tick_clock(self):
        if hasattr(self, "_top_left"):
            self._balance_topbar()
        now = dt.datetime.now()
        t = now.strftime("%H:%M")
        if self.clock_lbl.text() != t:
            self.clock_lbl.setText(t)
            self.day_lbl.setText(now.strftime("%A").upper())
            self.date_lbl.setText(f"{now.day} {now:%B}")
            self.clock_wrap.setToolTip(f"{now:%A} {now.day} {now:%B %Y}")

    def apply_theme(self, name: str, persist: bool = True) -> dict:
        key = (name or "blue").strip().lower()
        key = {"light": "white", "daylight": "white", "dark": "black", "oled": "black",
               "emerald": "green", "purple": "violet", "indigo": "violet",
               "teal": "cyan", "gold": "amber", "orange": "amber", "yellow": "amber"}.get(key, key)
        if key not in ui.THEMES:
            return {"ok": False, "error": f"Unknown theme {name}"}
        qss = ui.apply_theme(key)
        config.THEME = key
        _sync_theme_globals()
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(qss)
        self.trace_bar.setStyleSheet(self._trace_qss())
        self.trace_title.setStyleSheet(f"color: {C['text']}; font-weight: 600;")
        for idx in range(self.stack.count()):
            w = self.stack.widget(idx)
            if isinstance(w, QScrollArea):
                w.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        hp = self.pages.loaded.get("history")
        if hp:
            for sc in hp.findChildren(QScrollArea):
                sc.setStyleSheet("QScrollArea { background: transparent; }")
            cv = hp.findChild(QWidget, "listcanvas")
            if cv:
                cv.setStyleSheet("QWidget#listcanvas { background: transparent; }")
        for it in self.nav_items.values():
            it._style(it.isChecked())
        self.menu_btn.setIcon(ui.icon("menu", C["primary_ink"], 22))
        self.orb.set_state(self.orb._state)
        self.waveform.update()
        self._status_key = None
        self._update_shell()
        for pg in self.pages.loaded.values():
            if hasattr(pg, "_sig"):
                pg._sig = None
        sp = self.pages.loaded.get("settings")
        if sp:
            sp._health_t = 0.0
            sp._render_themes()
            sp._render_settings()
        try:
            self._current().refresh()
        except Exception:
            pass
        if persist:
            save_user_config_keys({"theme": f"theme = {json.dumps(key)}"})
            ui.toast(self, f"Theme switched to {ui.THEMES[key]['label']}.")
        return {"ok": True, "theme": key}

    @staticmethod
    def _trace_qss() -> str:
        return (f"QFrame#tracebar {{ background: {C['card']}; border: 1px solid {C['glass_line']}; border-radius: 16px; }}")

    def _open_palette(self):
        CommandPalette(self).exec()

    def _new_task(self):
        self.show_page("planner")
        tp = self.pages.get("planner")
        if tp is not None and hasattr(tp, "composer"):
            tp.kind.setCurrentText("Task")
            tp.composer.input.setFocus()

    # --------------------------------------------------------------- responsive shell
    def _toggle_sidebar(self):
        self._force_compact = not bool(self._compact)
        self._apply_responsive()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply_responsive()

    def _apply_responsive(self):
        if not hasattr(self, "orb"):
            return
        w = self.width()
        compact = self._force_compact if self._force_compact is not None else w < 1120
        if compact != self._compact:
            self._compact = compact
            self.side.setFixedWidth(108 if compact else 288)
            self.brand_name.setVisible(not compact)
            self._bh.setContentsMargins(6 if compact else 12, 6, 6, 6)
            # collapsed: no gap, so the one control left (menu or waveform) sits in the middle
            self._brand_gap.changeSize(0, 0, QSizePolicy.Policy.Fixed if compact
                                       else QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
            centre = Qt.AlignmentFlag.AlignCenter if compact else Qt.AlignmentFlag.AlignVCenter
            self._bh.setAlignment(self.waveform, centre)
            self._bh.setAlignment(self.menu_btn, centre)
            self._bh.invalidate()
            self.orb.orbs[0].setVisible(not compact)
            for qt in self.quick_tiles:
                qt.set_compact(compact)
            self._qrow.setDirection(QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight)
            for it in self.nav_items.values():
                it.set_compact(compact)
            self.apply_nav_visibility()         # group headings: hidden when collapsed or emptied in Settings
            self.status_wrap.setVisible(not compact)
            self.mode_switch.setVisible(not compact)
            self._update_brand()
        # top bar: drop the extras before the search pill gets cramped
        self.clock_wrap.setVisible(w >= 980)
        self._balance_topbar()
        self.search_hint.setText("Search or ask Delilah" if w >= 700 else "Search")
        self._tbl.setContentsMargins(24 if w >= 760 else 14, 16, 24 if w >= 760 else 14, 6)

    def _update_brand(self):
        """Sidebar heading: orb, name and waveform when wide. Collapsed, only one thing fits beside
        the edges: the menu button, swapped for the waveform while she listens or speaks."""
        if self._compact is None:
            return
        live = self.waveform.active
        self.waveform.setVisible(not self._compact or live)
        self.menu_btn.setVisible(not (self._compact and live))
        self.waveform.setCursor(Qt.CursorShape.PointingHandCursor if self._compact else Qt.CursorShape.ArrowCursor)

    def update_trace(self, state: str, title: str, detail: str = "", steps: list | None = None):
        col = {"listening": C["info"], "searching": C["info"], "thinking": ACCENT,
               "done": C["good"], "error": C["bad"], "alarm": C["alarm"]}.get(state, ACCENT)
        self.orb.set_state(state)
        self.trace_dot.set(col)
        self.trace_title.setText(title or state.capitalize())
        fm = QFontMetrics(self.font())
        self.trace_detail.setText(fm.elidedText(detail or "", Qt.TextElideMode.ElideRight, 460))
        ui.clear_layout(self.trace_steps)
        steps_list = (steps or [])[:5]
        for idx, st in enumerate(steps_list):
            if idx > 0:
                self.trace_steps.addWidget(text("→", "faint"))
            self.trace_steps.addWidget(Chip(str(st), col))
        self.trace_bar.show()

    def control_ui(self, req: dict) -> dict:
        cmd = req.get("cmd", "")
        should_raise = bool(req.get("raise", False))

        def _bring():
            if should_raise:
                self.showNormal()
                self.raise_()
                self.activateWindow()

        if cmd == "ui_theme":
            return self.apply_theme(req.get("theme", "blue"), persist=bool(req.get("persist", True)))
        if cmd == "ui_voice":
            st = str(req.get("state", "idle")).strip().lower()
            self.orb.set_state(st)
            self.waveform.set_mode(st if st in ("listening", "speaking") else "idle")
            if st == "speaking":
                self.cmd_state.setText("Speaking…")
            elif st == "listening":
                self.cmd_state.setText("Listening…")
            elif self.cmd_state.text() in ("Speaking…", "Listening…"):
                self.cmd_state.setText("")
            return {"ok": True}
        if cmd == "ui_trace":
            self.update_trace(req.get("state", "done"), req.get("title", ""),
                              req.get("detail", ""), req.get("steps"))
            return {"ok": True}
        if cmd == "ui_toast":
            ui.toast(self, str(req.get("text", "")))
            return {"ok": True}
        if cmd == "ui_navigate":
            page = PAGE_ALIASES.get(req.get("page", "overview"), req.get("page", "overview"))
            self.show_page(page)
            _bring()
            return {"ok": True, "page": page}
        if cmd == "ui_kb_search":
            q = str(req.get("query", "")).strip()
            self.show_page("kb")
            kp = self.pages.get("kb")
            if kp and q:
                kp.q_in.setText(q)
                kp._search()
            _bring()
            return {"ok": True, "page": "kb", "query": q}
        if cmd == "ui_filter":
            page = req.get("page", "todo")
            page = PAGE_ALIASES.get(page, page)
            q = str(req.get("query", "")).strip()
            tab = str(req.get("tab", "")).strip().lower()
            self.show_page(page)
            pg = self.pages.get(page)
            if pg:
                if page == "planner":
                    tab = {"open": "task", "tasks": "task", "events": "event", "alarms": "alarm",
                           "reminders": "reminder", "timers": "timer"}.get(tab, tab)
                    if tab in ("all", "task", "event", "alarm", "reminder", "timer", "done"):
                        pg.filter.select(tab)
                    elif req.get("page") in ("todo", "tasks", "to-do"):
                        pg.filter.select("task")
                    pg.search.setText(q)
                    pg.refresh(True)
                elif page == "memory" and hasattr(pg, "search"):
                    pg.search.setText(q)
                    pg.refresh(True)
                elif page == "logs" and hasattr(pg, "filter"):
                    pg.filter.setText(q)
                    pg.refresh(True)
                elif page == "history" and hasattr(pg, "search"):
                    pg.search.setText(q)
                    pg.refresh(True)
            _bring()
            return {"ok": True, "page": page}
        if cmd == "ui_kb_reindex":
            kp = self.pages.get("kb")
            if kp:
                kp._reindex()
            return {"ok": True}
        return {"ok": False, "error": f"unknown ui cmd {cmd}"}

    # --------------------------------------------------------------- command bar
    def _run_quick_cmd(self):
        txt = self.cmd_in.text().strip()
        if not txt:
            return
        self.cmd_in.clear()
        self.run_command_text(txt)

    def run_command_text(self, txt: str):
        txt = (txt or "").strip()
        if not txt:
            return
        self.cmd_state.setText("Working…")
        self.orb.set_state("thinking")

        def _exec():
            if sys.platform == "win32":
                try:
                    import win_platform
                    resp = win_platform.send_cmd_bus_tcp({"cmd": txt, "speak": True}, timeout=55.0)
                    if isinstance(resp, dict) and resp.get("reply"):
                        return resp["reply"]
                except Exception:
                    pass
            else:
                import socket
                sock_path = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "delilah-cmd.sock")
                if os.path.exists(sock_path):
                    try:
                        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                            s.settimeout(55.0)
                            s.connect(sock_path)
                            s.sendall((json.dumps({"cmd": txt, "speak": True}) + "\n").encode("utf-8"))
                            buf = b""
                            while True:
                                ch = s.recv(4096)
                                if not ch:
                                    break
                                buf += ch
                        resp = json.loads(buf.decode("utf-8", errors="ignore").strip() or "{}")
                        if resp.get("reply"):
                            return resp["reply"]
                    except Exception:
                        pass
            r = subprocess.run([sys.executable, str(config.BASE / "assistant.py"), "--text", txt],
                               capture_output=True, text=True, timeout=60)
            lines = [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()]
            done = [ln for ln in lines if ln.startswith(("[done]", "[error]"))]
            return (done or lines or [r.stderr.strip()[:160] or "Done"])[-1]

        def _done(res):
            self.cmd_state.setText("")
            self.orb.set_state("done")
            s = str(res)
            if s.startswith("[") and "] " in s:
                s = s.split("] ", 1)[1]
            fm = QFontMetrics(self.font())
            ui.toast(self, fm.elidedText(s, Qt.TextElideMode.ElideRight, 620))
            pg = self._current()
            getattr(pg, "reload", pg.refresh)()   # pages that pace their own refreshes offer reload()

        run_bg(_exec, _done)

    # --------------------------------------------------------------- navigation
    def apply_nav_visibility(self):
        """Show or hide the sidebar entries the user switched off in Settings. A group heading goes
        when everything under it is hidden; if the page on screen was just hidden, go to Overview."""
        gone = hidden_nav()
        for key in HIDEABLE_NAV:
            self.nav_items[key].setVisible(key not in gone)
        compact = bool(self._compact)
        for (gname, items), lbl in zip(NAV, self._nav_groups):
            lbl.setVisible(not compact and any(k not in gone for k, _n, _c, _i in items))
        cur = next((k for k, it in self.nav_items.items() if it.isChecked()), "")
        if cur in gone:
            self.show_page("overview")

    def show_page(self, key: str):
        key = PAGE_ALIASES.get(key, key)
        if key not in self._index:
            return
        self.nav_items[key].setChecked(True)
        if key in TAB_GROUPS:
            tg = self._ensure_tab_group(key)
            self.stack.setCurrentIndex(self._index[key])
            tg.select(tg.current or TAB_GROUPS[key][0][0])
            return
        gkey = self._tab_group_key.get(key)
        if gkey is not None:
            tg = self._ensure_tab_group(gkey)
            self.stack.setCurrentIndex(self._index[key])
            tg.select(key)   # select() materializes and refreshes the tab it shows
            return
        if key in PAGE_SPECS:
            self._ensure_page(key)
        self.stack.setCurrentIndex(self._index[key])
        try:
            self._current().refresh()
        except TypeError:
            pass

    def _current(self):
        w = self.stack.currentWidget()
        if isinstance(w, TabGroup):
            return w.current_page()
        idx = self.stack.currentIndex()
        key = next(k for k, i in self._index.items() if i == idx and k not in self._tab_group_key and k not in TAB_GROUPS)
        return self._ensure_page(key) if key in PAGE_SPECS else self.pages.loaded[key]

    def _tick(self):
        try:
            self._current().refresh()
        except Exception as e:
            print(f"[hub] refresh error: {e}", flush=True)
        self._update_shell()

    def _update_shell(self):
        now_t = time.time()
        if now_t - getattr(self, "_last_badges_t", 0.0) >= 12.0:
            self._last_badges_t = now_t
            try:
                end_day = dt.datetime.combine(dt.date.today(), dt.time(23, 59, 59)).timestamp()
                n_due = sum(1 for t in store.list_todos(include_done=False) if t["due"] and t["due"] <= end_day)
                with tdb._con() as con:
                    n = con.execute("SELECT COUNT(*) FROM timers WHERE status IN ('pending','ringing')").fetchone()[0]
                self.nav_items["planner"].set_count(n_due + n)
                import mail_triage as _mt
                mc = _mt.counts(_mt.inbox(limit=200))
                n_need = mc.get("urgent", 0) + mc.get("important", 0) + sum(
                    1 for g in _mt.recent_messages(24) if g["category"] in ("urgent", "important"))
                self.nav_items["inbox"].set_count(n_need)
                import kb
                self.nav_items["kb"].set_count(kb.stats().get("docs", 0))
                if now_t - self._last_kb_watch > 45:
                    self._last_kb_watch = now_t
                    run_bg(kb.watch_changes, self._on_kb_watch)
            except Exception:
                pass
        running = assistant_running()
        ring = tdb.ringing_row()
        if ring:
            self.orb.set_state("alarm")
        elif not running:
            self.orb.set_state("off")
        elif self.orb._state in ("off", "alarm"):
            self.orb.set_state("idle")
        rows = []
        if ring:
            rows.append((C["alarm"], f"{ring['label']} is ringing"))
        rows.append((C["good"], "Listening for “Delilah”") if running else (C["bad"], "Assistant is off"))
        key = tuple(rows)
        if getattr(self, "_status_key", None) == key:
            return
        self._status_key = key
        ui.clear_layout(self.status_box)
        for col, t in rows:
            h = QHBoxLayout()
            h.setSpacing(8)
            h.addWidget(Dot(col, 7))
            h.addWidget(text(t, "small"), 1)
            w = QWidget()
            w.setLayout(h)
            self.status_box.addWidget(w)

    def _on_kb_watch(self, res):
        if isinstance(res, dict) and res.get("files", 0) > 0:
            ui.toast(self, f"Knowledge Base auto-synced {res['files']} updated file(s).")
            kp = self.pages.get("kb")
            if kp:
                kp.refresh(True)


def main():
    page = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--page=")), "")
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    app = QApplication(sys.argv)
    app.setApplicationName("Delilah Hub")
    app.setDesktopFileName("delilah-hub")
    # single instance: hand the page to an already-open Hub
    sock = QLocalSocket()
    sock.connectToServer(SOCKET_NAME)
    if sock.waitForConnected(300):
        sock.write((page or "raise").encode())
        sock.flush()
        sock.waitForBytesWritten(300)
        return
    QLocalServer.removeServer(SOCKET_NAME)
    server = QLocalServer()
    server.listen(SOCKET_NAME)

    ui.load_fonts()
    ui.apply_theme(getattr(config, "THEME", "blue"))
    _sync_theme_globals()
    app.setStyleSheet(ui.QSS)

    # First time on this computer (or asked for with --setup): choose features and download their models
    # before anything else. The models are separate from the code, so nothing works until this is done.
    from hub_pages import setup as _setup
    force_setup = "--setup" in sys.argv
    if force_setup or _setup.needs_setup():
        result = {}
        wiz = _setup.SetupWindow("first")
        wiz.finished.connect(lambda ok: result.update(ok=ok))
        wiz.show()
        while wiz.isVisible():
            app.processEvents()
            time.sleep(0.01)
        if not result.get("ok") and not force_setup:
            return                                   # closed without finishing: ask again next time
    win = Hub(initial_page=page or "overview")

    def on_conn():
        c = server.nextPendingConnection()
        c.waitForReadyRead(400)
        msg = bytes(c.readAll()).decode("utf-8", errors="ignore").strip()
        if msg.startswith("{"):
            try:
                req = json.loads(msg)
            except Exception:
                c.write(json.dumps({"ok": False, "error": "bad json"}).encode())
                c.flush()
                c.close()
                return
            cmd = req.get("cmd", "")
            bp = win.pages.get("browser") if cmd.startswith(("browser_", "wa_")) else win.pages.loaded.get("browser")

            def _reply(res: dict):
                try:
                    if c.state() == QLocalSocket.LocalSocketState.ConnectedState:
                        c.write(json.dumps(res).encode("utf-8"))
                        c.flush()
                        c.waitForBytesWritten(200)
                finally:
                    c.close()

            if cmd == "browser_open" and bp:
                win.show_page("browser")
                win.showNormal()
                win.raise_()
                bp.open_url_and_extract(req.get("url", ""), _reply)
                return
            if cmd == "browser_read" and bp:
                bp.extract_page(_reply)
                return
            if cmd == "browser_click" and bp:
                bp.click_element(req.get("target", ""), _reply)
                return
            if cmd == "browser_scroll" and bp:
                bp.scroll_page(req.get("direction", "down"), _reply)
                return
            if cmd == "browser_eval" and bp:
                bp.eval_js(req.get("js", ""), _reply)
                return
            if cmd == "wa_draft" and bp:
                win.show_page("browser")
                win.showNormal()
                win.raise_()
                bp.wa_draft(req.get("contact", ""), req.get("message", ""), _reply)
                return
            if cmd == "wa_send" and bp:
                bp.wa_send(_reply)
                return
            if cmd.startswith("ui_"):
                try:
                    _reply(win.control_ui(req))
                except Exception as e:
                    _reply({"ok": False, "error": str(e)})
                return
            if cmd == "show_page":
                win.show_page(req.get("page", "overview"))
                win.showNormal()
                win.raise_()
                _reply({"ok": True})
                return
            _reply({"ok": False, "error": f"unknown cmd {cmd}"})
            return

        if msg and msg != "raise":
            win.show_page(msg)
        win.showNormal()
        win.raise_()
        win.activateWindow()
        c.close()

    server.newConnection.connect(on_conn)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
