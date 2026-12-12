"""Delilah Hub: SizeBar, StorageSection (a tab of the System Performance page), disk_usage_home."""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

import ui_kit as ui
from ui_kit import ACCENT, C, Chip, EmptyState, IconButton, Row, Section, text

from hub_pages import kit
from hub_pages.common import run_bg


# ---------------------------------------------------------------------- Storage (read-only)
class SizeBar(QWidget):
    """Thin share-of-parent bar."""
    def __init__(self, frac: float, color: str = ""):
        super().__init__()
        self.frac, self.color = max(0.0, min(1.0, frac)), color or ACCENT
        self.setFixedSize(120, 8)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(C["raised"]))
        p.drawRoundedRect(QRectF(self.rect()), 4, 4)
        if self.frac > 0:
            p.setBrush(QColor(self.color))
            p.drawRoundedRect(QRectF(0, 0, max(8.0, self.width() * self.frac), self.height()), 4, 4)


def _open_folder(path: str, select: bool = False):
    """Show a folder (or a file inside its folder) in Files / Explorer / Finder. Opening is all Delilah does here."""
    if sys.platform == "win32":
        norm = os.path.normpath(path)
        if select and os.path.exists(norm):
            subprocess.Popen(["explorer", f"/select,{norm}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            target = norm if os.path.isdir(norm) else os.path.dirname(norm)
            if hasattr(os, "startfile"):
                os.startfile(target)  # type: ignore[attr-defined]
        return
    if sys.platform == "darwin":
        cmd = ["open", "-R", path] if select else ["open", path if os.path.isdir(path) else os.path.dirname(path)]
        subprocess.Popen(cmd, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    if select and shutil.which("nautilus"):
        try:
            subprocess.Popen(["nautilus", "--select", path], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError:
            pass
    import paths as _paths
    _paths.open_url_or_path(path if os.path.isdir(path) else os.path.dirname(path))


class StorageSection(QWidget):
    """The Storage tab of System Performance: what could be cleared, the largest files, and a folder
    drill-down. Delilah only reads: she never deletes anything, so you decide what goes."""
    AUTO_RESCAN_SEC = 6 * 3600

    def __init__(self):
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scan_btn = ui.button("Scan again", "ghost", self._scan, ico="refresh")
        box, self.body, self.note = kit.panel("Storage", self.scan_btn)
        outer.addWidget(box)
        self.k_used = kit.StatTile("Used", "disk", "bad")
        self.k_free = kit.StatTile("Free", "disk", "good")
        self.k_scan = kit.StatTile("Last scan", "history", "info")
        self.body.addWidget(kit.tile_row(self.k_used, self.k_free, self.k_scan, min_col=170))

        self.status = text("", "small", wrap=True)
        self.body.addWidget(self.status)

        # findings first: what could be cleared, then the biggest files
        self.extra = QVBoxLayout()
        self.extra.setSpacing(18)
        self.body.addLayout(self.extra)

        # drill-down: breadcrumb + rows
        nav = QHBoxLayout()
        nav.setSpacing(8)
        self.up_btn = IconButton("back", "Up one folder", self._up)
        nav.addWidget(self.up_btn)
        self.crumb = text("", "title")
        nav.addWidget(self.crumb, 1)
        self.home_btn = ui.button("Home", "ghost", lambda: self._go(disk_usage_home()))
        self.root_btn = ui.button("Whole disk", "ghost", lambda: self._go(disk_usage_root()))
        nav.addWidget(self.home_btn)
        nav.addWidget(self.root_btn)
        self.body.addLayout(nav)
        self.tree = QVBoxLayout()
        self.tree.setSpacing(6)
        self.body.addLayout(self.tree)
        self._show_all = False
        self._data = None
        self._path = disk_usage_home()
        self._scanning = False

    # ------------------------------------------------------------------ data
    def refresh(self, force: bool = False):
        import disk_usage
        u = disk_usage.usage()
        self.k_used.color = "bad" if u["pct"] >= 90 else "warn" if u["pct"] >= 80 else "info"
        self.k_used.set(f"{u['pct']}%", f"{disk_usage.fmt(u['used'])} of {disk_usage.fmt(u['total'])}",
                        value_color="bad" if u["pct"] >= 90 else "")
        self.k_free.set(disk_usage.fmt(u["free"]), "Space left")
        if self._data is None and not self._scanning:
            self.k_scan.set("—", "Not scanned yet")
        if self._data is None:
            self._data = disk_usage.last_scan()
            if self._data:
                self._render()
        if not self._scanning and (self._data is None or time.time() - self._data["t"] > self.AUTO_RESCAN_SEC):
            self._scan()

    def _scan(self):
        import disk_usage
        if self._scanning:
            return
        self._scanning = True
        self.scan_btn.setEnabled(False)
        self.status.setText("Measuring folders at low priority… this takes about half a minute. "
                            "Nothing is changed or deleted.")
        run_bg(disk_usage.scan, self._scanned)

    def _scanned(self, data):
        self._scanning = False
        self.scan_btn.setEnabled(True)
        if isinstance(data, Exception):
            self.status.setText(f"Couldn't finish the scan: {data}")
            return
        self._data = data
        self._render()
        ui.toast(self, "Storage scan finished")

    # ------------------------------------------------------------------ view
    def _go(self, path: str):
        self._path = path
        self._show_all = False
        self._render_tree()

    def _up(self):
        if self._path not in ("/", ""):
            parent = os.path.dirname(self._path.rstrip("/")) or "/"
            self._go(parent)

    def _render(self):
        import disk_usage
        d = self._data
        age = time.time() - d["t"]
        ago = "just now" if age < 90 else f"{int(age // 60)} min ago" if age < 3600 else \
            f"{int(age // 3600)} h ago" if age < 86400 else time.strftime("%d %b", time.localtime(d["t"]))
        self.k_scan.set(ago, f"Took {d.get('secs', 0):.0f} s · items of {disk_usage.SCAN_MIN_MB} MB+")
        self.status.setText("Showing files and folders of 50 MB or more. Click a folder to look inside, or "
                            "open it in Files to tidy up yourself.")
        self._render_tree()
        self._render_extra()

    def _render_tree(self):
        import disk_usage
        ui.clear_layout(self.tree)
        if not self._data:
            return
        path = self._path
        self.crumb.setText("Whole disk" if path == "/" else "Home folder" if path == disk_usage.HOME
                           else disk_usage.pretty(path))
        self.up_btn.setEnabled(path != "/")
        kids = disk_usage.children(self._data, path)
        total = sum(k["size"] for k in kids) or 1
        if not kids:
            self.tree.addWidget(EmptyState("folder", "Nothing big in here",
                                           "Everything in this folder is under 50 MB."))
            return
        limit = 200 if self._show_all else 12
        for k in kids[:limit]:
            frac = k["size"] / total
            if k.get("rest"):
                name, meta, ico = "Everything else", "Smaller files and folders", "more"
            else:
                name = os.path.basename(k["path"]) or k["path"]
                meta = disk_usage.pretty(os.path.dirname(k["path"])) if path == "/" else \
                    ("File" if k["is_file"] else "Folder")
                ico = "file" if k["is_file"] else "folder"
            meta += f" · {round(frac * 100)}%"
            acts = []
            if not k.get("rest"):
                acts = [IconButton("open", "Show in Files", lambda _=False, x=k: _open_folder(x["path"], select=x["is_file"]))]
            row = Row(name, meta, leading=ui.icon_label(ico, ACCENT if ico == "folder" else C["dim"], 18),
                      trailing=[SizeBar(frac), Chip(disk_usage.fmt(k["size"]), C["text"], 76, mono=True)],
                      actions=acts, data=k)
            if not k["is_file"] and not k.get("rest"):
                row.setCursor(Qt.CursorShape.PointingHandCursor)
                row.clicked.connect(lambda x: self._go(x["path"]))
            self.tree.addWidget(row)
        if len(kids) > limit:
            more = ui.button(f"Show {len(kids) - limit} more", "ghost", self._more)
            self.tree.addWidget(more, 0, Qt.AlignmentFlag.AlignLeft)

    def _more(self):
        self._show_all = True
        self._render_tree()

    def _render_extra(self):
        import disk_usage
        ui.clear_layout(self.extra)
        cats = disk_usage.categories(self._data)
        if cats:
            sec = Section("You could clear these yourself", len(cats))
            for c in cats:
                acts = [IconButton("open", "Show in Files", lambda _=False, p=c["paths"][0]: _open_folder(p))] if c["paths"] else []
                sec.add(Row(c["name"], c["hint"], leading=ui.icon_label("spark", C["warn"], 18),
                            trailing=[Chip(disk_usage.fmt(c["size"]), C["text"], 76, mono=True)], actions=acts))
            self.extra.addWidget(sec)
        files = disk_usage.largest_files(self._data, 12)
        if files:
            files = files[:6]
            sec = Section("Largest files", len(files))
            for f in files:
                sec.add(Row(os.path.basename(f["path"]), disk_usage.pretty(os.path.dirname(f["path"])),
                            leading=ui.icon_label("file", C["dim"], 18),
                            trailing=[Chip(disk_usage.fmt(f["size"]), C["text"], 76, mono=True)],
                            actions=[IconButton("open", "Show in Files", lambda _=False, p=f["path"]: _open_folder(p, True))]))
            self.extra.addWidget(sec)


def disk_usage_home() -> str:
    return str(Path.home())


def disk_usage_root() -> str:
    import disk_usage
    return disk_usage.root_path()
