"""Delilah sleek obsidian-glass Dynamic Island overlay with Inter typography.

- Emerges smoothly from top-center edge with spring physics (60 fps).
- High-contrast obsidian frosted glass readable over both bright white & dark apps.
- Smoothly expands width & height for transcripts, step plans, and live task drawer.
- Shrinks to a minimal glowing top-center handle when tucked (zero click blocking).
"""
import math
import random
import re
import shutil
import subprocess
import sys
import time

from PyQt6.QtCore import QEvent, Qt, QTimer, QPoint, QPointF, QRect, QRectF, pyqtSignal
from PyQt6.QtGui import (
    QAction, QBrush, QColor, QConicalGradient, QCursor, QFont, QFontMetrics, QFontMetricsF, QIcon, QImage,
    QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient,
)
from PyQt6.QtWidgets import (QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                             QMenu, QPushButton, QVBoxLayout, QWidget, QWidgetAction)

import config
import pill_ds as ds
import ui_kit

_VIEW_ICONS: dict[str, str] = {
    "timer": "timer",
    "media": "media",
    "focus": "focus",
    "vitals": "cpu",
    "assistant": "spark",
    "drafts": "edit",
    "tasks": "logs",
    "inbox": "mail",
    "builder": "bolt",
    "news": "news",
    "meeting": "record",
    "memo": "mic",
    "clip": "clipboard",
    "shelf": "shelf",
    "reader": "book",
    "lens": "camera",
    "money": "wallet",
    "power": "battery",
    "predict": "predict",
    "sound": "headphones",
    "net": "wifi",
}
_MAIL_CATS = ["urgent", "important", "updates", "casual", "nonsense"]
_MAIL_LABELS = {"urgent": "Urgent", "important": "Important", "updates": "Updates",
                "casual": "Casual", "nonsense": "Nonsense"}
_MAIL_COLORS = {"urgent": "#f2637e", "important": "#f2b84b", "updates": "#38bdf8",
                "casual": "#34d399", "nonsense": "#94a3b8"}
_PIX_CACHE: dict[tuple[str, str, int], QPixmap] = {}


def _icon_pix(name: str, color: str, size: int) -> QPixmap:
    key = (name, color, size)
    pm = _PIX_CACHE.get(key)
    if pm is not None:
        return pm
    pm = ui_kit.icon(name, color, size).pixmap(size, size)
    _PIX_CACHE[key] = pm
    return pm


_MENU_INK = "#e6e6ee"
_MENU_DANGER = "#f2637e"

# Widget picker: one colour per widget, so the grid reads at a glance.
_VIEW_TINTS: dict[str, str] = {
    "timer": "#f59e0b", "media": "#ec4899", "focus": "#60a5fa", "vitals": "#22d3ee", "assistant": "#a78bfa",
    "drafts": "#94a3b8", "tasks": "#34d399", "inbox": "#f2637e", "builder": "#fbbf24", "news": "#f97316",
    "meeting": "#ef4444", "memo": "#f472b6", "clip": "#38bdf8", "shelf": "#818cf8", "reader": "#c084fc",
    "lens": "#2dd4bf", "money": "#22c55e", "power": "#84cc16", "predict": "#e879f9", "sound": "#6366f1",
    "net": "#0ea5e9",
}


class _WidgetTile(QWidget):
    """One chip in the widget picker: tinted icon, name, live status (or add/hide toggle in Customize mode)."""
    W, H = 158, 44

    def __init__(self, key: str, title: str, status: str, active: bool, on_pick,
                 edit_mode: bool = False, enabled: bool = True, locked: bool = False,
                 on_toggle=None):
        super().__init__()
        self.key, self.title, self.status, self.active = key, title, status, active
        self.on_pick = on_pick
        self.edit_mode = edit_mode
        self.enabled = enabled
        self.locked = locked
        self.on_toggle = on_toggle
        self.tint = QColor(_VIEW_TINTS.get(key, "#60a5fa"))
        self.hover = False
        self.setFixedSize(self.W, self.H)
        if not (edit_mode and locked):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        if edit_mode:
            tip = f"{title} · Always on the pill" if locked else (
                f"Hide {title} from the pill" if enabled else f"Add {title} to the pill"
            )
        else:
            base = f"{title} · {status}" if status else title
            tip = base if locked else f"{base} (right-click to hide)"
        self.setToolTip(tip)

    def enterEvent(self, e):
        self.hover = True
        self.update()

    def leaveEvent(self, e):
        self.hover = False
        self.update()

    def mouseReleaseEvent(self, e):
        if not self.rect().contains(e.position().toPoint()):
            return
        if self.edit_mode:
            if e.button() == Qt.MouseButton.LeftButton and not self.locked and self.on_toggle:
                self.on_toggle(self.key)
            return
        if e.button() == Qt.MouseButton.LeftButton:
            self.on_pick(self.key)
        elif e.button() == Qt.MouseButton.RightButton and not self.locked and self.on_toggle:
            self.on_toggle(self.key)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(Qt.PenStyle.NoPen)

        if self.edit_mode:
            if self.enabled:
                p.setBrush(QColor(255, 255, 255, 22 if self.hover else 11))
                p.setPen(QPen(QColor(255, 255, 255, 42 if self.hover else 22), 1.0))
            else:
                p.setBrush(QColor(255, 255, 255, 12 if self.hover else 4))
                p.setPen(QPen(QColor(255, 255, 255, 24 if self.hover else 10), 1.0))
            p.drawRoundedRect(r, 10, 10)
            p.setPen(Qt.PenStyle.NoPen)
        else:
            if self.active:
                g = QLinearGradient(r.topLeft(), r.topRight())
                c1, c2 = QColor(self.tint), QColor(self.tint)
                c1.setAlpha(64)
                c2.setAlpha(18)
                g.setColorAt(0, c1)
                g.setColorAt(1, c2)
                p.setBrush(g)
                p.drawRoundedRect(r, 10, 10)
            elif self.hover:
                p.setBrush(QColor(255, 255, 255, 18))
                p.drawRoundedRect(r, 10, 10)

        # icon chip
        ib = QRectF(7, (r.height() - 28) / 2, 28, 28)
        if self.edit_mode:
            p.setBrush(QColor(255, 255, 255, 18 if self.enabled else 8))
            p.drawRoundedRect(ib, 8, 8)
            ink = "#e2e4f0" if self.enabled else "#66697d"
        else:
            chip = QColor(self.tint)
            chip.setAlpha(235 if self.active else 40)
            p.setBrush(chip)
            p.drawRoundedRect(ib, 8, 8)
            ink = "#ffffff" if self.active else self.tint.lighter(130).name()
        pm = _icon_pix(_VIEW_ICONS.get(self.key, "spark"), ink, 15)
        p.drawPixmap(int(ib.center().x() - 7.5), int(ib.center().y() - 7.5), pm)

        right_pad = 26 if self.edit_mode else 10
        tx, tw = ib.right() + 8, max(20, int(r.width() - ib.right() - 8 - right_pad))
        f = QFont(self.font())
        f.setPointSizeF(9.0)
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        title_col = QColor(230, 230, 238, 105) if (self.edit_mode and not self.enabled) else QColor(_MENU_INK)
        p.setPen(title_col)
        sub = self.status
        if self.edit_mode:
            sub = "Always on" if self.locked else ("On pill" if self.enabled else "Hidden")
        top = -1 if sub else 0
        p.drawText(QRectF(tx, top, tw, r.height() / 2 if sub else r.height()),
                   Qt.AlignmentFlag.AlignLeft | (Qt.AlignmentFlag.AlignBottom if sub else Qt.AlignmentFlag.AlignVCenter),
                   QFontMetrics(f).elidedText(self.title, Qt.TextElideMode.ElideRight, tw))
        if sub:
            f2 = QFont(self.font())
            f2.setPointSizeF(7.6)
            p.setFont(f2)
            sub_col = QColor(230, 230, 238, 75 if (self.edit_mode and not self.enabled) else 120)
            p.setPen(sub_col)
            p.drawText(QRectF(tx, r.height() / 2 + 2, tw, r.height() / 2 - 4),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                       QFontMetrics(f2).elidedText(sub, Qt.TextElideMode.ElideRight, tw))

        # Customize mode toggle badge (subtle neutral/accent check circle vs + outline circle)
        if self.edit_mode:
            bc = QRectF(r.right() - 22, (r.height() - 16) / 2, 16, 16)
            cx, cy = bc.center().x(), bc.center().y()
            if self.enabled:
                bcol = QColor(255, 255, 255, 75) if self.locked else QColor(226, 232, 240, 225)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(bcol)
                p.drawEllipse(bc)
                p.setPen(QPen(QColor("#000000"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                p.drawLine(QPointF(cx - 3.3, cy + 0.3), QPointF(cx - 0.8, cy + 2.8))
                p.drawLine(QPointF(cx - 0.8, cy + 2.8), QPointF(cx + 3.6, cy - 2.4))
            else:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(230, 230, 238, 85), 1.15))
                p.drawEllipse(bc)
                p.drawLine(QPointF(cx - 3.0, cy), QPointF(cx + 3.0, cy))
                p.drawLine(QPointF(cx, cy - 3.0), QPointF(cx, cy + 3.0))
        p.end()


def _menu(parent) -> QMenu:
    """Right-click menu in the overlay's dark glass style: rounded, roomy rows, icons, dividers."""
    m = QMenu(parent)
    m.setWindowFlags(m.windowFlags() | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint)
    m.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    m.setStyleSheet(f"""
        QMenu {{ background: rgba(0, 0, 0, 254); border: 1px solid rgba(255,255,255,24);
                 border-radius: 14px; padding: 6px; color: {_MENU_INK}; font-size: 13px; }}
        QMenu::item {{ padding: 8px 28px 8px 10px; border-radius: 9px; background: transparent; }}
        QMenu::item:selected {{ background: rgba(255,255,255,20); }}
        QMenu::item:disabled {{ color: rgba(230,230,238,90); }}
        QMenu::icon {{ padding-left: 10px; }}
        QMenu::separator {{ height: 1px; background: rgba(255,255,255,18); margin: 5px 8px; }}
        QMenu::right-arrow {{ width: 10px; height: 10px; margin-right: 8px; }}
    """)
    m.setMinimumWidth(230)
    return m


def _draw_icon_text(
    p: QPainter,
    rect: QRectF,
    icon_name: str,
    text: str,
    fg: QColor,
    icon_sz: int = 12,
    gap: float = 4.0,
):
    """Draw a centered crisp vector icon + optional label inside `rect`."""
    pm = _icon_pix(icon_name, fg.name(), icon_sz)
    if not text:
        ix = rect.center().x() - icon_sz / 2.0
        iy = rect.center().y() - icon_sz / 2.0
        p.drawPixmap(QRectF(ix, iy, icon_sz, icon_sz), pm, QRectF(pm.rect()))
        return
    fm = QFontMetrics(p.font())
    tw = fm.horizontalAdvance(text)
    total_w = icon_sz + gap + tw
    sx = rect.center().x() - total_w / 2.0
    iy = rect.center().y() - icon_sz / 2.0
    p.drawPixmap(QRectF(sx, iy, icon_sz, icon_sz), pm, QRectF(pm.rect()))
    p.setPen(fg)
    p.drawText(QRectF(sx + icon_sz + gap, rect.top(), tw + 2.0, rect.height()),
               Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)

THEME_ORB_IDLE = {
    "blue": "#38bdf8", "green": "#34d399", "black": "#38bdf8",
    "white": "#6d5efc", "cyan": "#22d3ee", "violet": "#a397ff", "amber": "#fbbf24",
}
COLORS = {
    "idle":      THEME_ORB_IDLE.get(getattr(config, "THEME", "blue"), "#38bdf8"),
    "listening": "#38bdf8",  # crisp sky cyan
    "searching": "#60a5fa",  # bright blue
    "thinking":  "#60a5fa",  # bright azure
    "warming":   "#fbbf24",  # warm amber
    "alarm":     "#f97316",  # glowing orange (alarm ringing)
    "done":      "#34d399",  # emerald mint
    "speaking":  "#34d399",  # emerald mint while Kokoro speaks
    "error":     "#fb7185",  # soft rose
    "paused":    "#64748b",  # muted slate
    "countdown": "#5ab8f0",  # timer's final seconds
}
ACTIVE = {"listening", "searching", "thinking", "warming", "alarm", "countdown", "speaking"}

CANVAS_W, CANVAS_H = 640, 440
MASK_MARGIN = 12   # px around the card that still takes the mouse (covers the shadow + glow)
MIN_W, MAX_W = 310, 428
MIN_H, MAX_H = 84, 430
FULL_Y = 14
TUCK_W, TUCK_H = 68, 8
TUCK_Y = 7
TUCK_WIN_W, TUCK_WIN_H = 116, 34

ANIM_OPEN_STEP = 0.13
ANIM_CLOSE_STEP = 0.17
SIZE_LERP = 0.36


def _ease_out_back(t: float) -> float:
    c1 = 1.35
    c3 = c1 + 1.0
    return 1.0 + c3 * ((t - 1.0) ** 3) + c1 * ((t - 1.0) ** 2)


def _ease_in_cubic(t: float) -> float:
    return t * t * t


def _fmt_sec(sec: float) -> str:
    if sec < 1.0:
        return "<1s"
    return f"{int(round(sec))}s"


_NOISE_PIXMAP = None


def _noise_tile() -> QPixmap:
    """Cached 96x96 subtle frosted-glass grain texture for lifelike surface depth."""
    global _NOISE_PIXMAP
    if _NOISE_PIXMAP is not None:
        return _NOISE_PIXMAP
    rng = random.Random(1337)
    img = QImage(96, 96, QImage.Format.Format_ARGB32)
    for y in range(96):
        for x in range(96):
            v = rng.randint(180, 255)
            a = rng.randint(1, 5)
            img.setPixelColor(x, y, QColor(v, v, v, a))
    _NOISE_PIXMAP = QPixmap.fromImage(img)
    return _NOISE_PIXMAP


def _mix(base: QColor, tint: QColor, t: float, alpha: int = 236) -> QColor:
    r = int(base.red() * (1.0 - t) + tint.red() * t)
    g = int(base.green() * (1.0 - t) + tint.green() * t)
    b = int(base.blue() * (1.0 - t) + tint.blue() * t)
    return QColor(r, g, b, alpha)


def _state_triad(state: str, col: QColor) -> tuple[QColor, QColor, QColor]:
    if state in ("alarm", "countdown"):
        return QColor("#f97316"), QColor("#ef4444"), QColor("#fbbf24")
    if state == "warming":
        return QColor("#fbbf24"), QColor("#d97706"), QColor("#fde047")
    if state == "error":
        return QColor("#fb7185"), QColor("#e11d48"), QColor("#be123c")
    if state in ("speaking", "done"):
        return QColor("#34d399"), QColor("#10b981"), QColor("#22d3ee")
    if state in ("thinking", "searching"):
        return QColor("#60a5fa"), QColor("#818cf8"), QColor("#a855f7")
    if state == "listening":
        return QColor("#38bdf8"), QColor("#3b82f6"), QColor("#22d3ee")
    if state == "paused":
        return QColor("#64748b"), QColor("#475569"), QColor("#94a3b8")
    return col, col.darker(125), col.lighter(125)



# ---- X11 input shape (click-through outside the card) --------------------------------------
_X11 = None


def _x11():
    """(libX11, libXext, Display*) or None when not on X11/XWayland."""
    global _X11
    if _X11 is None:
        _X11 = False
        try:
            import ctypes, os as _os
            if QApplication.platformName() != "xcb" or not _os.environ.get("DISPLAY"):
                return None
            x11 = ctypes.CDLL("libX11.so.6"); xext = ctypes.CDLL("libXext.so.6")
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            x11.XFlush.argtypes = [ctypes.c_void_p]
            dpy = x11.XOpenDisplay(None)
            if dpy:
                _X11 = (x11, xext, dpy)
        except Exception:
            _X11 = False
    return _X11 or None


def _rounded_rect_strips(x, y, w, h, r):
    """A rounded rectangle as horizontal strips (2 px steps through the corners)."""
    r = max(0.0, min(r, w / 2, h / 2))
    out, step = [], 2
    yy = 0.0
    while yy < r:                      # top + bottom corner bands
        dy = r - (yy + step / 2)
        inset = r - math.sqrt(max(0.0, r * r - dy * dy))
        bh = min(step, r - yy)
        out.append((x + inset, y + yy, w - 2 * inset, bh))
        out.append((x + inset, y + h - yy - bh, w - 2 * inset, bh))
        yy += step
    if h - 2 * r > 0:
        out.append((x, y + r, w, h - 2 * r))
    return out


def _x11_set_input_shape(win: int, rects):
    xs = _x11()
    if not xs or not win:
        return
    import ctypes

    class XRectangle(ctypes.Structure):
        _fields_ = [("x", ctypes.c_short), ("y", ctypes.c_short),
                    ("width", ctypes.c_ushort), ("height", ctypes.c_ushort)]
    x11, xext, dpy = xs
    rects = [(x, y, w, h) for x, y, w, h in rects if w > 0 and h > 0]
    arr = (XRectangle * max(1, len(rects)))(*[XRectangle(*t) for t in rects])
    try:
        # ShapeInput = 2, ShapeSet = 0, Unsorted = 0
        xext.XShapeCombineRectangles(ctypes.c_void_p(dpy), ctypes.c_ulong(win), 2, 0, 0, arr,
                                     len(rects), 0, 0)
        x11.XFlush(ctypes.c_void_p(dpy))
    except Exception:
        pass

class Overlay(QWidget):
    memo_action = pyqtSignal(str)           # "start" / "pause" / "stop" / "discard" / "open" / "play" / "dismiss"
    meeting_action = pyqtSignal(str)        # "start" / "start_in_person" / "dismiss" / "mark" / "pause" / "stop" / "open"
    pause_toggled = pyqtSignal(bool)
    clear_tasks_requested = pyqtSignal()
    quit_requested = pyqtSignal()
    hub_requested = pyqtSignal()
    stop_task_requested = pyqtSignal(int)    # one task, from its row in the drawer
    stop_all_requested = pyqtSignal()        # the red Stop pill beside the task badge
    clipboard_action = pyqtSignal(str)       # "summarize" | "explain" | "save_kb"
    draft_action = pyqtSignal(str, object)   # ("send" | "copy" | "dismiss", draft_info_dict)
    avatar_mode_changed = pyqtSignal(str)    # "both" | "floating" | "pill" | "orb"
    cancel_timer_requested = pyqtSignal(int) # cancel active countdown timer by id
    pause_timer_requested = pyqtSignal(int, bool)   # (timer id, True = pause / False = resume)
    media_action = pyqtSignal(str)           # "previous" | "play_pause" | "next"
    command_submitted = pyqtSignal(str)      # silent typed command from pill bar
    focus_timer_requested = pyqtSignal(int, str)  # (seconds, label)
    meeting_join_requested = pyqtSignal(str) # url
    notif_quick_action = pyqtSignal(str, object)  # ("read"|"reply"|"mute_1h", info)
    inbox_action = pyqtSignal(str, object)   # ("open", gmail_url) | ("hub", None)
    widget_action = pyqtSignal(str, str, object)  # (widget_key, action_key, payload)
    shelf_dropped = pyqtSignal(list)         # [{"kind": "path"|"text", "value": str}]
    orb_tapped = pyqtSignal()                # tap-the-orb to talk or barge-in
    reply_replay_requested = pyqtSignal(str) # one-click replay spoken answer
    timer_adjust_requested = pyqtSignal(int, int)  # (timer_id, delta_seconds)
    shelf_zone_dropped = pyqtSignal(list, str)     # (items, zone_key: "shelf"|"reader"|"vision"|"read_aloud"|"summarize")

    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        if sys.platform == "darwin":   # Qt tool windows hide when the app loses focus on macOS: keep the pill up
            self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)

        self.state, self.text = "idle", "Starting…"
        self.paused = False
        self.phase = 0.0
        self._hover_tuck = False

        self.tucked = config.START_TUCKED
        self._progress = 0.0
        self._target = 0.0 if config.START_TUCKED else 1.0
        self._opening = not config.START_TUCKED
        self._auto_expanded = False

        self._running_tasks = []
        self._recent_tasks = []
        self._show_drawer = False
        self._hit_stop_all = None      # QRectF of the red Stop pill (set while painting)
        self._hit_stop_rows = []       # [(QRectF, task_id)] for per-task stop buttons
        self._hover_stop = None        # "all" | task_id | None
        self._clip_offer = ""          # non-empty when showing opt-in clipboard actions
        self._clip_btns = []           # [(QRectF, key, label)]
        self._draft_queue = []         # persistent "Needs attention" urgent drafts
        self._draft_seq = 0
        self._draft_offer = None       # currently selected draft dict from _draft_queue
        self._draft_btns = []          # [(QRectF, key, label)]
        self._hit_draft_rows = []      # [(QRectF, draft_dict)] clickable rows in drawer
        self._hover_draft_id = None    # id of hovered queued draft row
        self._hover_chip = None        # key of hovered action chip or None
        self._hovered = False          # True while mouse is over the pill
        self._timer_info = None        # {"id": int, "label": str, "remaining": int, "fire_at": float}
        self._pill_view = "assistant"  # "assistant" | "timer" | "tasks" | "drafts"
        self._user_picked_view = False
        self._flip_digits: dict[int, dict] = {}
        self._hit_view_btns = []       # [(QRectF, view_key)]
        self._hit_timer_cancel = None  # QRectF of timer cancel button
        self._hit_timer_pause = None
        self._wheel_acc = 0.0
        self._wheel_last = 0.0
        self._hover_view = None        # hovered view key or "timer_cancel"
        self._media_info = None        # {"player", "title", "artist", "status", "kind", "art", "length", "position", "t"}
        self._art_cache: dict = {}     # art path -> QPixmap (tiny)
        self._disc_cache: dict = {}    # (art path, size) -> pre-rendered vinyl QPixmap
        self._disc_angle = 0.0
        self._disc_t = 0.0
        self._vitals_info = None       # {"cpu", "mem_used", "mem_total", "mem_pct", "top"}
        self._cpu_hist: list[float] = []
        self._meeting_info = None      # {"title", "minutes", "url"}
        self._notif_offer = None       # {"id", "sender", "app", "body", ...}
        self._pending_notif = None     # deferred notification while user is speaking/thinking
        self._notif_btns = []          # [(QRectF, key, lbl)]
        self._media_btns = []          # [(QRectF, key)]
        self._focus_btns = []          # [(QRectF, key, payload)]
        self._vitals_btns = []         # [(QRectF, key)]
        self._inbox_info = None        # {"total", "counts", "mails": [...], "current", "reading", "title"}
        self._rec_info = None          # meeting note-taker: recording / offer / processing / ready
        self._rec_btns = []            # [(QRectF, key)]
        self._memo_info = None         # voice memo: {"state": "recording"|"saving"|"saved"|"failed", ...}
        self._memo_btns = []           # [(QRectF, key)]
        self._memo_hist: list[tuple[float, float]] = []
        self._memo_last = 0.0
        self._hit_memo_btn = None
        self._hit_dnd_btn = None
        self._wave_hist: list[tuple[float, float]] = []   # recording waveform: (you, them) per sample
        self._wave_marks: list[int] = []                  # sample indices where you marked a moment
        self._wave_last = 0.0
        self._wave_n = 0                                  # total samples taken (marks are absolute)
        self._marks_seen = 0
        self._mark_flash_t0 = 0.0
        self._notif_queue: list[dict] = []                # older notifications stacked behind the card
        self._notif_t0 = 0.0
        self._badge_cache: dict = {}
        self._news_info = None         # {"title", "reading", "cards": [...], "shown", "current", "kind"}
        self._news_born: dict = {}     # card key -> time it popped onto the stack
        self._news_pos: dict = {}      # card key -> animated stack position (0 = front)
        self._news_spread = 0.0        # 0 = stacked, 1 = fanned out (hover)
        self._inbox_btns = []          # [(QRectF, key, payload)]
        self._builder = None           # automation builder: {"title", "question", "steps": [...], "done", "saved", "note"}
        self._pinned_view = False
        self._cmd_bar_open = False
        self._hit_cmd_btn = None
        self._hit_pin_btn = None
        self._hit_hub_btn = None
        self._hit_more_views = None
        self._smart_btns: list[tuple[QRectF, str, str, object]] = []
        self._shelf_drag_over = False
        self._drag_zone = "shelf"
        self._drag_kind = "file"
        self._peek_mode = False
        self._cursor_pos = QPointF(-1.0, -1.0)
        self._pressed = False
        self._hit_orb = None
        self._reply_btns = []
        self._clip_raw = ""
        self._clip_kind = "text"
        self._scroll_y = 0.0
        self._peek_timer = QTimer(self)
        self._peek_timer.setSingleShot(True)
        self._peek_timer.timeout.connect(self._enter_peek)
        self._peek_leave_timer = QTimer(self)
        self._peek_leave_timer.setSingleShot(True)
        self._peek_leave_timer.timeout.connect(self._exit_peek)
        self._clip_ring: dict = {"count": 0, "items": [], "latest": None}
        self._shelf_info: dict = {"count": 0, "items": []}
        self._reader_info: dict = {
            "has_book": False, "playing": False, "title": "No book open yet",
            "page": 0, "total_pages": 0, "pct": 0, "sentence": "Drop a PDF/EPUB or open Reader.", "speed": 1.0,
        }
        self._lens_info: dict = {
            "has_snap": False, "busy": False, "result": "Snap any screen region for instant OCR or error help.",
        }
        self._money_info: dict = {
            "today_str": "₦0", "cap_str": "No cap", "month_str": "₦0",
            "frac": 0.0, "usd_ngn": 1600, "due_count": 0, "due_next": "",
        }
        self._power_info: dict = {
            "has_battery": False, "percent": 100, "plugged": True, "eta": "AC",
            "profile": "balanced", "profiles": [], "top_hog": "",
        }
        self._predict_info: dict = {"context": "Ready", "actions": []}
        self._sound_info: dict = {
            "playing": False, "mode": "brown", "mode_label": "Brown noise",
            "level_label": "Med", "sync_focus": True,
        }
        self._net_info: dict = {
            "online": True, "ping_ms": 20, "net_label": "Online",
            "quality": "good", "mic_status": "Ready", "ai_label": "Ready",
        }
        self._theme_tick = 0
        self._cfg_mtime = 0.0
        self._sync_theme(force=True)

        self._cur_w, self._target_w = float(MIN_W), float(MIN_W)
        self._cur_h, self._target_h = float(MIN_H), float(MIN_H)
        # Nocturne motion: critically-damped physical springs (zeta ~ 1.0) for silky, interruptible motion
        self._sw = ds.Spring(MIN_W, 380.0, 39.0)
        self._sh = ds.Spring(MIN_H, 380.0, 39.0)
        self._open_s = ds.Spring(0.0 if config.START_TUCKED else 1.0, 320.0, 35.8)
        self._press_s = ds.Spring(1.0, 560.0, 46.0)
        self._dock_x = ds.Spring(0.0, 440.0, 41.5)
        self._dock_w = ds.Spring(0.0, 440.0, 41.5)
        self._dock_ready = False
        self._hover_k = 0.0
        self._spot_pos = QPointF(-1.0, -1.0)
        _init_c = QColor(COLORS.get(self.state, "#6d5efc"))
        self._col_rgb = [float(_init_c.red()), float(_init_c.green()), float(_init_c.blue())]
        self._frame_dt = 0.016
        self._last_tick = time.monotonic()
        self._painted_view = None
        self._view_t0 = 0.0
        self._t_start = time.monotonic()
        self._wave_levels = [0.0, 0.0, 0.0, 0.0]

        # Crisp Inter typography with clean hierarchy
        # Brand type: Outfit everywhere (matches the Hub), sizes in px so it's identical on any screen
        self._font = QFont(ds.family())
        self._font.setPixelSize(15)
        self._font.setWeight(QFont.Weight.Medium)
        self._font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 99.0)

        self._meta_font = QFont(ds.family())
        self._meta_font.setPixelSize(12)
        self._flip_font = QFont("JetBrains Mono", 19)
        self._flip_font.setWeight(QFont.Weight.Bold)

        self._cmd_input = QLineEdit(self)
        self._cmd_input.setPlaceholderText("Type a command… (Enter to send, Esc to close)")
        self._cmd_input.setFont(QFont("Inter", 10))
        self._cmd_input.setStyleSheet(
            "QLineEdit { background: rgba(11, 16, 27, 235); color: #f8fafc; "
            "border: 1px solid rgba(56, 189, 248, 150); border-radius: 10px; padding: 3px 10px; }"
        )
        self._cmd_input.hide()
        self._cmd_input.returnPressed.connect(self._submit_cmd_bar)
        self._cmd_input.installEventFilter(self)
        self._meta_font.setWeight(QFont.Weight.Medium)

        self._row_font = QFont(ds.family())
        self._row_font.setPixelSize(12)
        self._row_font.setWeight(QFont.Weight.Normal)

        self.anim = QTimer(self)
        self.anim.setInterval(33)
        self.anim.timeout.connect(self._tick)
        self.anim.start()
        self.tuck_timer = QTimer(self)
        self.tuck_timer.setSingleShot(True)
        self.tuck_timer.timeout.connect(self._on_auto_tuck)

        self._resize_for_canvas(compact=config.START_TUCKED)

    def _on_auto_tuck(self):
        if self._running_tasks or self._show_drawer or self._hovered:
            return
        if QApplication.activePopupWidget() is not None:
            self.tuck_timer.start(1500)
            return
        self._clip_offer = ""
        self._peek_mode = False
        # Keep _draft_queue intact so hovering the pill reveals the draft & buttons again
        self.set_tucked(True)

    def _select_draft(self, item: dict, expand: bool = True):
        who = (item.get("recipient") or "sender").strip()
        ch = (item.get("channel") or "message").strip().capitalize()
        draft_txt = " ".join((item.get("draft") or "").split())
        preview = draft_txt[:150] + ("…" if len(draft_txt) > 150 else "")
        self._draft_offer = item
        self._clip_offer = ""
        self.state = "done"
        self.text = f"Draft for {who} ({ch}):\n“{preview}”"
        self.setToolTip(f"Draft for {who} ({ch}):\n{item.get('draft', '')}")
        self.tuck_timer.stop()
        if expand and self.tucked:
            self.set_tucked(False, auto=True)
        else:
            self._measure_target_size()
        if not self._hovered:
            self.tuck_timer.start(25000)
        if self.anim.interval() != 33:
            self.anim.setInterval(33)
        self.update()

    def offer_draft(self, info: dict):
        """Draft-reply overlay removed."""
        return

    def offer_clipboard(self, text_copied: str):
        """Show a non-intrusive opt-in pill with context-aware chips when text is copied."""
        if not getattr(config, "SMART_CLIPBOARD_PILL", True) or self.paused:
            return
        if self.state in ACTIVE or self._running_tasks:
            return
        raw = (text_copied or "").strip()
        prev = " ".join(raw.split())[:44]
        if len(raw) > 44:
            prev += "…"
        if not prev:
            return
        low = raw.lower()
        if re.match(r"^https?://\S+$", raw, re.I):
            self._clip_kind = "url"
        elif re.search(r"(?:traceback|exception|error:|syntaxerror|typeerror|def |class |import |\{.*\}|=>|;\n)", low):
            self._clip_kind = "code"
        elif re.match(r"^(?:₦|ngn|\$|usd|€|eur|£|gbp)\s*[\d,]+(?:\.\d+)?$", raw, re.I):
            self._clip_kind = "money"
        elif len(raw) <= 80 and "\n" not in raw and len(raw.split()) <= 10:
            self._clip_kind = "title"
        else:
            self._clip_kind = "text"
        self._clip_raw = raw
        self._clip_offer = prev
        self._peek_mode = False
        self._show_drawer = False
        self.state = "idle"
        self.text = f"Copied: “{prev}”"
        self.tuck_timer.stop()
        if self.tucked:
            self.set_tucked(False, auto=True)
        else:
            self._measure_target_size()
        self.tuck_timer.start(6500)
        if self.anim.interval() != 33:
            self.anim.setInterval(33)
        self.update()

    def offer_notification(self, info: dict):
        """Show quick Open Link / Read / Reply / Mute 1h chips for a freshly arrived notification."""
        import re
        if self.paused or self._draft_offer:
            return
        if self.state in ("listening", "thinking", "searching") or self._running_tasks:
            self._pending_notif = dict(info)
            return
        self._pending_notif = None
        d = dict(info)
        body = " ".join((d.get("body") or d.get("summary") or "").split())
        urls = re.findall(r"https?://[^\s<>\"')]+", body, flags=re.I)
        if urls and not d.get("url"):
            d["url"] = urls[0].rstrip(".,;:!?")
        if self._notif_offer is not None and self._notif_offer.get("id") != d.get("id"):
            self._notif_queue.insert(0, self._notif_offer)
            self._notif_queue = self._notif_queue[:5]
        d["t"] = time.time()
        self._notif_offer = d
        self._notif_t0 = time.monotonic()
        self._clip_offer = ""
        self._pill_view = "assistant"
        self._show_drawer = False
        sender = (d.get("sender") or d.get("app") or "Message").strip()
        prev = body[:78] + ("…" if len(body) > 78 else "")
        self.state = "done" if d.get("urgency", "normal") == "normal" else "alarm"
        self.text = f"{sender}: {prev}" if prev else f"New notification from {sender}"
        self.tuck_timer.stop()
        if self.tucked:
            self.set_tucked(False, auto=True)
        else:
            self._measure_target_size()
        if not self._hovered and not self._pinned_view:
            self.tuck_timer.start(8000)
        self.update()

    def set_media_info(self, info: dict | None):
        if info == self._media_info:
            return
        self._media_info = dict(info) if info else None
        if not self._media_info and self._pill_view == "media":
            self._pill_view = "assistant"
        self._measure_target_size()
        self.update()

    def set_smart_widget(self, key: str, info: dict | None, switch: bool = False):
        """Update live telemetry/state for any smart widget key."""
        if info is None:
            return
        d = dict(info)
        attr = {
            "clip": "_clip_ring",
            "shelf": "_shelf_info",
            "reader": "_reader_info",
            "lens": "_lens_info",
            "money": "_money_info",
            "power": "_power_info",
            "predict": "_predict_info",
            "sound": "_sound_info",
            "net": "_net_info",
        }.get(key)
        if not attr:
            return
        setattr(self, attr, d)
        if self._widget_hidden(key):
            if self._pill_view == key:
                self._pill_view = "assistant"
                self._measure_target_size()
                self.update()
            return
        if switch:
            self._pill_view = key
            self._show_drawer = False
            self.tuck_timer.stop()
            if self.tucked:
                self.set_tucked(False, auto=True)
        if self._pill_view == key or switch:
            self._measure_target_size()
            self.update()

    def set_vitals_info(self, info: dict | None):
        if not info:
            return
        self._vitals_info = dict(info)
        self._cpu_hist.append(float(info.get("cpu", 0.0)))
        if len(self._cpu_hist) > 24:
            self._cpu_hist = self._cpu_hist[-24:]
        if self._pill_view == "vitals" and not self.tucked:
            self.update()

    def set_meeting_info(self, info: dict | None):
        if info == self._meeting_info:
            return
        self._meeting_info = dict(info) if info else None
        self._measure_target_size()
        self.update()

    def set_inbox_info(self, info: dict | None):
        """Unread email sorted by category; while Delilah reads it out, the current email is
        highlighted. info["alert"] = a new urgent/important email just arrived."""
        was_reading = bool(self._inbox_info and self._inbox_info.get("reading"))
        if info and info.get("passive") and was_reading:
            return            # a background refresh must not wipe the read-out highlight
        self._inbox_info = dict(info) if info else None
        ii = self._inbox_info
        if ii is None or not ii.get("total") or self._widget_hidden("inbox"):
            if self._pill_view == "inbox":
                self._pill_view = "assistant"
        elif ii.get("reading") or ii.get("alert"):
            self._pill_view = "inbox"
            self._show_drawer = False
            self.tuck_timer.stop()
            if self.tucked:
                self.set_tucked(False, auto=True)
            if ii.get("alert") and not ii.get("reading") and config.AUTO_TUCK_AFTER_SEC and not self._pinned_view:
                self.tuck_timer.start(max(12, config.AUTO_TUCK_AFTER_SEC) * 1000)
        elif was_reading and config.AUTO_TUCK_AFTER_SEC and not self._pinned_view and self.state not in ACTIVE:
            self.tuck_timer.start(max(10, config.AUTO_TUCK_AFTER_SEC) * 1000)
        self._measure_target_size()
        if self.anim.interval() != 33:
            self.anim.setInterval(33)
        self.update()

    def set_rec_info(self, info: dict | None):
        """Meeting notes: {"state": "offer"|"recording"|"processing"|"ready", ...}."""
        prev = (self._rec_info or {}).get("state")
        self._rec_info = dict(info) if info else None
        ri = self._rec_info
        if ri is None or self._widget_hidden("meeting"):
            if self._pill_view == "meeting":
                self._pill_view = "assistant"
        elif ri.get("state") != prev or ri.get("state") in ("offer", "ready"):
            self._pill_view = "meeting"
            self._show_drawer = False
            self.tuck_timer.stop()
            if self.tucked:
                self.set_tucked(False, auto=True)
            if ri.get("state") in ("offer", "ready") and config.AUTO_TUCK_AFTER_SEC and not self._pinned_view:
                self.tuck_timer.start(25000)
        self._measure_target_size()
        self.update()

    def set_memo_info(self, info: dict | None):
        """Voice memo: recording -> saving -> saved (or failed)."""
        prev = (self._memo_info or {}).get("state")
        self._memo_info = dict(info) if info else None
        mi = self._memo_info
        if mi is None or self._widget_hidden("memo"):
            self._memo_hist = []
            if self._pill_view == "memo":
                self._pill_view = "assistant"
        else:
            if mi.get("state") != prev:
                self._pill_view = "memo"
                self._show_drawer = False
                self.tuck_timer.stop()
                if self.tucked:
                    self.set_tucked(False, auto=True)
                if mi.get("state") == "recording":
                    self._memo_hist = []
                if mi.get("state") in ("saved", "failed") and config.AUTO_TUCK_AFTER_SEC and not self._pinned_view:
                    self.tuck_timer.start(25000)
        self._measure_target_size()
        self.update()

    def set_news_info(self, info: dict | None):
        """Headlines as a stack of cards; while Delilah reads, each new story pops onto the top."""
        self._news_info = dict(info) if info else None
        ni = self._news_info
        if ni is None or self._widget_hidden("news"):
            if self._pill_view == "news":
                self._pill_view = "assistant"
        elif ni.get("reading") or ni.get("show"):
            self._pill_view = "news"
            self._show_drawer = False
            self.tuck_timer.stop()
            if self.tucked:
                self.set_tucked(False, auto=True)
        self._measure_target_size()
        if self.anim.interval() != 33:
            self.anim.setInterval(33)
        self.update()

    def _news_stack(self) -> list:
        ni = self._news_info or {}
        cards = ni.get("cards") or []
        if ni.get("reading"):
            return list(reversed(cards[:int(ni.get("shown", 0))]))
        return list(cards)

    def _news_animating(self) -> bool:
        if self._pill_view != "news" or not self._news_info:
            return False
        tgt = 1.0 if self._hovered else 0.0
        if abs(self._news_spread - tgt) > 0.01:
            return True
        now = time.monotonic()
        if any(now - t < 0.6 for t in self._news_born.values()):
            return True
        return any(abs(self._news_pos.get(c["key"], i) - i) > 0.01 for i, c in enumerate(self._news_stack()))

    _NEWS_CARD_H, _NEWS_ROW_H, _NEWS_PEEK = 70.0, 50.0, 7.0

    def _news_fit(self) -> int:
        switcher_h = int(ds.DOCK_H) if self._available_views() else 0
        cmd_h = 34 if self._cmd_bar_open else 0
        return max(1, int((MAX_H - switcher_h - cmd_h - 54) // (self._NEWS_ROW_H + 6)))

    def set_automation_info(self, info: dict | None):
        """Steps of the automation being built by voice (None = builder closed)."""
        self._builder = dict(info) if info else None
        if self._builder:
            self._pill_view = "builder"
            self._show_drawer = False
            self.tuck_timer.stop()
            if self.tucked:
                self.set_tucked(False, auto=True)
        elif self._pill_view == "builder":
            self._pill_view = "assistant"
            if config.AUTO_TUCK_AFTER_SEC and not self._pinned_view and self.state not in ACTIVE:
                self.tuck_timer.start(config.AUTO_TUCK_AFTER_SEC * 1000)
        self._measure_target_size()
        if self.anim.interval() != 33:
            self.anim.setInterval(33)
        self.update()

    def toggle_pin_view(self, pinned: bool | None = None):
        self._pinned_view = (not self._pinned_view) if pinned is None else bool(pinned)
        if self._pinned_view:
            self.tuck_timer.stop()
        self.update()

    def toggle_command_bar(self, open_bar: bool | None = None):
        want = (not self._cmd_bar_open) if open_bar is None else bool(open_bar)
        self._cmd_bar_open = want
        if want:
            self.tuck_timer.stop()
            if self.tucked:
                self.set_tucked(False, auto=False)
            self.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, False)
            self.show()
            self.activateWindow()
            self._measure_target_size()
            self._cmd_input.show()
            self._cmd_input.setFocus()
        else:
            self._cmd_input.clear()
            self._cmd_input.hide()
            self.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)
            self.show()
            self._measure_target_size()
        self.update()

    def _submit_cmd_bar(self):
        txt = (self._cmd_input.text() or "").strip()
        self.toggle_command_bar(False)
        if txt:
            self.command_submitted.emit(txt)

    def eventFilter(self, obj, e):
        if obj is getattr(self, "_cmd_input", None) and e.type() == QEvent.Type.KeyPress:
            if e.key() == Qt.Key.Key_Escape:
                self.toggle_command_bar(False)
                return True
        return super().eventFilter(obj, e)

    # ---- public API --------------------------------------------------------
    def _meta_line(self) -> str:
        n = len(self._running_tasks)
        arrow = "▾" if self._show_drawer else "▸"
        if n > 0:
            longest = max(t.elapsed for t in self._running_tasks)
            noun = "task" if n == 1 else "tasks"
            return f"{n} {noun} running · {_fmt_sec(longest)}  {arrow}"
        q = len(self._draft_queue)
        if q > 0:
            verb = "needs" if q == 1 else "need"
            return f"● {q} {verb} attention  {arrow}"
        if self._recent_tasks:
            last = self._recent_tasks[-1]
            return f"Worked for {_fmt_sec(last.elapsed)}  {arrow}"
        return ""

    def _drawer_lines(self):
        lines = []
        for t in reversed(self._recent_tasks[-4:]):
            if t.running:
                mark, col = "●", COLORS.get(t.state, "#38bdf8")
            elif t.state == "error":
                mark, col = "✕", COLORS["error"]
            elif t.cancelled:
                mark, col = "■", "#94a3b8"
            else:
                mark, col = "✓", COLORS["done"]
            first_line = (t.detail or t.title).splitlines()[0]
            label = t.title if first_line.lower() == t.title.lower() else f"{t.title}  ·  {first_line}"
            lines.append((mark, col, label, _fmt_sec(t.elapsed), t.id if t.running else None))
        return lines

    def _draw_stop(self, p: QPainter, r: QRectF, hover: bool, label: str = ""):
        """Red stop control: rounded red pill with a white square (and optional label)."""
        path = QPainterPath()
        path.addRoundedRect(r, r.height() / 2, r.height() / 2)
        p.fillPath(path, QColor(239, 68, 68, 255 if hover else 215))
        if hover:
            p.setPen(QPen(QColor(254, 202, 202, 160), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        sq = 7.0 if label else 6.5
        sx = r.left() + (10.0 if label else (r.width() - sq) / 2)
        sy = r.center().y() - sq / 2
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255))
        p.drawRoundedRect(QRectF(sx, sy, sq, sq), 1.5, 1.5)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if label:
            p.setPen(QColor(255, 255, 255))
            p.drawText(QRectF(sx + sq + 5, r.top(), r.width() - sq - 15, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)

    @staticmethod
    def _widget_hidden(key: str) -> bool:
        return key in ds.hidden_pill_widgets()

    def _sync_hidden_views(self):
        hidden = ds.hidden_pill_widgets()
        self._last_hidden_widgets = frozenset(hidden)
        if self._pinned_view in hidden:
            self._pinned_view = None
        if self._pill_view in hidden:
            self._pill_view = "assistant"
            self._show_drawer = False
        self._measure_target_size()
        self.update()

    def _available_views(self, include_hidden: bool = False) -> list[tuple[str, str]]:
        """Views shown in the dynamic pill switcher (contextually prioritized, respecting hidden widgets)."""
        hidden = set() if include_hidden else ds.hidden_pill_widgets()
        if not include_hidden and self._pill_view in hidden:
            self._pill_view = "assistant"
            self._show_drawer = False
        views: list[tuple[str, str]] = []
        if self._timer_info is not None:
            rem = max(0, int(self._timer_info.get("remaining", 0)))
            m, s = divmod(rem, 60)
            h, m = divmod(m, 60)
            tag = f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
            views.append(("timer", tag))
        if self._shelf_drag_over:
            views.append(("shelf", "Drop here"))
        if self._media_info is not None:
            t_short = (self._media_info.get("title") or "Media")[:12]
            views.append(("media", t_short))
        if self._reader_info.get("playing"):
            views.append(("reader", f"{self._reader_info.get('pct', 0)}%"))
        if self._sound_info.get("playing"):
            views.append(("sound", self._sound_info.get("mode_label", "Sound").split()[0]))
        if self._meeting_info is not None:
            mins_m = max(0, int(self._meeting_info.get("minutes", 0)))
            views.append(("focus", "Now" if mins_m <= 0 else f"in {mins_m}m"))
        else:
            views.append(("focus", "Focus"))
        pw = self._power_info
        if pw.get("has_battery") and not pw.get("plugged") and int(pw.get("percent", 100)) <= 25:
            views.append(("power", f"{pw.get('percent')}%"))
        if self._vitals_info is not None:
            views.append(("vitals", f"{int(round(self._vitals_info.get('cpu', 0)))}%"))
        views.append(("assistant", "Delilah"))
        views.append(("predict", "Routine"))
        c_n = int(self._clip_ring.get("count", 0))
        views.append(("clip", f"Clips ({c_n})" if c_n else "Clips"))
        if not self._shelf_drag_over:
            s_n = int(self._shelf_info.get("count", 0))
            views.append(("shelf", f"Shelf ({s_n})" if s_n else "Shelf"))
        if not self._reader_info.get("playing"):
            views.append(("reader", f"Book {self._reader_info.get('pct')}%" if self._reader_info.get("has_book") else "Reader"))
        views.append(("lens", "Lens"))
        views.append(("money", self._money_info.get("today_str") or "Money"))
        if not (pw.get("has_battery") and not pw.get("plugged") and int(pw.get("percent", 100)) <= 25):
            views.append(("power", f"{pw.get('percent')}%" if pw.get("has_battery") else "Power"))
        if not self._sound_info.get("playing"):
            views.append(("sound", "Sound"))
        if self._builder:
            views.append(("builder", "Automation"))
        if self._inbox_info and self._inbox_info.get("total"):
            c = self._inbox_info.get("counts") or {}
            need = int(c.get("urgent", 0)) + int(c.get("important", 0))
            views.append(("inbox", f"Inbox {need}" if need else "Inbox"))
        if self._memo_info:
            mi = self._memo_info
            if mi.get("state") == "recording":
                el = int(time.time() - mi.get("started", time.time()))
                views.append(("memo", f"{el // 60}:{el % 60:02d}"))
            else:
                views.append(("memo", "Memo"))
        if self._rec_info:
            ri = self._rec_info
            st = ri.get("state")
            if st == "recording":
                el = int(time.time() - ri.get("started", time.time()))
                views.append(("meeting", f"{el // 60}:{el % 60:02d}" if el < 3600 else f"{el // 3600}h{el % 3600 // 60:02d}"))
            elif st == "processing":
                views.append(("meeting", f"Notes {int(100 * ri.get('progress', 0))}%"))
            else:
                views.append(("meeting", "Notes"))
        if self._news_info and self._news_info.get("cards"):
            views.append(("news", "News"))
        if self._recent_tasks:
            views.append(("tasks", f"Tasks ({len(self._running_tasks) or len(self._recent_tasks)})"))
        if hidden:
            views = [(k, lbl) for k, lbl in views if k not in hidden]
        return views

    def set_timer_info(self, info: dict | None):
        """Update active countdown timer state and animate split-flap flip digits."""
        if not info:
            if self._timer_info is not None:
                self._timer_info = None
                self._flip_digits.clear()
                self._user_picked_view = False
                if self._pill_view == "timer":
                    self._pill_view = "assistant"
                self._measure_target_size()
                self.update()
            return

        is_new = self._timer_info is None or info.get("id") != self._timer_info.get("id")
        rem = max(0, int(info.get("remaining", 0)))
        old_str = getattr(self, "_tm_cur", "")
        self._timer_info = dict(info)
        if not self._timer_info.get("total"):
            totals = getattr(self, "_tm_totals", {})
            totals.setdefault(info.get("id"), rem)
            self._tm_totals = totals
            self._timer_info["total"] = totals[info.get("id")]
        new_str = self._fmt_clock(rem)
        if new_str != old_str:
            self._tm_prev, self._tm_cur, self._tm_t0 = (old_str or new_str), new_str, time.monotonic()
        m, s = divmod(rem, 60)
        h, m = divmod(m, 60)
        slots = [f"{h:02d}", f"{m:02d}", f"{s:02d}"] if h > 0 else [f"{m:02d}", f"{s:02d}"]
        now = time.monotonic()
        if len(self._flip_digits) != len(slots):
            self._flip_digits = {i: {"prev": v, "cur": v, "t0": 0.0} for i, v in enumerate(slots)}
        else:
            for i, v in enumerate(slots):
                st = self._flip_digits[i]
                if st["cur"] != v:
                    st["prev"] = st["cur"]
                    st["cur"] = v
                    st["t0"] = now

        if not self._widget_hidden("timer"):
            if is_new:
                self._pill_view = "timer"
                self._user_picked_view = False
                self._show_drawer = False
                self.tuck_timer.stop()
                if self.tucked:
                    self.set_tucked(False, auto=True)
            elif rem <= 10 and self.state not in ACTIVE and not self._user_picked_view:
                self._pill_view = "timer"
                self.tuck_timer.stop()
                if self.tucked:
                    self.set_tucked(False, auto=True)

        self._measure_target_size()
        if self.anim.interval() != 33:
            self.anim.setInterval(33)
        self.update()

    def _switch_view(self, view: str):
        self._pill_view = view
        self._user_picked_view = True
        if view in ("tasks", "drafts"):
            self._show_drawer = True
        elif view in ("timer", "assistant"):
            self._show_drawer = False
        self.tuck_timer.stop()
        self._measure_target_size()
        if self.anim.interval() != 16:
            self.anim.setInterval(16)
        self.update()

    @staticmethod
    def _fmt_clock(rem: int) -> str:
        m, s_ = divmod(max(0, int(rem)), 60)
        h, m = divmod(m, 60)
        return f"{h}:{m:02d}:{s_:02d}" if h else f"{m:02d}:{s_:02d}"

    @staticmethod
    def _dark_chip(p: QPainter, r: QRectF, icon: str, label: str, hov: bool):
        """The black capsule used for 'go somewhere bigger' buttons (Hub, All news)."""
        p.setPen(QPen(QColor(255, 255, 255, 40 if hov else 22), 1.0))
        p.setBrush(QColor(0, 0, 0, 235) if hov else QColor(0, 0, 0, 200))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        _draw_icon_text(p, QRectF(r.left() + 10, r.top() + (r.height() - 13) / 2, 13, 13), icon, "", ds.INK["1"], 13)
        ds.text(p, QRectF(r.left() + 29, r.top(), r.width() - 29, r.height()), label, "caption", ds.INK["1"], elide=False)

    def _dock_need_w(self) -> float:
        """Width the dock needs to show every view tab plus the Hub button."""
        views = self._available_views()
        if not views:
            return 0.0
        fm = QFontMetricsF(ds.font("caption"))
        tabs = sum(10 + 13 + 6 + fm.horizontalAdvance(lbl if len(lbl) <= 14 else lbl[:13] + "…") + 10 + 2
                   for _, lbl in views)
        hub_w = 24 + 13 + 6 + fm.horizontalAdvance("Hub") + 4
        return (ds.PAD_X - 2) + tabs + 6 + (30 if self._pinned_view else 0) + (0 if self._memo_info else 30) \
            + 30 + hub_w + ds.PAD_X

    def _cursor_inside_pill(self, margin: float = 18.0) -> bool:
        """True if the real physical mouse pointer is inside or above the active pill rect (immune to X11 resize LeaveNotify)."""
        try:
            local = QPointF(self.mapFromGlobal(QCursor.pos()))
            r = self._current_rect()
            hit = QRectF(r.left() - margin, 0.0, r.width() + 2.0 * margin, r.bottom() + margin)
            return hit.contains(local)
        except Exception:
            return False

    def _enter_peek(self):
        if time.monotonic() < getattr(self, "_peek_cooldown_until", 0.0):
            return
        if self.tucked and not self.paused and self._hovered:
            self._peek_mode = True
            self._target_w, self._target_h = 368.0, 44.0
            self._cur_w, self._cur_h = 368.0, 44.0
            self._sw.snap(368.0)
            self._sh.snap(44.0)
            self.set_tucked(False, auto=True)

    def _exit_peek(self):
        if not self._peek_mode or self._hovered:
            return
        if QApplication.activePopupWidget() is not None:
            self._peek_leave_timer.start(1500)
            return
        if not self._running_tasks and self.state not in ACTIVE:
            self._peek_mode = False
            self._peek_cooldown_until = time.monotonic() + 0.40
            self.set_tucked(True)

    def _peek_summary(self) -> tuple[str, str]:
        """Return (left_badge, main_text) for the sleek single-line Hover-to-Peek strip."""
        if self._timer_info is not None:
            rem = max(0, int(self._timer_info.get("remaining", 0)))
            lbl = (self._timer_info.get("label") or "Timer").strip()
            return ("TIMER", f"{lbl} · {self._fmt_clock(rem)}")
        if self._notif_offer is not None:
            who = (self._notif_offer.get("sender") or self._notif_offer.get("app") or "Notice").strip()
            body = " ".join((self._notif_offer.get("body") or self._notif_offer.get("summary") or "").split())
            return ("NEW", f"{who}: {body[:44]}")
        if self._media_info is not None and self._media_info.get("status") == "Playing":
            title = (self._media_info.get("title") or "Playing").strip()
            return ("PLAYING", title[:38])
        if self._rec_info and self._rec_info.get("state") == "recording":
            return ("REC", f"Meeting recording · {self._rec_info.get('title', 'Meeting')[:26]}")
        now_s = time.strftime("%I:%M %p").lstrip("0")
        return ("DELILAH", f"{now_s} · Hey Delilah")

    def _measure_target_size(self):
        if self._peek_mode:
            self._target_w = 368.0
            self._target_h = 44.0
            return
        self._measure_target_size_inner()
        need = self._dock_need_w()
        if need > self._target_w:
            self._target_w = float(min(MAX_W, need))

    def _measure_target_size_inner(self):
        switcher_h = int(ds.DOCK_H) if self._available_views() else 0
        cmd_h = 34 if self._cmd_bar_open else 0
        if self._pill_view == "timer" and self._timer_info is not None:
            rem = max(0, int(self._timer_info.get("remaining", 0)))
            has_hours = rem >= 3600
            w = 420 if has_hours else 380
            h = 112 + switcher_h + cmd_h
            self._target_w = float(w)
            self._target_h = float(h)
            return
        if self._pill_view == "builder" and self._builder is not None:
            self._target_w = float(MAX_W)
            self._target_h = float(min(MAX_H, 40 + self._builder_q_h() + 4 * 30 + 12 + switcher_h + cmd_h))
            return
        if self._pill_view == "memo" and self._memo_info is not None:
            st = self._memo_info.get("state")
            body = {"recording": 168, "saving": 100, "saved": 146, "failed": 112}.get(st, 112)
            self._target_w = float(MAX_W)
            self._target_h = float(min(MAX_H, body + switcher_h + cmd_h))
            return
        if self._pill_view == "meeting" and self._rec_info is not None:
            st = self._rec_info.get("state")
            body = {"recording": 196, "offer": 128, "processing": 112, "ready": 132}.get(st, 112)
            self._target_w = float(MAX_W)
            self._target_h = float(min(MAX_H, body + switcher_h + cmd_h))
            return
        if self._pill_view == "news" and self._news_info is not None:
            n = min(len(self._news_stack()), self._news_fit())
            stacked = 48 + self._NEWS_CARD_H + self._NEWS_PEEK * min(3, max(0, n - 1)) + (22 if n > 1 else 8)
            spread = 48 + max(1, n) * (self._NEWS_ROW_H + 6) + 8
            body = spread if (self._hovered and n > 1) else stacked
            self._target_w = float(MAX_W)
            self._target_h = float(min(MAX_H, body + switcher_h + cmd_h))
            return
        if self._pill_view == "inbox" and self._inbox_info is not None:
            n = len(self._inbox_info.get("mails") or []) or 1
            self._target_w = float(MAX_W)
            self._target_h = float(min(MAX_H, 62 + n * 26 + 10 + switcher_h + cmd_h))
            return
        if self._pill_view == "media" and self._media_info is not None:
            has_len = float(self._media_info.get("length") or 0) > 0
            self._target_w = float(MAX_W)
            self._target_h = float((114 if has_len else 90) + switcher_h + cmd_h)
            return
        if self._pill_view == "focus":
            self._target_w = float(MAX_W)
            self._target_h = float(148 + switcher_h + cmd_h)
            return
        if self._pill_view == "vitals":
            self._target_w = float(MAX_W)
            self._target_h = float(150 + switcher_h + cmd_h)
            return
        if self._pill_view == "clip":
            rows = min(8, max(0, len(self._clip_ring.get("items") or []) - 1))
            body = (108 + rows * 24 + (26 if rows else 0)) if self._clip_ring.get("items") else 96
            self._target_w = float(MAX_W)
            self._target_h = float(body + switcher_h + cmd_h)
            return
        if self._pill_view == "shelf":
            rows = min(3, len(self._shelf_info.get("items") or []))
            body = (62 + rows * 32) if rows else 108
            self._target_w = float(MAX_W)
            self._target_h = float(body + switcher_h + cmd_h)
            return
        if self._pill_view in ("reader", "lens", "money", "power", "predict", "sound", "net"):
            heights = {
                "reader": 148,
                "lens": 144,
                "money": 196 if self._money_info.get("has_goals") else 146,
                "power": 146,
                "predict": 134,
                "sound": 146,
                "net": 136,
            }
            self._target_w = float(MAX_W)
            self._target_h = float(heights[self._pill_view] + switcher_h + cmd_h)
            return
        if self._pill_view in ("media", "focus", "vitals"):
            self._target_w = float(MAX_W)
            self._target_h = float(96 + switcher_h + cmd_h)
            return

        if self._notice_active():
            self._target_w = float(MAX_W)
            self._target_h = float(self._notice_body_h() + switcher_h + cmd_h)
            return
        fm = QFontMetrics(self._font)
        pad_x = 90 + 44  # 1.3x larger avatar left + chevron/wave right
        lines = self.text.splitlines() or [""]
        max_line_w = max(fm.horizontalAdvance(l) for l in lines)
        w = max(MIN_W, min(MAX_W, max_line_w + pad_x + 18))
        if self._available_views():
            w = max(w, 396)
        if self._show_drawer and (self._recent_tasks or self._draft_queue):
            w = max(w, MAX_W)
        if self._clip_offer or self._draft_offer or self._notif_offer:
            w = max(w, MAX_W)

        text_w = int(w - pad_x)
        br = fm.boundingRect(QRect(0, 0, text_w, MAX_H - 40), Qt.TextFlag.TextWordWrap, self.text)
        body_h = max(56, br.height())

        meta_h = 24 if self._meta_line() else 0
        clip_h = 34 if (self._clip_offer or self._draft_offer or self._notif_offer) else 0
        q_rows = min(4, len(self._draft_queue)) if self._show_drawer else 0
        q_h = (q_rows * 26 + 22) if q_rows else 0
        t_rows = len(self._drawer_lines()) if (self._show_drawer and self._recent_tasks) else 0
        drawer_h = q_h + ((t_rows * 26 + 16) if t_rows else 0)

        if self._pill_view == "assistant" and self.state == "done" and not (self._clip_offer or self._draft_offer or self._notif_offer) and len(self.text.strip()) >= 8:
            clip_h = max(clip_h, 30)
        h = max(MIN_H, min(MAX_H, body_h + meta_h + clip_h + drawer_h + switcher_h + cmd_h + 28))
        self._target_w = float(w)
        self._target_h = float(h)

    def _rotate_loading(self):
        pool = [t for t in self._loading_pool if t != self.text]
        if self.state in ACTIVE and pool:
            import random
            self.text = random.choice(pool)
            self._measure_target_size()
            self.update()

    def _toggle_focus_mode(self):
        import quiet
        on = not quiet.focus_mode_on()
        quiet.set_focus_mode(on)
        self.set_status("done", "Focus mode on. Only urgent things will reach you; tap the bell to end it."
                        if on else "Focus mode off.")
        self.update()

    def set_status(self, state: str, text: str):
        self._clip_offer = ""
        if self._notif_offer:
            if state in ("speaking", "idle", "done"):
                # Keep notification chips (Open Link / Read / Reply / Mute 1h) visible while speaking
                self.state = state
                self.update()
                return
            self._notif_offer = None
            self._notif_queue.clear()
        if self._pending_notif and state in ("idle", "done") and not self._running_tasks:
            pending = self._pending_notif
            self._pending_notif = None
            self.state = state
            self.offer_notification(pending)
            return
        reading_mail = bool(self._inbox_info and self._inbox_info.get("reading"))
        if reading_mail and state in ("idle", "listening", "paused"):
            self._inbox_info["reading"] = False      # read-out finished or was interrupted
            reading_mail = False
        if self._news_info and self._news_info.get("reading"):
            if state in ("idle", "listening", "paused"):
                self._news_info["reading"] = False
                self._news_info["show"] = False
            elif self._pill_view == "news":
                reading_mail = True                    # keep the news stack up while she reads
        if self._builder is not None:
            pass                                       # keep the builder steps on screen while she asks
        elif state in ACTIVE and state != "countdown" and not (reading_mail and state in ("speaking", "done", "searching")):
            self._pill_view = "assistant"
            self._user_picked_view = False
        if self._draft_offer:
            if state in ("speaking", "idle"):
                # Keep the drafted reply + buttons visible while Delilah speaks/finishes cue
                self.state = state
                self.update()
                return
            if state in ("listening", "thinking", "searching", "alarm", "error"):
                self._draft_offer = None
        self.state, self.text = state, text
        self._scroll_y = 0.0
        if state in ACTIVE or state == "done":
            self._peek_mode = False
        try:
            import avatar
            avatar.get_engine().set_state(state, text)
        except Exception:
            pass
        # Rotate through LOADING_TEXTS while working, so long waits feel alive
        if not hasattr(self, "_loading_timer"):
            self._loading_timer = QTimer(self)
            self._loading_timer.timeout.connect(self._rotate_loading)
            self._loading_pool = []
        pool = next((lst for lst in config.LOADING_TEXTS.values() if text in lst), None)
        if pool and state in ACTIVE:
            self._loading_pool = pool
            self._loading_timer.start(2400)
        else:
            self._loading_timer.stop()
        self.setToolTip(text)
        self._measure_target_size()
        if state in ACTIVE or self._running_tasks:
            self.tuck_timer.stop()
            if self.tucked and config.AUTO_EXPAND_ON_WAKE:
                self.set_tucked(False, auto=True)
        elif config.AUTO_TUCK_AFTER_SEC and (self._auto_expanded or state == "idle") and not self._pinned_view and not self._cmd_bar_open and not (self._timer_info and self._pill_view == "timer"):
            self.tuck_timer.start(config.AUTO_TUCK_AFTER_SEC * 1000)
        if self.anim.interval() != 33:
            self.anim.setInterval(33)
        self.update()

    def set_tasks(self, running, recent):
        self._running_tasks = list(running)
        self._recent_tasks = list(recent)
        if self._running_tasks:
            self.tuck_timer.stop()
            if self.tucked and config.AUTO_EXPAND_ON_WAKE:
                self.set_tucked(False, auto=True)
        elif config.AUTO_TUCK_AFTER_SEC and not self._show_drawer and self.state not in ACTIVE:
            self.tuck_timer.start(config.AUTO_TUCK_AFTER_SEC * 1000)
        self._measure_target_size()
        if self.anim.interval() != 33:
            self.anim.setInterval(33)
        self.update()

    def set_tucked(self, tucked: bool, auto=False):
        if tucked == self.tucked:
            return
        self.tucked = tucked
        if tucked:
            self._peek_mode = False
            self._peek_leave_timer.stop()
            self._show_drawer = False
            self._hover_tuck = False
        self._auto_expanded = auto and not tucked
        self._opening = not tucked
        self._target = 0.0 if tucked else 1.0
        if not tucked:
            self._resize_for_canvas(compact=False)
        self._measure_target_size()
        if self.anim.interval() != 16:
            self.anim.setInterval(16)
        self.update()

    # ---- geometry ----------------------------------------------------------
    def _screen_rect(self):
        return QApplication.primaryScreen().availableGeometry()

    def _resize_for_canvas(self, compact: bool):
        self._resize_guard_until = time.monotonic() + 0.24
        r = self._screen_rect()
        w, h = (TUCK_WIN_W, TUCK_WIN_H) if compact else (CANVAS_W, CANVAS_H)
        self.setFixedSize(w, h)
        self.move(r.center().x() - w // 2, r.top())
        self._mask_key = None
        rect = self._current_rect()
        self._update_input_mask(rect, min(ds.R_SHELL, rect.height() / 2.0))

    def _pin_all_desktops(self):
        """Pin pill on every workspace so Win+D / Space switches never hide it (X11 DOCK+STICKY, or macOS Spaces)."""
        if sys.platform == "darwin":
            import mac_platform
            mac_platform.pin_window_all_spaces(int(self.winId()))
            return
        xprop = shutil.which("xprop")
        if not xprop:
            return
        try:
            wid = str(int(self.winId()))
            for args in (
                ["-id", wid, "-f", "_NET_WM_WINDOW_TYPE", "32a", "-set", "_NET_WM_WINDOW_TYPE", "_NET_WM_WINDOW_TYPE_DOCK"],
                ["-id", wid, "-f", "_NET_WM_DESKTOP", "32c", "-set", "_NET_WM_DESKTOP", "4294967295"],
                ["-id", wid, "-f", "_NET_WM_STATE", "32a", "-set", "_NET_WM_STATE",
                 "_NET_WM_STATE_STICKY,_NET_WM_STATE_ABOVE,_NET_WM_STATE_SKIP_TASKBAR,_NET_WM_STATE_SKIP_PAGER"],
            ):
                subprocess.run([xprop, *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.5)
        except Exception:
            pass

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(40, self._pin_all_desktops)

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.Type.WindowStateChange and (self.windowState() & Qt.WindowState.WindowMinimized):
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
            self.showNormal()
            self.raise_()
            QTimer.singleShot(40, self._pin_all_desktops)

    def _sync_theme(self, force: bool = False):
        """Hot-reload theme setting when ~/.config/delilah/config.toml changes."""
        try:
            p = config.USER_CONFIG
            mt = p.stat().st_mtime if p.exists() else 0.0
            if not force and mt == self._cfg_mtime:
                return
            self._cfg_mtime = mt
            if p.exists():
                import tomllib
                with open(p, "rb") as f:
                    data = tomllib.load(f)
                t = str(data.get("theme", config.THEME)).strip().lower()
                if t in THEME_ORB_IDLE:
                    config.THEME = t
                if "smart_clipboard_pill" in data and isinstance(data["smart_clipboard_pill"], bool):
                    config.SMART_CLIPBOARD_PILL = data["smart_clipboard_pill"]
            COLORS["idle"] = THEME_ORB_IDLE.get(config.THEME, "#38bdf8")
            self.update()
        except Exception:
            pass

    # ---- animation tick ----------------------------------------------------
    def _tick(self):
        t_now = time.monotonic()
        dt = min(0.06, max(0.001, t_now - self._last_tick))
        self._last_tick = t_now
        self._frame_dt = dt
        self._theme_tick = (self._theme_tick + 1) % 90
        if self._theme_tick == 0:
            self._sync_theme()
        # Frame-rate-independent phase (2.0 rad/s regardless of adaptive tick interval)
        self.phase = (self.phase + dt * 2.0) % (2 * math.pi)

        # Smooth cross-dissolve of accent color across states (purple <-> cyan <-> emerald <-> rose)
        tgt_c = QColor(COLORS.get(self.state, "#6d5efc"))
        ck = 1.0 - math.exp(-11.0 * dt)
        self._col_rgb[0] += (tgt_c.red() - self._col_rgb[0]) * ck
        self._col_rgb[1] += (tgt_c.green() - self._col_rgb[1]) * ck
        self._col_rgb[2] += (tgt_c.blue() - self._col_rgb[2]) * ck
        color_moving = (
            abs(tgt_c.red() - self._col_rgb[0]) > 0.6
            or abs(tgt_c.green() - self._col_rgb[1]) > 0.6
            or abs(tgt_c.blue() - self._col_rgb[2]) > 0.6
        )

        # Smooth hover aura & cursor spotlight tracking
        hk_tgt = 1.0 if self._hovered else 0.0
        self._hover_k += (hk_tgt - self._hover_k) * (1.0 - math.exp(-15.0 * dt))
        if abs(hk_tgt - self._hover_k) < 0.004:
            self._hover_k = hk_tgt
        hover_fading = abs(hk_tgt - self._hover_k) > 0.004
        if self._cursor_pos.x() >= 0:
            if self._spot_pos.x() < 0:
                self._spot_pos = QPointF(self._cursor_pos)
            else:
                sk = 1.0 - math.exp(-22.0 * dt)
                self._spot_pos = QPointF(
                    self._spot_pos.x() + (self._cursor_pos.x() - self._spot_pos.x()) * sk,
                    self._spot_pos.y() + (self._cursor_pos.y() - self._spot_pos.y()) * sk,
                )

        if self.state in ("listening", "speaking"):
            try:
                from voice import get_audio_levels
                target_lv = get_audio_levels()
            except Exception:
                target_lv = [0.0, 0.0, 0.0, 0.0]
            k_up = 1.0 - math.exp(-28.0 * dt)
            k_dn = 1.0 - math.exp(-11.0 * dt)
            for i in range(4):
                cur = self._wave_levels[i]
                tgt = target_lv[i] if i < len(target_lv) else 0.0
                self._wave_levels[i] = cur + (tgt - cur) * (k_up if tgt > cur else k_dn)
        else:
            decay = math.exp(-10.0 * dt)
            self._wave_levels = [v * decay for v in self._wave_levels]
        rec_live = bool(self._rec_info and self._rec_info.get("state") in ("recording", "processing")
                        and not self.tucked)
        self._sample_wave()
        memo_live = bool(self._memo_info and self._memo_info.get("state") in ("recording", "saving") and not self.tucked)
        if memo_live:
            self._sample_memo()

        # Physical C1-continuous spring for open / close (preserves velocity on mid-flight hover reversal)
        self._open_s.target = self._target
        open_moving = self._open_s.step(dt)
        if abs(self._progress - self._open_s.x) > 1e-4 or open_moving:
            self._progress = max(0.0, min(1.05, self._open_s.x))
            if not open_moving and self._progress <= 0.001 and self.tucked:
                self._progress = 0.0
                if self.width() != TUCK_WIN_W:
                    self._resize_for_canvas(compact=True)

        self._press_s.target = 0.984 if (self._pressed and not self.tucked) else 1.0
        press_moving = self._press_s.step(dt)

        self._sw.target, self._sh.target = self._target_w, self._target_h
        if abs(self._sw.x - self._cur_w) > 1.0 and abs(self._sw.v) < 1e-6:   # size set elsewhere: follow
            self._sw.snap(self._cur_w)
            self._sh.snap(self._cur_h)
        moving = self._sw.step(dt) | self._sh.step(dt)
        moving = self._dock_x.step(dt) | self._dock_w.step(dt) | open_moving | press_moving | moving

        animating = (
            moving
            or color_moving
            or hover_fading
            or (t_now - self._view_t0) < 0.30
            or self._news_animating()
            or abs(self._cur_w - self._target_w) > 0.1
            or abs(self._cur_h - self._target_h) > 0.1
        )
        flipping = any((t_now - d["t0"]) < 0.28 for d in self._flip_digits.values()) if self._flip_digits else False
        media_playing = (self._pill_view == "media" and self._media_info is not None and self._media_info.get("status") == "Playing")
        other_busy = animating or flipping or self.state in ACTIVE or bool(self._running_tasks)
        busy = other_busy or media_playing
        needs_paint = (not self.tucked) or busy

        if moving or abs(self._cur_w - self._sw.x) > 0.03 or abs(self._cur_h - self._sh.x) > 0.03:
            self._cur_w = min(float(CANVAS_W - 8), max(40.0, self._sw.x))
            self._cur_h = min(float(CANVAS_H - FULL_Y - 6), max(6.0, self._sh.x))
            needs_paint = True
        if t_now - self._view_t0 < 0.30 or color_moving or hover_fading:
            needs_paint = True

        if rec_live:
            needs_paint = True
        if memo_live:
            needs_paint = True
        # Buttery 60 FPS during any spring/color/hover transition, 30 FPS when hovered or active,
        # 24 FPS expanded idle & tucked 36-frame sprite-blit (costs <0.1% CPU).
        if animating or flipping or moving:
            target_ms = 16
        elif other_busy or self._hovered or (rec_live and self._pill_view == "meeting") \
                or self._notice_active() or (memo_live and self._pill_view == "memo"):
            target_ms = 28
        elif media_playing:
            target_ms = 90 if (self._media_info or {}).get("kind") == "video" else 42
        else:
            target_ms = 42 if not self.tucked else 45
        if not self.tucked and t_now - getattr(self, "_last_hidden_poll", 0.0) > 0.8:
            self._last_hidden_poll = t_now
            cur_h = frozenset(ds.hidden_pill_widgets())
            if cur_h != getattr(self, "_last_hidden_widgets", None):
                self._last_hidden_widgets = cur_h
                if self._pinned_view in cur_h:
                    self._pinned_view = None
                if self._pill_view in cur_h:
                    self._pill_view = "assistant"
                    self._show_drawer = False
                self._measure_target_size()
                needs_paint = True

        if not self.tucked and self._pill_view == "timer" and self._timer_info and not self._timer_info.get("paused"):
            needs_paint = True                    # the progress edge creeps continuously
            target_ms = min(target_ms, 50)
        if not self.tucked and self._pill_view == "assistant" and self._idle_glance():
            needs_paint = True                    # breathing "listening" bars + the clock
            target_ms = min(target_ms, 33 if self._hovered else 55)
        if self.tucked and not busy:
            needs_paint = not self.paused
        if self.anim.interval() != target_ms:
            self.anim.setInterval(target_ms)

        if needs_paint:
            self.update()

    # ---- now-playing visuals (cheap: pixmaps are built once per track, then only rotated/blitted)
    def _art_pixmap(self, path: str):
        if not path:
            return None
        if path not in self._art_cache:
            pm = QPixmap(path)
            if pm.isNull():
                self._art_cache[path] = None
            else:   # keep it small: the box is tiny, and big covers waste memory
                self._art_cache[path] = pm.scaled(240, 240, Qt.AspectRatioMode.KeepAspectRatio,
                                                  Qt.TransformationMode.SmoothTransformation)
            if len(self._art_cache) > 12:
                self._art_cache.pop(next(iter(self._art_cache)))
        return self._art_cache[path]

    def _disc_pixmap(self, art_path: str, d: int, accent: QColor) -> QPixmap:
        """A vinyl record with the cover art as its label, rendered once per track and size."""
        dpr = self.devicePixelRatioF() or 1.0
        key = (art_path, d, round(dpr, 2), accent.name())
        pm = self._disc_cache.get(key)
        if pm is not None:
            return pm
        n = int(d * dpr)
        pm = QPixmap(n, n)
        pm.fill(Qt.GlobalColor.transparent)
        q = QPainter(pm)
        q.setRenderHint(QPainter.RenderHint.Antialiasing)
        q.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = QRectF(0, 0, n, n)
        g = QRadialGradient(r.center(), n / 2)
        g.setColorAt(0.0, QColor(40, 40, 46))
        g.setColorAt(0.92, QColor(12, 12, 16))
        g.setColorAt(1.0, QColor(30, 30, 36))
        q.setPen(Qt.PenStyle.NoPen)
        q.setBrush(g)
        q.drawEllipse(r)
        q.setBrush(Qt.BrushStyle.NoBrush)
        for i in range(5):                                   # grooves
            rr = n / 2 * (0.88 - i * 0.085)
            q.setPen(QPen(QColor(255, 255, 255, 18 if i % 2 else 30), max(1.0, dpr * 0.6)))
            q.drawEllipse(r.center(), rr, rr)
        q.setPen(QPen(QColor(255, 255, 255, 60), dpr))      # sheen
        q.drawArc(r.adjusted(n * 0.12, n * 0.12, -n * 0.12, -n * 0.12), 40 * 16, 50 * 16)
        lab = n * 0.42
        lr = QRectF((n - lab) / 2, (n - lab) / 2, lab, lab)
        path = QPainterPath()
        path.addEllipse(lr)
        art = self._art_pixmap(art_path)
        if art is not None:
            q.setClipPath(path)
            s_ = min(art.width(), art.height())
            src = QRectF((art.width() - s_) / 2, (art.height() - s_) / 2, s_, s_)
            q.drawPixmap(lr, art, src)
            q.setClipping(False)
        else:
            q.fillPath(path, accent)
        q.setBrush(QColor(12, 12, 16))
        q.setPen(Qt.PenStyle.NoPen)
        q.drawEllipse(r.center(), n * 0.035, n * 0.035)    # spindle hole
        q.end()
        pm.setDevicePixelRatio(dpr)
        if len(self._disc_cache) > 6:
            self._disc_cache.pop(next(iter(self._disc_cache)))
        self._disc_cache[key] = pm
        return pm

    def _media_position(self, mi: dict) -> float:
        pos = float(mi.get("position") or 0.0)
        if mi.get("status") == "Playing" and mi.get("t"):
            pos += max(0.0, time.monotonic() - float(mi["t"]))
        return min(pos, float(mi.get("length") or pos))

    def _draw_media_visual(self, p: QPainter, mi: dict, x: float, y: float, h: float, accent: QColor) -> float:
        """Disc for music, mini video frame for video. Returns the width used."""
        is_play = mi.get("status") == "Playing"
        if mi.get("kind") == "video":
            w = h * 16 / 9
            r = QRectF(x, y, w, h)
            clip = QPainterPath()
            clip.addRoundedRect(r, 7, 7)
            p.save()
            p.setClipPath(clip)
            p.fillRect(r, QColor(8, 8, 12))
            art = self._art_pixmap(mi.get("art", ""))
            if art is not None:     # cover-fit the thumbnail
                sc = max(w / art.width(), h / art.height())
                sw, sh = w / sc, h / sc
                p.drawPixmap(r, art, QRectF((art.width() - sw) / 2, (art.height() - sh) / 2, sw, sh))
            if not is_play:
                p.fillRect(r, QColor(0, 0, 0, 110))
            length = float(mi.get("length") or 0.0)
            if length > 0:          # progress bar along the bottom, like a real player
                frac = self._media_position(mi) / length
                p.fillRect(QRectF(x, y + h - 3, w, 3), QColor(255, 255, 255, 70))
                p.fillRect(QRectF(x, y + h - 3, w * max(0.0, min(1.0, frac)), 3), QColor(239, 68, 68))
            p.restore()
            p.setPen(QPen(QColor(255, 255, 255, 40), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r, 7, 7)
            if not is_play:
                _draw_icon_text(p, r, "play", "", QColor(255, 255, 255), 14)
            return w
        # music: spinning record (~33 rpm feel), paused records stop where they are
        now = time.monotonic()
        if is_play and self._disc_t:
            self._disc_angle = (self._disc_angle + (now - self._disc_t) * 120.0) % 360.0
        self._disc_t = now
        d = int(h)
        pm = self._disc_pixmap(mi.get("art", ""), d, accent)
        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.translate(x + d / 2, y + d / 2)
        p.rotate(self._disc_angle)
        p.drawPixmap(QRectF(-d / 2, -d / 2, d, d), pm, QRectF(pm.rect()))
        p.restore()
        return float(d)

    def _draw_flip_card(self, p: QPainter, r: QRectF, prev_txt: str, cur_txt: str, prog: float, accent: QColor):
        """Render one split-flap flip-clock digit pair with top-to-bottom 3D fold animation."""
        half_h = r.height() / 2.0
        top_r = QRectF(r.left(), r.top(), r.width(), half_h)
        bot_r = QRectF(r.left(), r.top() + half_h, r.width(), half_h)

        def _paint_half(rect_full: QRectF, clip_rect: QRectF, txt: str, is_top: bool, shade: float = 1.0):
            p.save()
            p.setClipRect(clip_rect)
            card = QPainterPath()
            card.addRoundedRect(rect_full, 6, 6)
            col = QColor(24, 31, 46) if is_top else QColor(15, 20, 31)
            if shade < 1.0:
                col = QColor(int(col.red() * shade), int(col.green() * shade), int(col.blue() * shade))
            p.fillPath(card, col)
            p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 85), 1.0))
            p.drawPath(card)
            p.setFont(self._flip_font)
            p.setPen(QColor(248, 250, 252) if is_top else QColor(226, 232, 240))
            p.drawText(rect_full, Qt.AlignmentFlag.AlignCenter, txt)
            p.restore()

        if prog >= 1.0 or prev_txt == cur_txt:
            _paint_half(r, top_r, cur_txt, True)
            _paint_half(r, bot_r, cur_txt, False)
        elif prog < 0.5:
            # Static background: new top revealed underneath, old bottom still visible
            _paint_half(r, top_r, cur_txt, True)
            _paint_half(r, bot_r, prev_txt, False)
            # Folding flap: old top rotating down toward hinge
            scale_y = max(0.02, math.cos(prog * math.pi))
            p.save()
            p.translate(r.center().x(), r.top() + half_h)
            p.scale(1.0, scale_y)
            p.translate(-r.center().x(), -(r.top() + half_h))
            _paint_half(r, top_r, prev_txt, True, shade=0.72 + 0.28 * scale_y)
            p.restore()
        else:
            # Static background: new top + old bottom until flap lands
            _paint_half(r, top_r, cur_txt, True)
            _paint_half(r, bot_r, prev_txt, False)
            # Unfolding flap: new bottom rotating down from hinge
            scale_y = max(0.02, math.sin((prog - 0.5) * math.pi))
            p.save()
            p.translate(r.center().x(), r.top() + half_h)
            p.scale(1.0, scale_y)
            p.translate(-r.center().x(), -(r.top() + half_h))
            _paint_half(r, bot_r, cur_txt, False, shade=0.75 + 0.25 * scale_y)
            p.restore()

        # Crisp split-flap hinge line & side notches
        hy = r.top() + half_h
        p.setPen(QPen(QColor(4, 6, 12, 220), 1.4))
        p.drawLine(QPointF(r.left() + 1, hy), QPointF(r.right() - 1, hy))
        p.setPen(QPen(QColor(255, 255, 255, 24), 1.0))
        p.drawLine(QPointF(r.left() + 2, hy + 1.2), QPointF(r.right() - 2, hy + 1.2))

    # ---- painting ----------------------------------------------------------
    def _current_rect(self) -> QRectF:
        e = max(0.0, self._progress)
        w = TUCK_W + (self._cur_w - TUCK_W) * e
        h = TUCK_H + (self._cur_h - TUCK_H) * e
        y = TUCK_Y + (FULL_Y - TUCK_Y) * min(1.06, e)
        x = (self.width() - w) / 2.0
        return QRectF(x, max(0.0, y), max(TUCK_W, w), max(TUCK_H, h))

    def _draw_orb(self, p: QPainter, cx: float, cy: float, radius: float, active: bool):
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        st = self.state
        col = QColor(COLORS.get(st, "#818cf8"))
        ph = self.phase

        # 1) State motion: shake (error), bounce (speaking/alarm/idle), pulse (scale)
        dx = dy = 0.0
        scale = 1.0
        if st == "error":
            dx = math.sin(ph * 18.0) * 3.8 * (0.6 + 0.4 * math.sin(ph * 4.5))
            scale = 0.96 + 0.06 * abs(math.sin(ph * 6.0))
        elif st in ("alarm", "countdown"):
            dy = -abs(math.sin(ph * 4.2)) * 5.0
            scale = 0.95 + 0.10 * abs(math.sin(ph * 4.2))
        elif st == "speaking":
            dy = math.sin(ph * 4.8) * 3.0
            scale = 0.96 + 0.08 * (0.5 + 0.5 * math.sin(ph * 6.2))
        elif st == "listening":
            scale = 0.96 + 0.08 * (0.5 + 0.5 * math.sin(ph * 3.2))
        elif st == "warming":
            scale = 0.92 + 0.08 * (0.5 + 0.5 * math.sin(ph * 2.4))
        elif st in ("thinking", "searching"):
            dy = math.sin(ph * 2.0) * 2.0
            scale = 0.96 + 0.05 * (0.5 + 0.5 * math.sin(ph * 3.0))
        else:  # idle / waiting / done / paused
            dy = math.sin(ph * 0.9) * 2.0
            scale = 0.97 + 0.04 * (0.5 + 0.5 * math.sin(ph * 1.1))

        ocx, ocy = cx + dx, cy + dy
        r = radius * scale
        breathe = 0.5 + 0.5 * math.sin(ph * (2.2 if active else 0.9))

        # 1) Soft outer aura
        halo_r = r * (1.75 if active else 1.45)
        aura = QRadialGradient(QPointF(ocx, ocy), halo_r)
        c_aura = QColor(col)
        c_aura.setAlphaF((0.46 if active else 0.22) * (0.72 + 0.28 * breathe))
        aura.setColorAt(0.0, c_aura)
        aura.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setBrush(aura)
        p.drawEllipse(QPointF(ocx, ocy), halo_r, halo_r)

        # 2) Expanding sonic ripples while listening, speaking, or alarming
        if st in ("listening", "speaking", "alarm", "countdown"):
            p.save()
            for k in range(2):
                prog = (ph * (0.75 if st == "listening" else 1.0) + k * 0.5) % 1.0
                rr = r * (1.0 + 0.55 * prog)
                rc = QColor(col)
                rc.setAlphaF(0.45 * (1.0 - prog))
                p.setPen(QPen(rc, 1.5))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QPointF(ocx, ocy), rr, rr)
            p.restore()

        # 3) Gather / Scatter particles (warming=gather, thinking/searching=scatter+gather, error=scatter)
        if st in ("warming", "thinking", "searching", "error"):
            n_pts = 10
            for i in range(n_pts):
                base_ang = i * (2.0 * math.pi / n_pts)
                if st == "warming":
                    # Gather: spiral inward toward core
                    prog = (ph * 0.65 + i / n_pts) % 1.0
                    dist = r * (1.55 - 1.25 * prog)
                    ang = base_ang + ph * 1.8 + prog * 1.5
                    alpha = int(210 * math.sin(prog * math.pi))
                elif st == "error":
                    # Scatter: burst outward
                    prog = (ph * 1.1 + i * 0.13) % 1.0
                    dist = r * (0.9 + 0.7 * prog)
                    ang = base_ang + math.sin(ph * 3.0 + i) * 0.25
                    alpha = int(230 * (1.0 - prog))
                else:
                    # Thinking / Searching: rhythmic scatter & gather wave
                    wave = 0.5 + 0.5 * math.sin(ph * 2.2 + i * 0.6)
                    dist = r * (0.95 + 0.55 * wave)
                    ang = base_ang + ph * (1.6 if st == "searching" else -1.3)
                    alpha = int(120 + 115 * wave)
                px = ocx + math.cos(ang) * dist
                py = ocy + math.sin(ang) * dist
                pc = QColor(col.lighter(135))
                pc.setAlpha(max(0, min(255, alpha)))
                p.setBrush(pc)
                pr = 2.0 + 1.4 * (0.5 + 0.5 * math.sin(ph * 3.0 + i))
                p.drawEllipse(QPointF(px, py), pr, pr)

        # 4) Clip to sphere body
        clip = QPainterPath()
        clip.addEllipse(QPointF(ocx, ocy), r, r)
        p.setClipPath(clip)

        p.setBrush(QColor(12, 16, 30))
        p.drawEllipse(QPointF(ocx, ocy), r, r)

        # State-specific internal plasma palette
        if st == "warming":
            palette = [QColor(251, 191, 36, 230), QColor(245, 158, 11, 225), QColor(253, 224, 71, 210), QColor(217, 119, 6, 215)]
        elif st == "error":
            palette = [QColor(251, 113, 133, 235), QColor(239, 68, 68, 230), QColor(244, 63, 94, 220), QColor(190, 18, 60, 215)]
        elif st in ("alarm", "countdown"):
            palette = [QColor(249, 115, 22, 235), QColor(251, 146, 60, 225), QColor(239, 68, 68, 220), QColor(253, 186, 116, 215)]
        elif st in ("speaking", "done"):
            palette = [QColor(52, 211, 153, 230), QColor(16, 185, 129, 225), QColor(34, 211, 238, 210), QColor(110, 231, 183, 215)]
        elif st in ("thinking", "searching"):
            palette = [QColor(96, 165, 250, 230), QColor(129, 140, 248, 225), QColor(168, 85, 247, 215), QColor(56, 189, 248, 220)]
        else:  # idle / waiting / listening / paused
            c1 = col
            c2 = col.darker(130)
            c3 = col.lighter(125)
            c4 = col.darker(155)
            palette = [QColor(c1.red(), c1.green(), c1.blue(), 225), QColor(c2.red(), c2.green(), c2.blue(), 215),
                       QColor(c3.red(), c3.green(), c3.blue(), 205), QColor(c4.red(), c4.green(), c4.blue(), 200)]

        speed = 2.0 if active else 0.75
        spread = 0.42 if active else 0.28
        for i, c in enumerate(palette):
            ang = ph * (speed + i * 0.35) + i * (math.pi / 2)
            ox = ocx + math.cos(ang) * r * spread
            oy = ocy + math.sin(ang * 1.18) * r * spread
            blob = QRadialGradient(QPointF(ox, oy), r * 0.95)
            blob.setColorAt(0.0, c)
            blob.setColorAt(1.0, QColor(c.red(), c.green(), c.blue(), 0))
            p.setBrush(blob)
            p.drawEllipse(QPointF(ox, oy), r * 0.95, r * 0.95)

        # Luminous core + top-left specular sheen
        core = QRadialGradient(QPointF(ocx, ocy), r * 0.58)
        core.setColorAt(0.0, QColor(255, 255, 255, 215 if active else 145))
        core.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setBrush(core)
        p.drawEllipse(QPointF(ocx, ocy), r * 0.58, r * 0.58)

        spec = QRadialGradient(QPointF(ocx - r * 0.32, ocy - r * 0.32), r * 0.42)
        spec.setColorAt(0.0, QColor(255, 255, 255, 165))
        spec.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setBrush(spec)
        p.drawEllipse(QPointF(ocx - r * 0.32, ocy - r * 0.32), r * 0.42, r * 0.42)

        p.restore()

        # 5) Counter-rotating orbital arcs while thinking/searching/warming
        if st in ("thinking", "searching", "warming"):
            p.save()
            p.setBrush(Qt.BrushStyle.NoBrush)
            pen1 = QPen(col.lighter(135), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(pen1)
            arc_r1 = r + 3.5
            start1 = int(-math.degrees(ph * 2.4) * 16)
            p.drawArc(QRectF(ocx - arc_r1, ocy - arc_r1, arc_r1 * 2, arc_r1 * 2), start1, 105 * 16)

            pen2 = QPen(QColor(255, 255, 255, 140), 1.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(pen2)
            arc_r2 = r + 6.5
            start2 = int(math.degrees(ph * 1.7) * 16)
            p.drawArc(QRectF(ocx - arc_r2, ocy - arc_r2, arc_r2 * 2, arc_r2 * 2), start2, 75 * 16)
            p.restore()

    def _draw_wave_bars(self, p: QPainter, x: float, cy: float):
        """Compact live audio bars reactive to mic input (listening) or speech playback (speaking)."""
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        col = QColor(52, 211, 153, 225) if self.state == "speaking" else QColor(56, 189, 248, 220)
        p.setBrush(col)
        for i in range(4):
            lv = self._wave_levels[i] if i < len(self._wave_levels) else 0.0
            h = 4.0 + 18.0 * max(0.0, min(1.0, lv))
            p.drawRoundedRect(QRectF(x + i * 5.0, cy - h / 2.0, 2.8, h), 1.4, 1.4)
        p.restore()

    def _update_input_mask(self, rect: QRectF, rad: float):
        """Only the visible card (plus its glow) takes clicks and hover; the rest of the big
        transparent canvas passes the mouse through to the window underneath.

        Uses an X11 *input* shape, which never touches what is drawn. (QWidget.setMask also
        clips the picture, and re-shaping it every animation frame made the pill flash.)"""
        m = MASK_MARGIN
        # While springs are actively morphing, mask once to the union envelope of current & target
        # rects so we never stall XWayland with 60 synchronous XShapeCombineRectangles calls/sec.
        morphing = (
            abs(self._open_s.x - self._target) > 0.01
            or abs(self._sw.x - self._target_w) > 1.5
            or abs(self._sh.x - self._target_h) > 1.5
        )
        if morphing and not self.tucked:
            tw = max(rect.width(), self._target_w)
            th = max(rect.height(), self._target_h)
            tx = (self.width() - tw) / 2.0
            mask_r = QRectF(min(rect.left(), tx), 0.0, max(rect.right(), tx + tw) - min(rect.left(), tx), max(rect.bottom(), FULL_Y + th))
        else:
            mask_r = rect
        kids = [ch.geometry() for ch in self.findChildren(QWidget)
                if ch.isVisible() and ch.parentWidget() is self]
        key = (round(mask_r.x()), round(mask_r.y()), round(mask_r.width()), round(mask_r.height()),
               self.width(), self.height(), tuple((g.x(), g.y(), g.width(), g.height()) for g in kids))
        if key == getattr(self, "_mask_key", None):
            return
        self._mask_key = key
        dpr = self.devicePixelRatioF()
        r = QRectF(mask_r.left() - m, 0.0, mask_r.width() + 2 * m, mask_r.bottom() + m)
        rects = _rounded_rect_strips(r.x(), r.y(), r.width(), r.height(), min(rad + m, r.height() / 2))
        rects += [(g.x(), g.y(), g.width(), g.height()) for g in kids]
        import sys as _sys
        if _sys.platform in ("win32", "darwin"):
            from PyQt6.QtGui import QRegion
            reg = QRegion()
            for rx, ry, rw, rh in rects:
                if rw > 0 and rh > 0:
                    reg = reg.united(QRegion(int(rx), int(ry), int(rw), int(rh)))
            self.setMask(reg)
            return
        _x11_set_input_shape(int(self.winId()), [tuple(int(round(v * dpr)) for v in t) for t in rects])

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        rect = self._current_rect()
        rad = min(ds.R_SHELL, rect.height() / 2.0)
        active = self.state in ACTIVE or bool(self._running_tasks)
        col = QColor(
            max(0, min(255, int(round(self._col_rgb[0])))),
            max(0, min(255, int(round(self._col_rgb[1])))),
            max(0, min(255, int(round(self._col_rgb[2])))),
        )
        c1, c2, c3 = _state_triad(self.state, col)

        self._update_input_mask(rect, rad)

        # Fast-path: when fully tucked & idle (and hover fade settled), blit 36-frame pre-rendered glow sprite
        if self._progress == 0.0 and self.tucked and not (active or self.state == "error") and self._hover_k in (0.0, 1.0):
            cache = getattr(self, "_tuck_sprites", None)
            if cache is None:
                cache = {}
                self._tuck_sprites = cache
            dpr = round(float(self.devicePixelRatioF() or 1.0), 2)
            n_frames = 36
            idx = int((self.phase / (2.0 * math.pi)) * n_frames) % n_frames
            tmr_frac = 0.0
            if self._timer_info and int(self._timer_info.get("total", 0) or 0) > 0:
                tot = float(self._timer_info["total"])
                rem = max(0.0, float(self._timer_info.get("remaining", 0) or 0))
                tmr_frac = max(0.0, min(1.0, 1.0 - (rem / max(1.0, tot))))
            tmr_b = int(round(tmr_frac * 24.0))
            has_notif_beacon = bool(self._notif_offer or self._pending_notif or self._notif_queue)
            media_or_rec = bool(
                (self._media_info and self._media_info.get("status") == "Playing")
                or (self._rec_info and self._rec_info.get("state") == "recording")
            )
            key = (self.state, bool(self._hovered), bool(self.paused), c1.name(), dpr, self.width(), self.height(), idx, tmr_b, has_notif_beacon, media_or_rec)
            pm = cache.get(key)
            if pm is None:
                if len(cache) > 144:
                    cache.clear()
                ph_q = (idx / float(n_frames)) * (2.0 * math.pi)
                pm = QPixmap(int(round(self.width() * dpr)), int(round(self.height() * dpr)))
                pm.setDevicePixelRatio(dpr)
                pm.fill(Qt.GlobalColor.transparent)
                sp_p = QPainter(pm)
                sp_p.setRenderHint(QPainter.RenderHint.Antialiasing)
                sp_p.setPen(Qt.PenStyle.NoPen)
                if not self.paused:
                    breathe = 0.5 + 0.5 * math.sin(ph_q * (2.4 if media_or_rec else 1.25))
                    hov_boost = 1.35 if self._hovered else (1.18 if media_or_rec else 1.0)
                    shift = 0.5 + 0.5 * math.sin(ph_q * 0.9)
                    aura_rx = rect.width() * 0.82 + 16.0
                    aura_ry = rect.height() * 2.1 + 11.0
                    sp_p.save()
                    sp_p.translate(rect.center())
                    sp_p.scale(1.0, aura_ry / max(1.0, aura_rx))
                    aura = QRadialGradient(QPointF(0.0, 0.0), aura_rx)
                    ac1, ac2 = QColor(c1), QColor(c2)
                    ac1.setAlpha(min(255, int((78 + 46 * breathe) * hov_boost)))
                    ac2.setAlpha(min(255, int((34 + 24 * breathe) * hov_boost)))
                    aura.setColorAt(0.0, ac1)
                    aura.setColorAt(0.55, ac2)
                    aura.setColorAt(1.0, QColor(0, 0, 0, 0))
                    sp_p.setBrush(aura)
                    sp_p.drawEllipse(QPointF(0.0, 0.0), aura_rx, aura_rx)
                    sp_p.restore()
                    for g_px, base_a in ((9.5, 26), (6.0, 52), (3.2, 92)):
                        gr = rect.adjusted(-g_px, -g_px * 0.78, g_px, g_px * 0.92)
                        grad = QLinearGradient(gr.left(), gr.top(), gr.right(), gr.bottom())
                        alpha = min(255, int(base_a * (0.76 + 0.24 * breathe) * hov_boost))
                        g1, g2, g3 = QColor(c1), QColor(c2), QColor(c3)
                        g1.setAlpha(alpha); g2.setAlpha(alpha); g3.setAlpha(alpha)
                        grad.setColorAt(0.0, g1)
                        grad.setColorAt(0.2 + 0.6 * shift, g2)
                        grad.setColorAt(1.0, g3)
                        gp = QPainterPath()
                        gp.addRoundedRect(gr, rad + g_px, rad + g_px)
                        sp_p.fillPath(gp, grad)
                body_p = QPainterPath()
                body_p.addRoundedRect(rect, rad, rad)
                base_dark = QColor(getattr(config, "PILL_COLOR", "#000000"))
                base_dark.setAlpha(255)
                sp_p.fillPath(body_p, base_dark)
                # Glanceable timer progress bar inside the collapsed capsule
                if tmr_b > 0:
                    sp_p.save()
                    sp_p.setClipPath(body_p)
                    pw = rect.width() * (tmr_b / 24.0)
                    pg = QLinearGradient(rect.left(), rect.top(), rect.left() + pw, rect.top())
                    pg.setColorAt(0.0, QColor(c1.red(), c1.green(), c1.blue(), 190))
                    pg.setColorAt(1.0, QColor(c3.red(), c3.green(), c3.blue(), 235))
                    sp_p.fillRect(QRectF(rect.left(), rect.top(), pw, rect.height()), pg)
                    sp_p.restore()
                # Warm amber corner beacon for waiting unread notification
                if has_notif_beacon and not self.paused:
                    sp_p.setBrush(QColor(251, 191, 36, 235))
                    sp_p.drawEllipse(QPointF(rect.right() - 6.0, rect.center().y()), 2.4, 2.4)
                breathe = 0.5 + 0.5 * math.sin(ph_q * 1.25)
                rim_a = min(255, int((168 + 62 * breathe) * (1.15 if self._hovered else 1.0)))
                rc1, rc2, rc3 = QColor(c1), QColor(c2).lighter(125), QColor(c3)
                rc1.setAlpha(rim_a if not self.paused else 75)
                rc2.setAlpha(min(255, int(rim_a * 1.1)) if not self.paused else 75)
                rc3.setAlpha(rim_a if not self.paused else 75)
                rim_grad = QLinearGradient(rect.left(), rect.top(), rect.right(), rect.bottom())
                shift = 0.5 + 0.5 * math.sin(ph_q * 0.9)
                rim_grad.setColorAt(0.0, rc1)
                rim_grad.setColorAt(0.2 + 0.6 * shift, rc2)
                rim_grad.setColorAt(1.0, rc3)
                sp_p.setBrush(Qt.BrushStyle.NoBrush)
                sp_p.setPen(QPen(QBrush(rim_grad), 1.35))
                sp_p.drawPath(body_p)
                sp_p.end()
                cache[key] = pm
            p.drawPixmap(0, 0, pm)
            return

        # 1) Soft drop shadow + state-matched lively outer glow (including collapsed pill ambient glow)
        p.setPen(Qt.PenStyle.NoPen)
        tuck_k = max(0.0, 1.0 - min(1.0, self._progress / 0.35))
        if tuck_k > 0.01 and not self.paused:
            breathe = 0.5 + 0.5 * math.sin(self.phase * 1.25)
            hov_boost = 1.0 + 0.35 * self._hover_k
            shift = 0.5 + 0.5 * math.sin(self.phase * 0.9)

            # Wide soft radial ambient aura around the collapsed pure-black capsule
            aura_rx = rect.width() * 0.82 + 16.0
            aura_ry = rect.height() * 2.1 + 11.0
            p.save()
            p.translate(rect.center())
            p.scale(1.0, aura_ry / max(1.0, aura_rx))
            aura = QRadialGradient(QPointF(0.0, 0.0), aura_rx)
            ac1 = QColor(c1)
            ac2 = QColor(c2)
            ac1.setAlpha(min(255, int((78 + 46 * breathe) * tuck_k * hov_boost)))
            ac2.setAlpha(min(255, int((34 + 24 * breathe) * tuck_k * hov_boost)))
            aura.setColorAt(0.0, ac1)
            aura.setColorAt(0.55, ac2)
            aura.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.setBrush(aura)
            p.drawEllipse(QPointF(0.0, 0.0), aura_rx, aura_rx)
            p.restore()

            # Concentric travelling neon underglow layers hugging the collapsed capsule
            for g_px, base_a in ((9.5, 26), (6.0, 52), (3.2, 92)):
                gr = rect.adjusted(-g_px, -g_px * 0.78, g_px, g_px * 0.92)
                grad = QLinearGradient(gr.left(), gr.top(), gr.right(), gr.bottom())
                alpha = min(255, int(base_a * (0.76 + 0.24 * breathe) * tuck_k * hov_boost))
                g1, g2, g3 = QColor(c1), QColor(c2), QColor(c3)
                g1.setAlpha(alpha); g2.setAlpha(alpha); g3.setAlpha(alpha)
                grad.setColorAt(0.0, g1)
                grad.setColorAt(0.2 + 0.6 * shift, g2)
                grad.setColorAt(1.0, g3)
                gp = QPainterPath()
                gp.addRoundedRect(gr, rad + g_px, rad + g_px)
                p.fillPath(gp, grad)

        if self._progress > 0.05:
            # a few faint, growing layers fade out evenly instead of one hard grey slab
            for i in range(4):
                sp = QPainterPath()
                g = 1.5 * (i + 1)
                sp.addRoundedRect(rect.adjusted(-g, -g + 2, g, g + 3), rad + g, rad + g)
                p.fillPath(sp, QColor(0, 0, 0, int((26 - 5 * i) * self._progress)))

            if active or self.state == "error":
                glow_rect = rect.adjusted(-7, -7, 7, 7)
                grad = QLinearGradient(glow_rect.left(), glow_rect.top(),
                                       glow_rect.right(), glow_rect.bottom())
                shift = 0.5 + 0.5 * math.sin(self.phase)
                a = int((96 if self.state in ("alarm", "error") else 84) * self._progress)
                g1, g2, g3 = QColor(c1), QColor(c2), QColor(c3)
                g1.setAlpha(a); g2.setAlpha(a); g3.setAlpha(a)
                grad.setColorAt(0.0, g1)
                grad.setColorAt(0.2 + 0.6 * shift, g2)
                grad.setColorAt(1.0, g3)
                gp = QPainterPath()
                gp.addRoundedRect(glow_rect, rad + 6, rad + 6)
                p.fillPath(gp, grad)

        # 2) Pure black pill body
        path = ds.squircle(rect, rad) if rect.height() > 20 else QPainterPath()
        if rect.height() <= 20:
            path.addRoundedRect(rect, rad, rad)
        base_dark = QColor(getattr(config, "PILL_COLOR", "#000000"))
        base_dark.setAlpha(255)
        p.fillPath(path, base_dark)

        p.save()
        p.setClipPath(path)

        # Subtle radial ambient light strictly around the orb when expanded & active (keeps body pure #000000)
        if active and rect.height() > 20:
            orb_glow_r = max(90.0, rect.height() * 0.85)
            orb_glow = QRadialGradient(QPointF(rect.left() + 38.0, rect.top() + 35.0), orb_glow_r)
            og1 = QColor(c1); og1.setAlpha(10)
            og2 = QColor(c2); og2.setAlpha(0)
            orb_glow.setColorAt(0.0, og1)
            orb_glow.setColorAt(1.0, og2)
            p.fillRect(rect, orb_glow)

        # Brand signature: voiceprint contours rippling out from the orb (breathe with her voice)
        if rect.height() > 40 and self._progress > 0.3:
            in_assist = self._pill_view == "assistant"
            origin = QPointF(44.0, 41.0) if in_assist else QPointF(rect.width() * 0.08, rect.height() * 0.3)
            energy = 0.0
            if self.state in ("listening", "speaking"):
                energy = min(1.0, 2.5 * max(self._wave_levels or [0.0]))
            elif self.state in ACTIVE:
                energy = 0.25
            qw, qh = int(rect.width()) // 4 * 4 + 4, int(rect.height()) // 4 * 4 + 4
            vp = ds.voiceprint(qw, qh, QColor(c1), origin, self.phase, energy)
            p.setOpacity(self._progress)
            p.drawPixmap(QPointF(rect.left(), rect.top()), vp)
            p.setOpacity(1.0)

        # Crisp top edge glass rim kiss (ultra-subtle so body stays pure #000000)
        if rect.height() > 20:
            sheen_h = min(14.0, rect.height() * 0.2)
            sheen = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.top() + sheen_h)
            sheen.setColorAt(0.0, QColor(255, 255, 255, 8))
            sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillRect(QRectF(rect.left(), rect.top(), rect.width(), sheen_h), sheen)
        p.restore()

        ps = self._press_s.x
        if abs(ps - 1.0) > 0.0005 and rect.height() > 20:
            p.translate(rect.center())
            p.scale(ps, ps)
            p.translate(-rect.center())

        # 3) Rim: a hairline always; smooth cursor-tracked spotlight on hover; travelling halo while busy
        if rect.height() > 20:
            p.setPen(QPen(QColor(255, 255, 255, 30), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
            if self._hover_k > 0.01 and self._spot_pos.x() >= 0:
                spot = QRadialGradient(self._spot_pos, 105.0)
                sp_hi = QColor(c1).lighter(135)
                sp_hi.setAlpha(int(160 * self._hover_k))
                spot.setColorAt(0.0, sp_hi)
                spot.setColorAt(0.55, QColor(255, 255, 255, int(56 * self._hover_k)))
                spot.setColorAt(1.0, QColor(255, 255, 255, 0))
                p.setPen(QPen(QBrush(spot), 1.4))
                p.drawPath(path)
            top_hl = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.top() + 18)
            top_hl.setColorAt(0, QColor(255, 255, 255, 40))
            top_hl.setColorAt(1, QColor(255, 255, 255, 0))
            p.save()
            p.setClipRect(QRectF(rect.left(), rect.top(), rect.width(), 18))
            p.setPen(QPen(QBrush(top_hl), 1.0))
            p.drawPath(path)
            p.restore()
            if (active or self.state == "error") and self._progress > 0.15:
                ds.halo(p, path, rect, (c1, c2, c3), self.phase, min(1.0, self._progress))
        elif (active or self.state == "error") and self._progress > 0.15:
            ring = QConicalGradient(rect.center(), -math.degrees(self.phase * 1.5))
            r1, r2, r3 = QColor(c1), QColor(c2), QColor(c3)
            r1.setAlpha(235); r2.setAlpha(230); r3.setAlpha(230)
            ring.setColorAt(0.00, r1)
            ring.setColorAt(0.33, r2)
            ring.setColorAt(0.66, r3)
            ring.setColorAt(1.00, r1)
            p.setPen(QPen(ring, 1.5))
            p.drawPath(path)
        else:
            # Collapsed pill luminous glow rim (travelling gradient highlight around pure-black capsule)
            breathe = 0.5 + 0.5 * math.sin(self.phase * 1.25)
            rim_grad = QLinearGradient(rect.left(), rect.top(), rect.right(), rect.bottom())
            rim_a = min(255, int((168 + 62 * breathe) * (1.0 + 0.15 * self._hover_k)))
            rc1, rc2, rc3 = QColor(c1), QColor(c2).lighter(125), QColor(c3)
            rc1.setAlpha(rim_a if not self.paused else 75)
            rc2.setAlpha(min(255, int(rim_a * 1.1)) if not self.paused else 75)
            rc3.setAlpha(rim_a if not self.paused else 75)
            shift = 0.5 + 0.5 * math.sin(self.phase * 0.9)
            rim_grad.setColorAt(0.0, rc1)
            rim_grad.setColorAt(0.2 + 0.6 * shift, rc2)
            rim_grad.setColorAt(1.0, rc3)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QBrush(rim_grad), 1.35))
            p.drawPath(path)

        # 4) Content (clipped to squircle shell so morphing between view sizes never bleeds past corners)
        content_alpha = ds.ease_out_cubic(max(0.0, min(1.0, (self._progress - 0.28) / 0.72)))
        if self._painted_view != self._pill_view:
            if self._painted_view is not None:
                self._view_t0 = time.monotonic()
            self._painted_view = self._pill_view
        vt = ds.ease_out_cubic((time.monotonic() - self._view_t0) / 0.24)
        self._dock_alpha = content_alpha
        if content_alpha > 0.015:
            p.setClipPath(path)
            p.setOpacity(content_alpha * (0.30 + 0.70 * vt))
            if vt < 1.0:
                p.translate(0, 5.0 * (1.0 - vt))
            self._hit_view_btns = []
            self._hit_timer_cancel = None
            self._hit_timer_pause = None
            self._hit_cmd_btn = None
            self._hit_pin_btn = None
            self._hit_hub_btn = None
            self._media_btns = []
            self._focus_btns = []
            self._vitals_btns = []
            self._inbox_btns = []
            self._rec_btns = []
            self._memo_btns = []
            self._hit_memo_btn = None
            self._hit_dnd_btn = None
            self._hit_more_views = None
            self._smart_btns = []
            self._notif_btns = []
            views = self._available_views()
            switcher_h = int(ds.DOCK_H) if views else 0
            cmd_h = 34 if self._cmd_bar_open else 0
            switcher_y = rect.bottom() - ds.DOCK_H - cmd_h
            self._accent_c1 = QColor(c1)
            if self._cmd_bar_open:
                self._cmd_input.setGeometry(
                    int(rect.left() + 16), int(rect.bottom() - 32), int(rect.width() - 32), 26
                )

            if self._peek_mode:
                self._draw_orb(p, rect.left() + 24.0, rect.center().y(), 11.5, active)
                tag, msg = self._peek_summary()
                ds.pill_button(p, QRectF(rect.left() + 44.0, rect.center().y() - 9.0, 62.0, 18.0), tag, kind="soft", accent=QColor(c1))
                ds.text(p, QRectF(rect.left() + 114.0, rect.top(), rect.width() - 128.0, rect.height()), msg, "caption", ds.INK["1"])
                p.setOpacity(1.0)
                return

            if self._pill_view == "timer" and self._timer_info is not None:
                self._paint_timer(p, rect, QColor(c1))
                if views:
                    self._draw_switcher_bar(p, rect, views, switcher_y)
                p.setOpacity(1.0)
                return

            if self._pill_view == "media" and self._media_info is not None:
                self._paint_media(p, rect, QColor(c1), rad)
                if views:
                    self._draw_switcher_bar(p, rect, views, switcher_y)
                p.setOpacity(1.0)
                return

            if self._pill_view == "focus":
                self._paint_focus(p, rect, QColor(c1))
                if views:
                    self._draw_switcher_bar(p, rect, views, switcher_y)
                p.setOpacity(1.0)
                return

            if self._pill_view == "builder" and self._builder is not None:
                self._paint_builder(p, rect)
                if views:
                    self._draw_switcher_bar(p, rect, views, switcher_y)
                p.setOpacity(1.0)
                return

            if self._pill_view == "memo" and self._memo_info is not None:
                self._paint_memo(p, rect, QColor(c1))
                if views:
                    self._draw_switcher_bar(p, rect, views, switcher_y)
                p.setOpacity(1.0)
                return

            if self._pill_view == "meeting" and self._rec_info is not None:
                self._paint_meeting(p, rect)
                if views:
                    self._draw_switcher_bar(p, rect, views, switcher_y)
                p.setOpacity(1.0)
                return

            if self._pill_view == "news" and self._news_info is not None:
                self._paint_news(p, rect)
                if views:
                    self._draw_switcher_bar(p, rect, views, switcher_y)
                p.setOpacity(1.0)
                return

            if self._pill_view == "inbox" and self._inbox_info is not None:
                self._paint_inbox(p, rect)
                if views:
                    self._draw_switcher_bar(p, rect, views, switcher_y)
                p.setOpacity(1.0)
                return

            if self._pill_view == "vitals" and self._vitals_info is not None:
                self._paint_vitals(p, rect, QColor(c1))
                if views:
                    self._draw_switcher_bar(p, rect, views, switcher_y)
                p.setOpacity(1.0)
                return

            if self._pill_view in ("clip", "shelf", "reader", "lens", "money", "power", "predict", "sound", "net"):
                self._paint_smart_widget(p, rect, QColor(c1))
                if views:
                    self._draw_switcher_bar(p, rect, views, switcher_y)
                p.setOpacity(1.0)
                return

            if self._notice_active():
                self._paint_notice(p, rect, QColor(c1))
                if views:
                    self._draw_switcher_bar(p, rect, views, switcher_y)
                p.setOpacity(1.0)
                return

            top_cy = rect.top() + 41.0
            drew_avatar = False
            if getattr(config, "AVATAR_MODE", "both") in ("pill", "both"):
                try:
                    import avatar
                    rms = sum(self._wave_levels) / max(1, len(self._wave_levels))
                    drew_avatar = avatar.draw_avatar_portrait(
                        p, rect.left() + 44.0, top_cy, 30.4, self.state, self.phase, rms=rms
                    )
                except Exception:
                    drew_avatar = False
            if not drew_avatar:
                self._draw_orb(p, rect.left() + 44.0, top_cy, 30.4, active)
            self._hit_orb = QRectF(rect.left() + 14.0, top_cy - 30.0, 60.0, 60.0)

            meta = self._meta_line()
            q_items = list(reversed(self._draft_queue[-4:])) if (self._show_drawer and self._draft_queue) else []
            drawer = self._drawer_lines() if (self._show_drawer and self._recent_tasks) else []
            q_h = (len(q_items) * 26 + 22) if q_items else 0
            drawer_h = q_h + ((len(drawer) * 26 + 16) if drawer else 0)
            meta_h = 24 if meta else 0

            # Primary status / transcript text
            p.setPen(QColor(248, 250, 252))
            p.setFont(self._font)
            right_pad = 54 if self.state in ("listening", "speaking") else 42
            clip_h = 34 if (self._clip_offer or self._draft_offer or self._notif_offer) else 0
            body_h = max(54.0, rect.height() - 26.0 - meta_h - clip_h - drawer_h - switcher_h - cmd_h)
            tr = QRectF(rect.left() + 90, rect.top() + 14,
                        rect.width() - 90 - right_pad, body_h)
            align = Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
            if not meta and not clip_h and not drawer:
                # nothing below the message: centre it on the avatar
                th = QFontMetrics(self._font).boundingRect(QRect(0, 0, int(tr.width()), 2000),
                                                           Qt.TextFlag.TextWordWrap, self.text).height()
                if th < tr.height():
                    tr = QRectF(tr.left(), max(rect.top() + 12.0, top_cy - th / 2.0 - 1.0), tr.width(), th + 4)
            if self._idle_glance(meta, clip_h, drawer, q_items):
                self._paint_idle_glance(p, rect, top_cy, QColor(c1))
            else:
                p.save()
                p.setClipRect(tr)
                if self._scroll_y > 0:
                    p.translate(0.0, -self._scroll_y)
                p.drawText(tr, align | Qt.TextFlag.TextWordWrap, self.text)
                p.restore()

            # Opt-in Smart Clipboard pill chips OR Auto-Draft action buttons OR Reply Copy/Replay chips
            y_cursor = tr.bottom() + 4
            self._clip_btns = []
            self._draft_btns = []
            self._reply_btns = []
            if self._draft_offer:
                p.setFont(self._meta_font)
                fm_c = QFontMetrics(self._meta_font)
                cx = rect.left() + 20
                for key, lbl, iname in (
                    ("send", "Send message", ""),
                    ("copy", "Copy Drafted Response", ""),
                    ("regen", "", "refresh"),
                    ("dismiss", "", "close"),
                ):
                    bw = (fm_c.horizontalAdvance(lbl) + 16) if lbl else 26
                    br = QRectF(cx, y_cursor, bw, 25)
                    cp = QPainterPath()
                    cp.addRoundedRect(br, 12, 12)
                    hov = (self._hover_chip == key)
                    if key == "send":
                        bg = QColor(16, 185, 129, 225 if hov else 175)
                        border = QColor(110, 231, 183, 180)
                    elif key == "copy":
                        bg = QColor(56, 189, 248, 95 if hov else 52)
                        border = QColor(125, 211, 252, 145)
                    elif key == "regen":
                        bg = QColor(168, 85, 247, 130 if hov else 68)
                        border = QColor(216, 180, 254, 165)
                    else:
                        bg = QColor(255, 255, 255, 42 if hov else 22)
                        border = QColor(255, 255, 255, 50)
                    p.fillPath(cp, bg)
                    p.setPen(QPen(border, 1.0))
                    p.drawPath(cp)
                    if iname:
                        _draw_icon_text(p, br, iname, "", QColor(255, 255, 255), 13)
                    else:
                        p.setPen(QColor(255, 255, 255))
                        p.drawText(br, Qt.AlignmentFlag.AlignCenter, lbl)
                    self._draft_btns.append((br, key, lbl or key))
                    cx += bw + 6
                y_cursor += 30
            elif self.state == "done" and len(self.text.strip()) >= 8:
                p.setFont(self._meta_font)
                fm_c = QFontMetrics(self._meta_font)
                cx = rect.left() + 90
                for key, lbl, iname in (("copy_reply", "Copy", "copy"), ("replay_reply", "Replay", "speak")):
                    bw = fm_c.horizontalAdvance(lbl) + 26
                    br = QRectF(cx, y_cursor, bw, 22)
                    cp = QPainterPath()
                    cp.addRoundedRect(br, 10, 10)
                    hov = (self._hover_chip == key)
                    p.fillPath(cp, QColor(255, 255, 255, 40 if hov else 20))
                    p.setPen(QPen(QColor(255, 255, 255, 68 if hov else 38), 1.0))
                    p.drawPath(cp)
                    _draw_icon_text(p, br, iname, lbl, QColor(241, 245, 249), 11, 4.0)
                    self._reply_btns.append((br, key, lbl))
                    cx += bw + 7
                y_cursor += 28
            elif self._clip_offer:
                p.setFont(self._meta_font)
                fm_c = QFontMetrics(self._meta_font)
                cx = rect.left() + 90
                clip_specs = {
                    "url": (("open_url", "Open Link", ""), ("summarize", "Summarize", ""), ("save_kb", "Remember", ""), ("dismiss", "", "close")),
                    "code": (("explain", "Explain Fix", ""), ("read_aloud", "Read Aloud", ""), ("save_kb", "Remember", ""), ("dismiss", "", "close")),
                    "money": (("convert_money", "Convert", ""), ("read_aloud", "Read Aloud", ""), ("save_kb", "Remember", ""), ("dismiss", "", "close")),
                    "title": (("explain", "What is this?", ""), ("read_aloud", "Read Aloud", ""), ("save_kb", "Remember", ""), ("dismiss", "", "close")),
                }.get(self._clip_kind, (("explain", "Explain", ""), ("read_aloud", "Read Aloud", ""), ("save_kb", "Remember", ""), ("dismiss", "", "close")))
                for key, lbl, iname in clip_specs:
                    bw = (fm_c.horizontalAdvance(lbl) + 18) if lbl else 26
                    br = QRectF(cx, y_cursor, bw, 24)
                    cp = QPainterPath()
                    cp.addRoundedRect(br, 11, 11)
                    hov = (self._hover_chip == key)
                    if key == "save_kb":
                        bg = QColor(99, 102, 241, 110 if hov else 68)
                        border = QColor(165, 180, 252, 130 if hov else 95)
                    elif key == "read_aloud":
                        bg = QColor(56, 189, 248, 80 if hov else 44)
                        border = QColor(125, 211, 252, 140 if hov else 95)
                    else:
                        bg = QColor(255, 255, 255, 44 if hov else 24)
                        border = QColor(255, 255, 255, 72 if hov else 42)
                    p.fillPath(cp, bg)
                    p.setPen(QPen(border, 1.0))
                    p.drawPath(cp)
                    if iname:
                        _draw_icon_text(p, br, iname, "", QColor(241, 245, 249), 12)
                    else:
                        p.setPen(QColor(241, 245, 249))
                        p.drawText(br, Qt.AlignmentFlag.AlignCenter, lbl)
                    self._clip_btns.append((br, key, lbl or key))
                    cx += bw + 7
                y_cursor += 30
            elif self._notif_offer:
                p.setFont(self._meta_font)
                fm_c = QFontMetrics(self._meta_font)
                cx = rect.left() + 90
                n_btns = [("open_link", "Open Link", "open")] if self._notif_offer.get("url") else []
                n_btns += [("read", "Read", "speak"), ("mute_1h", "Mute 1h", "bell_off"), ("dismiss", "", "close")]
                for key, lbl, iname in n_btns:
                    bw = (fm_c.horizontalAdvance(lbl) + 28) if lbl else 24
                    br = QRectF(cx, y_cursor, bw, 24)
                    cp = QPainterPath()
                    cp.addRoundedRect(br, 11, 11)
                    hov = (self._hover_chip == f"notif:{key}")
                    hi = key in ("open_link", "read")
                    bg = QColor(56, 189, 248, 85 if hov else 45) if hi else QColor(255, 255, 255, 44 if hov else 22)
                    p.fillPath(cp, bg)
                    p.setPen(QPen(QColor(125, 211, 252, 130) if hi else QColor(255, 255, 255, 50), 1.0))
                    p.drawPath(cp)
                    _draw_icon_text(p, br, iname, lbl, QColor(248, 250, 252), 11, 3.0)
                    self._notif_btns.append((br, key, lbl or key))
                    cx += bw + 6
                y_cursor += 30
            elif self.state == "done" and len(self.text.strip()) >= 8:
                p.setFont(self._meta_font)
                fm_c = QFontMetrics(self._meta_font)
                cx = rect.left() + 90
                for key, lbl, iname in (("copy_reply", "Copy", "copy"), ("replay_reply", "Replay", "speak")):
                    bw = fm_c.horizontalAdvance(lbl) + 26
                    br = QRectF(cx, y_cursor, bw, 22)
                    cp = QPainterPath()
                    cp.addRoundedRect(br, 10, 10)
                    hov = (self._hover_chip == key)
                    p.fillPath(cp, QColor(255, 255, 255, 40 if hov else 20))
                    p.setPen(QPen(QColor(255, 255, 255, 68 if hov else 38), 1.0))
                    p.drawPath(cp)
                    _draw_icon_text(p, br, iname, lbl, QColor(241, 245, 249), 11, 4.0)
                    self._reply_btns.append((br, key, lbl))
                    cx += bw + 7
                y_cursor += 28

            # Live task badge ("2 tasks running · 4s ▸" or "Worked for 3s ▸")
            can_stop = self._can_stop()
            if meta or can_stop:
                p.setFont(self._meta_font)
                fm_m = QFontMetrics(self._meta_font)
                badge_w = (fm_m.horizontalAdvance(meta) + 16) if meta else -8      # no badge: Stop sits where it would be
                badge_r = QRectF(rect.left() + 90, y_cursor, badge_w, 20)
                bp = QPainterPath()
                bp.addRoundedRect(badge_r, 10, 10)
                badge_bg = (
                    QColor(56, 189, 248, 34) if self._running_tasks
                    else (QColor(251, 191, 36, 44) if self._draft_queue else QColor(255, 255, 255, 18))
                )
                if meta:
                    p.fillPath(bp, badge_bg)
                    p.setPen(
                        QColor(125, 211, 252) if self._running_tasks
                        else (QColor(253, 224, 71) if self._draft_queue else QColor(148, 163, 184))
                    )
                    p.drawText(badge_r, Qt.AlignmentFlag.AlignCenter, meta)
                self._hit_stop_all = None
                if can_stop:
                    stop_r = QRectF(badge_r.right() + 8, badge_r.top(), fm_m.horizontalAdvance("Stop") + 30, 20)
                    self._draw_stop(p, stop_r, self._hover_stop == "all", "Stop")
                    self._hit_stop_all = stop_r
                y_cursor = badge_r.bottom() + 6
            else:
                self._hit_stop_all = None

            # Needs Attention queued urgent messages
            self._hit_draft_rows = []
            if q_items:
                p.setPen(QPen(QColor(251, 191, 36, 48), 1.0))
                p.drawLine(int(rect.left() + 20), int(y_cursor), int(rect.right() - 20), int(y_cursor))
                y_cursor += 5
                p.setFont(self._meta_font)
                p.setPen(QColor(253, 224, 71, 210))
                p.drawText(QRectF(rect.left() + 24, y_cursor, rect.width() - 48, 14),
                           Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "NEEDS ATTENTION")
                y_cursor += 16
                p.setFont(self._row_font)
                fm_r = QFontMetrics(self._row_font)
                now_ts = time.time()
                active_id = self._draft_offer.get("id") if self._draft_offer else None
                for item in q_items:
                    row_r = QRectF(rect.left() + 18, y_cursor, rect.width() - 36, 24)
                    is_sel = (item.get("id") == active_id)
                    is_hov = (item.get("id") == self._hover_draft_id)
                    if is_sel or is_hov:
                        rp = QPainterPath()
                        rp.addRoundedRect(row_r, 7, 7)
                        p.fillPath(rp, QColor(251, 191, 36, 42 if is_sel else 24))
                    p.setPen(QColor(251, 191, 36) if is_sel else QColor(245, 158, 11))
                    p.drawText(QRectF(rect.left() + 24, y_cursor, 14, 24),
                               Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "●" if is_sel else "!")
                    who = (item.get("recipient") or "Sender").strip()
                    snip = " ".join((item.get("draft") or "").split())
                    label = f"{who} · {snip}"
                    p.setPen(QColor(248, 250, 252) if is_sel else QColor(226, 232, 240))
                    max_lw = int(rect.width() - 42 - 48)
                    elided = fm_r.elidedText(label, Qt.TextElideMode.ElideRight, max_lw)
                    p.drawText(QRectF(rect.left() + 40, y_cursor, max_lw, 24),
                               Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
                    age = _fmt_sec(max(1.0, now_ts - float(item.get("ts", now_ts))))
                    p.setPen(QColor(148, 163, 184))
                    p.drawText(QRectF(rect.right() - 54, y_cursor, 34, 24),
                               Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, age)
                    self._hit_draft_rows.append((row_r, item))
                    y_cursor += 26

            # Expandable task drawer
            if drawer:
                p.setPen(QPen(QColor(255, 255, 255, 24), 1.0))
                p.drawLine(int(rect.left() + 20), int(y_cursor), int(rect.right() - 20), int(y_cursor))
                y_cursor += 8
                p.setFont(self._row_font)
                fm_r = QFontMetrics(self._row_font)
                self._hit_stop_rows = []
                for mark, mcol, label, dur, tid in drawer:
                    p.setPen(QColor(mcol))
                    p.drawText(QRectF(rect.left() + 24, y_cursor, 16, 22),
                               Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, mark)
                    p.setPen(QColor(226, 232, 240))
                    max_lw = int(rect.width() - 42 - 52 - (28 if tid is not None else 0))
                    elided = fm_r.elidedText(label, Qt.TextElideMode.ElideRight, max_lw)
                    p.drawText(QRectF(rect.left() + 42, y_cursor, max_lw, 22),
                               Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
                    p.setPen(QColor(148, 163, 184))
                    dur_right = rect.right() - 18 - (28 if tid is not None else 0)
                    p.drawText(QRectF(dur_right - 34, y_cursor, 34, 22),
                               Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, dur)
                    if tid is not None:
                        sr = QRectF(rect.right() - 18 - 20, y_cursor + 1, 20, 20)
                        self._draw_stop(p, sr, self._hover_stop == tid)
                        self._hit_stop_rows.append((sr, tid))
                        p.setFont(self._row_font)
                    y_cursor += 26
            else:
                self._hit_stop_rows = []

            if views:
                self._draw_switcher_bar(p, rect, views, switcher_y)

            # Right control: live wave bars when listening or speaking, otherwise sleek chevron tuck button
            if self.state in ("listening", "speaking"):
                self._draw_wave_bars(p, rect.right() - 44, top_cy)
            else:
                bx = rect.right() - 24
                if self._hover_tuck:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(255, 255, 255, 28))
                    p.drawEllipse(QPointF(bx, top_cy), 12, 12)
                c_btn = QColor(248, 250, 252, 230 if self._hover_tuck else 135)
                p.setPen(QPen(c_btn, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                # Upward chevron "^" to tuck back into top edge
                p.drawLine(QPointF(bx - 4.5, top_cy + 2), QPointF(bx, top_cy - 2.5))
                p.drawLine(QPointF(bx, top_cy - 2.5), QPointF(bx + 4.5, top_cy + 2))

            p.setOpacity(1.0)

    def _builder_q_h(self) -> int:
        b = self._builder or {}
        q = b.get("note") if b.get("done") else b.get("question")
        if not q:
            return 0
        fm = QFontMetrics(self._font)
        br = fm.boundingRect(QRect(0, 0, MAX_W - 40, 400), Qt.TextFlag.TextWordWrap, q)
        return min(3 * fm.lineSpacing(), br.height()) + 10

    def _paint_builder(self, p: QPainter, rect: QRectF):
        """Automation builder: the question being asked, then About / Trigger / Then / Save."""
        b = self._builder or {}
        x0, right = rect.left() + 20.0, rect.right() - 18.0
        saved = bool(b.get("saved"))
        accent = QColor(52, 211, 153) if saved else QColor(56, 189, 248)
        _draw_icon_text(p, QRectF(x0 - 2, rect.top() + 10, 16, 16), "check" if saved else "bolt", "", accent, 13)
        p.setFont(self._meta_font)
        p.setPen(QColor(148, 163, 184))
        p.drawText(QRectF(x0 + 18, rect.top() + 10, right - x0 - 18, 16),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, (b.get("title") or "New automation").upper())
        y = rect.top() + 34.0
        q = b.get("note") if b.get("done") else b.get("question")
        qh = self._builder_q_h()
        if q:
            p.setFont(self._font)
            p.setPen(QColor(248, 250, 252) if not b.get("done") else QColor(203, 213, 225))
            p.drawText(QRectF(x0, y, right - x0, qh - 6),
                       Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, q)
            y += qh
        bold = QFont(self._row_font)
        bold.setWeight(QFont.Weight.DemiBold)
        fmr = QFontMetrics(self._row_font)
        steps = b.get("steps") or []
        for i, stp in enumerate(steps):
            state = stp.get("state")
            cy = y + 13.0
            if i < len(steps) - 1:              # connector line to the next step
                lc = QColor(52, 211, 153, 150) if state == "done" else QColor(255, 255, 255, 34)
                p.setPen(QPen(lc, 1.5))
                p.drawLine(QPointF(x0 + 8, cy + 9), QPointF(x0 + 8, cy + 21))
            if state == "done":
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(52, 211, 153, 230))
                p.drawEllipse(QPointF(x0 + 8, cy), 8.0, 8.0)
                p.setBrush(Qt.BrushStyle.NoBrush)
                _draw_icon_text(p, QRectF(x0, cy - 8, 16, 16), "check", "", QColor(11, 14, 24), 11)
            elif state == "current":
                pulse = 0.5 + 0.5 * math.sin(self.phase * 3.0)
                halo = QColor(accent)
                halo.setAlpha(int(40 + 50 * pulse))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(halo)
                p.drawEllipse(QPointF(x0 + 8, cy), 11.0, 11.0)
                p.setBrush(QColor(accent))
                p.drawEllipse(QPointF(x0 + 8, cy), 8.0, 8.0)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setFont(bold)
                p.setPen(QColor(11, 14, 24))
                p.drawText(QRectF(x0, cy - 8, 16, 16), Qt.AlignmentFlag.AlignCenter, str(i + 1))
            else:
                p.setPen(QPen(QColor(255, 255, 255, 70), 1.2))
                p.drawEllipse(QPointF(x0 + 8, cy), 7.5, 7.5)
                p.setFont(self._row_font)
                p.setPen(QColor(100, 116, 139))
                p.drawText(QRectF(x0, cy - 8, 16, 16), Qt.AlignmentFlag.AlignCenter, str(i + 1))
            p.setFont(bold)
            p.setPen(QColor(248, 250, 252) if state != "todo" else QColor(100, 116, 139))
            p.drawText(QRectF(x0 + 24, y, 58, 26), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       stp.get("label", ""))
            val = stp.get("value") or ("Listening…" if state == "current" else "")
            p.setFont(self._row_font)
            p.setPen(QColor(203, 213, 225) if stp.get("value") else QColor(125, 211, 252) if state == "current"
                     else QColor(100, 116, 139))
            vw = right - (x0 + 84)
            p.drawText(QRectF(x0 + 84, y, vw, 26), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       fmr.elidedText(val, Qt.TextElideMode.ElideRight, int(vw)))
            y += 30.0

    def _paint_inbox(self, p: QPainter, rect: QRectF):
        """Inbox view: category counts, then the emails that matter, the one being read lit up."""
        ii = self._inbox_info or {}
        reading = bool(ii.get("reading"))
        x0, right = rect.left() + 20.0, rect.right() - 18.0
        # header
        p.setFont(self._meta_font)
        head = (ii.get("title") or f"Inbox · {int(ii.get('total', 0))} unread").upper()
        hx = x0
        if reading:
            pulse = 0.55 + 0.45 * math.sin(self.phase * 3.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(52, 211, 153, int(120 + 135 * pulse)))
            p.drawEllipse(QPointF(hx + 3.5, rect.top() + 25.0), 3.5, 3.5)
            p.setBrush(Qt.BrushStyle.NoBrush)
            hx += 13.0
        p.setPen(QColor(148, 163, 184))
        p.drawText(QRectF(hx, rect.top() + 10, right - hx - 100, 16),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, head)
        ar = QRectF(right - 92, rect.top() + 8, 92, 20)
        ap = QPainterPath()
        ap.addRoundedRect(ar, 10, 10)
        hov = (self._hover_view == "inbox:hub")
        p.fillPath(ap, QColor(56, 189, 248, 85 if hov else 40))
        _draw_icon_text(p, ar, "mail_open", "Open Inbox", QColor(248, 250, 252), 12, 4.0)
        self._inbox_btns.append((ar, "hub", None))

        # category chips
        fm = QFontMetrics(self._meta_font)
        cx, cy = x0, rect.top() + 34.0
        counts = ii.get("counts") or {}
        for cat in _MAIL_CATS:
            n = int(counts.get(cat, 0))
            if not n:
                continue
            lbl = f"{n} {_MAIL_LABELS[cat]}"
            bw = fm.horizontalAdvance(lbl) + 24.0
            if cx + bw > right:
                break
            col = QColor(_MAIL_COLORS[cat])
            cr = QRectF(cx, cy, bw, 18)
            cp = QPainterPath()
            cp.addRoundedRect(cr, 9, 9)
            bg = QColor(col)
            bg.setAlpha(40)
            p.fillPath(cp, bg)
            bd = QColor(col)
            bd.setAlpha(110)
            p.setPen(QPen(bd, 1.0))
            p.drawPath(cp)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawEllipse(QPointF(cr.left() + 9.5, cr.center().y()), 3.0, 3.0)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QColor(226, 232, 240))
            p.drawText(QRectF(cr.left() + 16, cr.top(), bw - 18, cr.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, lbl)
            cx += bw + 6.0

        # rows
        mails = ii.get("mails") or []
        y = rect.top() + 60.0
        if not mails:
            p.setFont(self._font)
            p.setPen(QColor(203, 213, 225))
            p.drawText(QRectF(x0, y, right - x0, 24), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       "Nothing needs you right now")
            return
        bold = QFont(self._row_font)
        bold.setWeight(QFont.Weight.DemiBold)
        fmb, fmr = QFontMetrics(bold), QFontMetrics(self._row_font)
        cur = ii.get("current")
        for m in mails:
            col = QColor(_MAIL_COLORS.get(m.get("cat"), "#94a3b8"))
            rr = QRectF(x0 - 8, y, right - x0 + 14, 24)
            is_cur = cur is not None and m.get("uid") == cur
            hov = (self._hover_view == f"inbox:{m.get('uid')}")
            if is_cur or hov:
                rp = QPainterPath()
                rp.addRoundedRect(rr, 8, 8)
                if is_cur:
                    g = QColor(col)
                    g.setAlpha(int(48 + (18 * math.sin(self.phase * 3.0) if reading else 0)))
                    p.fillPath(rp, g)
                    bd = QColor(col)
                    bd.setAlpha(150)
                    p.setPen(QPen(bd, 1.0))
                    p.drawPath(rp)
                else:
                    p.fillPath(rp, QColor(255, 255, 255, 20))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawRoundedRect(QRectF(x0 - 2, y + 7, 3.5, 10), 1.75, 1.75)
            p.setBrush(Qt.BrushStyle.NoBrush)
            tw = 30.0
            sx = x0 + 9.0
            sender_w = min(118.0, fmb.horizontalAdvance(m.get("from") or "") + 2.0)
            p.setFont(bold)
            p.setPen(QColor(248, 250, 252) if (is_cur or not reading) else QColor(203, 213, 225))
            p.drawText(QRectF(sx, y, sender_w, 24), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       fmb.elidedText(m.get("from") or "", Qt.TextElideMode.ElideRight, int(sender_w)))
            subj_x = sx + sender_w + 8.0
            subj_w = max(10.0, right - tw - subj_x - 4.0)
            p.setFont(self._row_font)
            p.setPen(QColor(203, 213, 225) if is_cur else QColor(148, 163, 184))
            p.drawText(QRectF(subj_x, y, subj_w, 24), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       fmr.elidedText(m.get("subject") or "", Qt.TextElideMode.ElideRight, int(subj_w)))
            tr = QRectF(right - tw, y, tw, 24)
            if is_cur and reading:
                _draw_icon_text(p, tr, "speak", "", QColor(248, 250, 252), 13)
            else:
                p.setPen(QColor(100, 116, 139))
                p.drawText(tr, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, m.get("when") or "")
            self._inbox_btns.append((rr, f"{m.get('uid')}", m.get("url")))
            y += 26.0

    _SPK_COL = {"You": QColor(56, 189, 248), "Them": QColor(242, 184, 75), "Room": QColor(52, 211, 153)}

    def _rec_button(self, p: QPainter, r: QRectF, key: str, ico: str, label: str, tone: str = ""):
        kind = {"danger": "danger", "primary": "primary"}.get(tone, "soft")
        ds.pill_button(p, r, label, hover=(self._hover_view == f"rec:{key}"), kind=kind,
                       draw_icon=self._ico(ico, 13) if ico else None)
        self._rec_btns.append((r, key))

    def _rec_icon(self, p: QPainter, r: QRectF, key: str, ico: str, kind: str = "ghost"):
        ds.icon_button(p, r, self._ico(ico, 15), hover=(self._hover_view == f"rec:{key}"), kind=kind)
        self._rec_btns.append((r, key))

    def _sample_wave(self):
        """Every ~70 ms while recording, take your and their loudness for the scrolling waveform."""
        ri = self._rec_info or {}
        if ri.get("state") != "recording":
            if self._wave_hist and ri.get("state") != "recording":
                self._wave_hist, self._wave_marks, self._wave_n, self._marks_seen = [], [], 0, 0
            return
        t = time.monotonic()
        if t - self._wave_last < 0.07:
            return
        self._wave_last = t
        if ri.get("paused"):
            return
        try:
            import meetings
            you, them = meetings.levels()
        except Exception:
            you, them = 0.0, 0.0
        self._wave_hist.append((you, them))
        self._wave_n += 1
        if len(self._wave_hist) > 160:
            del self._wave_hist[:len(self._wave_hist) - 160]
        marks = int(ri.get("marks") or 0)
        if marks > self._marks_seen:
            self._wave_marks.append(self._wave_n)
            self._mark_flash_t0 = t
        self._marks_seen = marks

    def _draw_wave(self, p: QPainter, r: QRectF, paused: bool, in_person: bool, hist_src=None, you_color=None):
        """Conversation waveform: you rise above the line, they fall below it. Newest on the right,
        older bars fade out to the left; starred moments drop a marker onto the line."""
        you_c, them_c = QColor(56, 189, 248), QColor(242, 184, 75)
        if in_person:
            you_c = QColor(52, 211, 153)
        bar_w, gap = 3.0, 2.0
        n = int(r.width() // (bar_w + gap))
        hist = (self._wave_hist if hist_src is None else hist_src)[-n:]
        if you_color is not None:
            you_c = QColor(you_color)
        mid = r.center().y()
        p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
        p.drawLine(QPointF(r.left(), mid), QPointF(r.right(), mid))
        p.setPen(Qt.PenStyle.NoPen)
        half = r.height() / 2 - 1
        x = r.right() - len(hist) * (bar_w + gap)
        for i, (you, them) in enumerate(hist):
            age = (len(hist) - i) / max(1, n)
            a = int((120 if paused else 255) * (1.0 - 0.7 * age))
            hy = max(1.5, half * you)
            c = QColor(you_c)
            c.setAlpha(a)
            p.setBrush(c)
            if in_person:      # one room mic: a mirrored waveform using the full height
                p.drawRoundedRect(QRectF(x, mid - hy, bar_w, 2 * hy), 1.5, 1.5)
            else:
                p.drawRoundedRect(QRectF(x, mid - hy, bar_w, hy), 1.5, 1.5)
            if not in_person:
                ht = max(1.5, half * them)
                c = QColor(them_c)
                c.setAlpha(a)
                p.setBrush(c)
                p.drawRoundedRect(QRectF(x, mid, bar_w, ht), 1.5, 1.5)
            x += bar_w + gap
        # starred moments
        first = self._wave_n - len(hist) + 1
        for m in (self._wave_marks if hist_src is None else []):
            if m < first:
                continue
            mx = r.right() - (self._wave_n - m + 1) * (bar_w + gap) + bar_w / 2
            fresh = max(0.0, 1.0 - (time.monotonic() - self._mark_flash_t0) / 0.6) if m == self._wave_marks[-1] else 0.0
            p.setPen(QPen(QColor(255, 255, 255, 120), 1.0, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(mx, r.top()), QPointF(mx, r.bottom()))
            _draw_icon_text(p, QRectF(mx - 7 - 3 * fresh, r.top() - 9 - 3 * fresh, 14 + 6 * fresh, 14 + 6 * fresh),
                            "star", "", QColor(255, 226, 140), int(12 + 5 * fresh))
            p.setPen(Qt.PenStyle.NoPen)

    def _paint_meeting(self, p: QPainter, rect: QRectF):
        """Meeting notes: an offer, the live recording (waveform + captions), progress, or ready."""
        ri = self._rec_info or {}
        st = ri.get("state")
        x0, right = rect.left() + ds.PAD_X, rect.right() - ds.PAD_X
        top = rect.top() + ds.PAD_Y
        title = ri.get("title") or "Meeting"
        pulse = 0.5 + 0.5 * math.sin(self.phase * 3.0)
        if st == "recording":
            paused = bool(ri.get("paused"))
            in_person = ri.get("mode") == "in_person"
            # header: rec dot + clock, what's happening, the meeting title
            dot_c = ds.WARN if paused else ds.DANGER
            if not paused:
                g = QColor(dot_c)
                g.setAlpha(int(90 * pulse))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(g)
                p.drawEllipse(QPointF(x0 + 6, top + 13), 6 + 4 * pulse, 6 + 4 * pulse)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(dot_c)
            p.drawEllipse(QPointF(x0 + 6, top + 13), 5.5, 5.5)
            el = int(time.time() - ri.get("started", time.time()))
            clock = f"{el // 3600}:{el % 3600 // 60:02d}:{el % 60:02d}" if el >= 3600 else f"{el // 60:02d}:{el % 60:02d}"
            cw = ds.text_w(clock, "numeral_sm") + 6
            ds.text(p, QRectF(x0 + 20, top, cw + 4, 26), clock, "numeral_sm", ds.INK["1"], elide=False)
            hx = x0 + 20 + cw + 10
            what = ("Paused" if paused else "Taking notes") + ("  ·  In person" if in_person else "  ·  Call")
            ds.text(p, QRectF(hx, top - 1, right - hx, 14), what, "eyebrow", QColor(dot_c) if paused else ds.INK["3"])
            ds.text(p, QRectF(hx, top + 12, right - hx, 16), title, "caption", ds.INK["2"])
            # the waveform
            wr = QRectF(x0, top + 36, right - x0, 36)
            self._draw_wave(p, wr, paused, in_person)
            # live captions: newest line brightest
            y = wr.bottom() + 10
            lines = ri.get("lines") or []
            if not lines:
                ds.text(p, QRectF(x0, y, right - x0, 18), "Live captions appear here every few seconds…", "caption", ds.INK["3"])
            shown = lines[-2:]
            for i, ln in enumerate(shown):
                newest = i == len(shown) - 1
                spk = ln.get("speaker") or ""
                col = QColor(self._SPK_COL.get(spk, QColor(196, 181, 253)))
                if not newest:
                    col.setAlpha(150)
                sw = ds.text_w(spk, "label") + 8
                ds.text(p, QRectF(x0, y, sw, 19), spk, "label", col, elide=False)
                tw = right - x0 - sw
                txt = ln.get("text") or ""
                fm = QFontMetricsF(ds.font("label"))
                if fm.horizontalAdvance(txt) > tw:        # the newest words matter most
                    txt = fm.elidedText(txt, Qt.TextElideMode.ElideLeft, tw)
                ds.text(p, QRectF(x0 + sw, y, tw, 19), txt, "label", ds.INK["1"] if newest else ds.INK["3"], elide=False)
                y += 20
            # controls
            by = rect.top() + 196 - ds.PAD_Y - 32
            n_marks = int(ri.get("marks") or 0)
            self._rec_button(p, QRectF(x0, by, 108, 32), "mark", "star", f"Mark{f' · {n_marks}' if n_marks else ''}")
            self._rec_icon(p, QRectF(x0 + 114, by, 32, 32), "pause", "play" if paused else "pause", "soft")
            self._rec_icon(p, QRectF(x0 + 152, by, 32, 32), "open", "edit", "soft")
            self._rec_button(p, QRectF(right - 164, by, 164, 32), "stop", "stop", "Stop & enhance", "danger")
            return

        if st == "offer":
            ds.eyebrow(p, x0, top, right - x0, "Meeting notes", dot=ds.DANGER, pulse=pulse)
            msg = ri.get("message") or f"Take notes for {title}?"
            ds.text(p, QRectF(x0, top + 20, right - x0, 22), msg, "title")
            ds.text(p, QRectF(x0, top + 42, right - x0, 16), "Everything stays on this computer.", "caption", ds.INK["3"])
            by = rect.top() + 128 - ds.PAD_Y - 32
            self._rec_button(p, QRectF(x0, by, 132, 32), "start", "record", "Take notes", "primary")
            self._rec_button(p, QRectF(x0 + 140, by, 112, 32), "start_in_person", "meeting", "In person")
            self._rec_button(p, QRectF(right - 92, by, 92, 32), "dismiss", "", "Not now")
        elif st == "processing":
            prog = max(0.0, min(1.0, float(ri.get("progress") or 0)))
            ds.eyebrow(p, x0, top, right - x0 - 50, "Writing your notes", dot=QColor(self._accent()), pulse=pulse)
            ds.text(p, QRectF(right - 60, top - 2, 60, 18), f"{int(prog * 100)}%", "label", ds.INK["2"],
                    align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            ds.text(p, QRectF(x0, top + 20, right - x0, 22), title, "title")
            bar = QRectF(x0, top + 54, right - x0, 8)
            ds.scrubber(p, bar, prog, QColor(self._accent()))
            # shimmer travelling along the filled part
            sx = bar.left() + (bar.width() * prog) * ((time.monotonic() * 0.6) % 1.0)
            sh = QRadialGradient(QPointF(sx, bar.center().y()), 18)
            sh.setColorAt(0, QColor(255, 255, 255, 90))
            sh.setColorAt(1, QColor(255, 255, 255, 0))
            p.fillRect(QRectF(sx - 18, bar.top() - 4, 36, bar.height() + 8), sh)
            ds.text(p, QRectF(x0, top + 68, right - x0, 16), ri.get("stage") or "Working…", "caption", ds.INK["3"])
        elif st == "ready":
            ds.eyebrow(p, x0, top, right - x0, "Notes ready", dot=ds.GOOD)
            ds.text(p, QRectF(x0, top + 20, right - x0, 22), title, "title")
            summ = ri.get("summary") or ""
            if summ:
                ds.text(p, QRectF(x0, top + 44, right - x0, 16), summ, "caption", ds.INK["2"])
            by = rect.top() + 132 - ds.PAD_Y - 32
            self._rec_button(p, QRectF(x0, by, 140, 32), "open", "note", "Open notes", "primary")
            self._rec_button(p, QRectF(right - 84, by, 84, 32), "dismiss", "", "Close")

    # ---- notifications ------------------------------------------------------
    _APP_BADGES = {   # brand colour + glyph for apps that don't ship an icon we can find
        "whatsapp": ("#25D366", "chat"), "telegram": ("#2AABEE", "send"), "gmail": ("#EA4335", "mail"),
        "mail": ("#3B82F6", "mail"), "thunderbird": ("#0A84FF", "mail"), "slack": ("#611F69", "chat"),
        "discord": ("#5865F2", "chat"), "signal": ("#3A76F0", "chat"), "calendar": ("#4285F4", "calendar"),
        "teams": ("#5B5FC7", "chat"), "zoom": ("#2D8CFF", "video"), "linkedin": ("#0A66C2", "chat"),
        "instagram": ("#E1306C", "chat"), "x": ("#111111", "chat"), "twitter": ("#1D9BF0", "chat"),
        "opay": ("#1DCF9F", "wallet"), "kuda": ("#40196D", "wallet"), "providus": ("#F0A30A", "wallet"),
        "wema": ("#8C1D82", "wallet"), "grey": ("#1F1F1F", "wallet"), "raenest": ("#3E5BF6", "wallet"),
        "gtbank": ("#DD4F05", "wallet"), "access": ("#F28C0F", "wallet"), "zenith": ("#E30613", "wallet"),
        "uba": ("#D42E12", "wallet"), "first bank": ("#003B65", "wallet"), "moniepoint": ("#0357EE", "wallet"),
        "palmpay": ("#6B2BD9", "wallet"), "subscriptions": ("#818CF8", "calendar"),
    }

    def _accent(self) -> QColor:
        return QColor(getattr(self, "_accent_c1", QColor(56, 189, 248)))

    def _notice_active(self) -> bool:
        return bool(self._notif_offer) and not self._draft_offer and not self._clip_offer \
            and self._pill_view == "assistant"

    def _pop_notice(self):
        """After you act on a notification, bring forward the next one (if it's still recent)."""
        while self._notif_queue:
            nxt = self._notif_queue.pop(0)
            if time.time() - float(nxt.get("t") or 0) < 120:
                self._notif_t0 = time.monotonic()
                self.tuck_timer.stop()
                if not self._hovered and not self._pinned_view:
                    self.tuck_timer.start(8000)
                return nxt
        return None

    def _notice_lines(self, w: float) -> list[str]:
        d = self._notif_offer or {}
        body = " ".join((d.get("body") or d.get("summary") or "").split())
        sender = (d.get("sender") or "").strip()
        if sender and body.lower().startswith(sender.lower() + ":"):
            body = body[len(sender) + 1:].strip()
        fm = QFontMetricsF(ds.font("body"))
        words, lines, cur = body.split(), [], ""
        for wd in words:
            t = (cur + " " + wd).strip()
            if fm.horizontalAdvance(t) <= w or not cur:
                cur = t
            else:
                lines.append(cur)
                cur = wd
                if len(lines) == 2:
                    break
        if cur and len(lines) < 2:
            lines.append(cur)
        if len(lines) == 2 and fm.horizontalAdvance(" ".join(words)) > fm.horizontalAdvance(" ".join(lines)) + 2:
            lines[1] = fm.elidedText(lines[1] + " …", Qt.TextElideMode.ElideRight, w)
        return lines

    def _notice_body_h(self) -> int:
        n = len(self._notice_lines(MAX_W - 2 * ds.PAD_X - 52)) or 1
        stack = 0
        return int(ds.PAD_Y + 18 + 12 + max(44, 22 + n * 19) + 14 + 32 + stack + ds.PAD_Y)

    def _app_badge(self, app: str, size: int) -> QPixmap:
        key = (app.lower(), size)
        pm = self._badge_cache.get(key)
        if pm is not None:
            return pm
        name = app.lower().strip()
        pm = None
        for cand in (name, name.replace(" ", "-"), name.replace(" ", ""), name.split()[0] if name else ""):
            if cand and QIcon.hasThemeIcon(cand):
                pm = QIcon.fromTheme(cand).pixmap(size * 2, size * 2)
                break
        if pm is None or pm.isNull():
            col, glyph = next((v for k, v in self._APP_BADGES.items() if k in name), (None, None))
            pm = QPixmap(size * 2, size * 2)
            pm.fill(Qt.GlobalColor.transparent)
            q = QPainter(pm)
            q.setRenderHint(QPainter.RenderHint.Antialiasing)
            base = QColor(col) if col else ds.seed_colors(name or "app")[0]
            g = QLinearGradient(0, 0, 0, size * 2)
            g.setColorAt(0, base.lighter(115))
            g.setColorAt(1, base)
            q.setPen(Qt.PenStyle.NoPen)
            q.setBrush(QBrush(g))
            q.drawRoundedRect(QRectF(0, 0, size * 2, size * 2), size * 0.55, size * 0.55)
            if glyph:
                _draw_icon_text(q, QRectF(size * 0.45, size * 0.45, size * 1.1, size * 1.1), glyph, "", QColor(255, 255, 255), int(size * 1.1))
            else:
                f = QFont(ds.family())
                f.setPixelSize(int(size * 1.1))
                f.setWeight(QFont.Weight.Bold)
                q.setFont(f)
                q.setPen(QColor(255, 255, 255))
                q.drawText(QRectF(0, 0, size * 2, size * 2), Qt.AlignmentFlag.AlignCenter, (app[:1] or "•").upper())
            q.end()
        self._badge_cache[key] = pm
        return pm

    def _paint_notice(self, p: QPainter, rect: QRectF, accent: QColor):
        """A notification as a card: who it's from, what it says, and what you can do about it."""
        d = self._notif_offer or {}
        self._notif_btns = []
        t = time.monotonic() - self._notif_t0
        e = ds.ease_out_cubic(t / 0.42)
        pop = _ease_out_back(min(1.0, t / 0.42))
        p.save()
        p.translate(0, -10.0 * (1.0 - e))
        p.setOpacity(p.opacity() * (0.2 + 0.8 * e))
        x0, right = rect.left() + ds.PAD_X, rect.right() - ds.PAD_X
        top = rect.top() + ds.PAD_Y
        urgency = (d.get("urgency") or "normal").lower()
        urgent = urgency not in ("normal", "low", "")
        app = (d.get("app") or d.get("platform") or "Notification").strip()
        # Subtle hover highlight when pointing anywhere on the notification card body to open its source app
        body_hov = (self._hover_chip == "notif:open_source")
        card_body_r = QRectF(x0 - 6, top - 4, (right - x0) + 12, max(52.0, (rect.top() + self._notice_body_h() - ds.PAD_Y - 38) - top + 6))
        if body_hov:
            p.setPen(QPen(QColor(255, 255, 255, 28), 1.0))
            p.setBrush(QColor(255, 255, 255, 11))
            p.drawRoundedRect(card_body_r, 11, 11)
        # top row: app badge · app name · time ...... urgency · ×
        bs = 18
        badge = self._app_badge(app, bs)
        sc = 0.6 + 0.4 * pop
        br = QRectF(x0 + bs / 2 * (1 - sc), top + bs / 2 * (1 - sc), bs * sc, bs * sc)
        p.drawPixmap(br, badge, QRectF(badge.rect()))
        age = int(time.time() - float(d.get("t") or time.time()))
        when = "now" if age < 60 else f"{age // 60}m ago"
        if self._notif_queue:
            when += f"  ·  +{len(self._notif_queue)} more"
        hdr_lbl = f"{app}  ·  {when}" + ("  ·  Click to open ↗" if body_hov else "")
        ds.text(p, QRectF(x0 + bs + 8, top, 280, bs), hdr_lbl, "eyebrow", ds.INK["2"] if body_hov else ds.INK["3"])
        cr = QRectF(right - 26, top - 4, 26, 26)
        ds.icon_button(p, cr, self._ico("close", 12), hover=(self._hover_chip == "notif:dismiss"), kind="ghost")
        self._notif_btns.append((cr, "dismiss", "dismiss"))
        if urgent:
            hot = urgency in ("urgent", "critical", "very_urgent", "very urgent", "high")
            lbl = "Urgent" if hot else "Important"
            lw = ds.text_w(lbl, "eyebrow") + 16
            ur = QRectF(cr.left() - 8 - lw, top - 1, lw, 20)
            p.setPen(Qt.PenStyle.NoPen)
            c = QColor(ds.DANGER if hot else ds.WARN)
            c.setAlpha(60)
            p.setBrush(c)
            p.drawRoundedRect(ur, 10, 10)
            ds.text(p, ur, lbl, "eyebrow", QColor(255, 196, 206) if hot else QColor(255, 226, 160), align=Qt.AlignmentFlag.AlignCenter, elide=False)
        # sender avatar + name + message
        y = top + bs + 12
        sender = (d.get("sender") or d.get("summary") or app).strip()
        av = QRectF(x0, y + 2, 40, 40)
        ca, cb = ds.seed_colors(sender)
        g = QLinearGradient(av.topLeft(), av.bottomRight())
        g.setColorAt(0, ca)
        g.setColorAt(1, cb)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(g))
        p.drawEllipse(av)
        initials = "".join(w[:1] for w in sender.replace("~", "").split()[:2]).upper() or "•"
        ds.text(p, av, initials, "label", QColor(255, 255, 255), align=Qt.AlignmentFlag.AlignCenter, elide=False)
        tx = av.right() + 12
        tw = right - tx
        ds.text(p, QRectF(tx, y, tw, 21), sender, "title")
        ly = y + 22
        for ln in self._notice_lines(tw):
            ds.text(p, QRectF(tx, ly, tw, 19), ln, "body", ds.INK["2"], elide=False)
            ly += 19
        # actions
        by = rect.top() + self._notice_body_h() - ds.PAD_Y - 32
        x = tx
        acts = [("read", "Read aloud", "speak", "accent")]
        if d.get("kind") == "money":              # a bank alert: nothing to reply to
            acts = [("money", "Open Money", "wallet", "accent"), ("read", "Read aloud", "speak", "soft")]
        if d.get("url"):
            acts.append(("open_link", "Open link", "open", "soft"))
        for key, lbl, ic, kind in acts:
            w = ds.text_w(lbl, "label") + 14 + 6 + 28
            r = QRectF(x, by, w, 32)
            ds.pill_button(p, r, lbl, hover=(self._hover_chip == f"notif:{key}"), kind=kind, accent=accent,
                           draw_icon=self._ico(ic, 13))
            self._notif_btns.append((r, key, lbl))
            x += w + 8
        mr = QRectF(right - 32, by, 32, 32)
        ds.icon_button(p, mr, self._ico("bell_off", 14), hover=(self._hover_chip == "notif:mute_1h"), kind="ghost")
        self._notif_btns.append((mr, "mute_1h", "Mute 1h"))
        if self._hover_chip == "notif:mute_1h":
            ds.text(p, QRectF(mr.left() - 90, by, 84, 32), "Mute for 1 hour", "caption", ds.INK["2"],
                    align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, elide=False)
        # Clicking anywhere on the notification card body (outside specific buttons above) opens the source app/URL
        self._notif_btns.append((card_body_r, "open_source", "Open source"))
        p.restore()
        # how long until it tucks away (paused while you hover)
        if self.tuck_timer.isActive() and not self._hovered:
            left = max(0.0, self.tuck_timer.remainingTime() / 8000.0)
            ly = rect.bottom() - (ds.DOCK_H if self._available_views() else 0) - 1
            lw = (rect.width() - 2 * ds.PAD_X) * left
            c = QColor(accent)
            c.setAlpha(150)
            p.setPen(QPen(c, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(rect.left() + ds.PAD_X, ly), QPointF(rect.left() + ds.PAD_X + lw, ly))

    def _focus_choices(self, mins: float | None) -> list[tuple]:
        """(key, icon, label, seconds, timer name, kind). A session that would run into your next
        meeting becomes 'Focus till meeting', ending two minutes before it starts."""
        out = []
        if mins is not None and 7 <= mins - 2 < 25:
            out.append(("pomo25", "play", f"Focus till meeting", int(mins - 2) * 60, "Focus", "accent"))
        elif mins is None or mins >= 27:
            out.append(("pomo25", "play", "Focus 25m", 1500, "Focus", "accent"))
        if mins is None or mins >= 52:
            out.append(("deep50", "focus", "Deep 50m", 3000, "Deep focus", "soft"))
        out.append(("break5", "coffee", "Break 5m", 300, "Break", "soft"))
        return out

    def _paint_focus(self, p: QPainter, rect: QRectF, accent: QColor):
        """Your next hour at a glance: what's coming, where it lands, and a one-tap way to use the gap."""
        self._focus_btns = []
        x0, right = rect.left() + ds.PAD_X, rect.right() - ds.PAD_X
        top = rect.top() + ds.PAD_Y
        mt = self._meeting_info
        mins = float(mt.get("minutes", 0)) if mt else None
        pulse = 0.5 + 0.5 * math.sin(self.phase * 3.0)
        # header
        now_s = time.strftime("%H:%M")
        ds.text(p, QRectF(right - 60, top - 2, 60, 16), now_s, "caption", ds.INK["3"],
                align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if mt:
            soon = mins <= 5
            when = "starting now" if mins <= 0 else f"in {int(mins)} min"
            ds.eyebrow(p, x0, top, right - x0 - 70, f"Next meeting · {when}",
                       dot=ds.WARN if soon else ds.GOOD, pulse=pulse if soon else 0.0)
            title = mt.get("title") or "Meeting"
        else:
            ds.eyebrow(p, x0, top, right - x0 - 70, "Up next", dot=QColor(accent))
            title = "Clear for the next hour"
        has_url = bool(mt and mt.get("url"))
        notes_w = 96.0 if has_url else 0.0
        join_w = 72.0 if has_url else 0.0
        reserve_r = (join_w + notes_w + 14) if has_url else 0.0
        ds.text(p, QRectF(x0, top + 18, right - x0 - reserve_r, 24), title, "title")
        if has_url:
            nr = QRectF(right - notes_w, top + 15, notes_w, 30)
            ds.pill_button(p, nr, "+ Notes", hover=(self._hover_view == "focus:join_rec"), kind="soft",
                           accent=accent, draw_icon=self._ico("record", 13))
            self._focus_btns.append((nr, "join_rec", mt["url"]))
            jr = QRectF(nr.left() - 6 - join_w, top + 15, join_w, 30)
            ds.pill_button(p, jr, "Join", hover=(self._hover_view == "focus:join"), kind="accent",
                           accent=ds.GOOD, draw_icon=self._ico("video", 13))
            self._focus_btns.append((jr, "join", mt["url"]))
        # timeline of the next hour
        tl = QRectF(x0, top + 54, right - x0, 6)
        span = 60.0

        def tx(m):
            return tl.left() + tl.width() * max(0.0, min(1.0, m / span))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ds.SURFACE["track"])
        p.drawRoundedRect(tl, 3, 3)
        choices = self._focus_choices(mins)
        hov = next((c for c in choices if self._hover_view == f"focus:{c[0]}"), None)
        if hov:                                   # preview the session you're about to start
            c = QColor(accent)
            c.setAlpha(150)
            p.setBrush(c)
            p.drawRoundedRect(QRectF(tl.left(), tl.top(), max(6.0, tx(hov[3] / 60) - tl.left()), tl.height()), 3, 3)
        if mt:                                    # the meeting: a block whose end we don't know, so it fades
            mx = tx(max(0.0, mins))
            g = QLinearGradient(mx, 0, min(tl.right(), mx + tl.width() * 0.5), 0)
            mc = QColor(ds.WARN if mins <= 5 else ds.GOOD)
            g.setColorAt(0, mc)
            c2 = QColor(mc)
            c2.setAlpha(0)
            g.setColorAt(1, c2)
            path = QPainterPath()
            path.addRoundedRect(QRectF(mx, tl.top() - 3, tl.right() - mx, tl.height() + 6), 4.5, 4.5)
            p.fillPath(path, QBrush(g))
            p.setBrush(mc)
            p.drawRoundedRect(QRectF(mx - 1.5, tl.top() - 5, 3, tl.height() + 10), 1.5, 1.5)
        # now marker
        p.setBrush(ds.INK["1"])
        p.drawEllipse(QPointF(tl.left() + 1, tl.center().y()), 4.5, 4.5)
        for m, lbl in ((0, "now"), (15, "+15"), (30, "+30"), (45, "+45"), (60, "1h")):
            x = tx(m)
            if 0 < m < 60:
                p.setBrush(QColor(255, 255, 255, 40))
                p.drawRect(QRectF(x - 0.5, tl.top() + 1, 1, tl.height() - 2))
            al = Qt.AlignmentFlag.AlignLeft if m == 0 else Qt.AlignmentFlag.AlignRight if m == 60 else Qt.AlignmentFlag.AlignHCenter
            lr = QRectF(x - (0 if m == 0 else 40 if m == 60 else 20), tl.bottom() + 4, 40, 14)
            ds.text(p, lr, lbl, "caption", ds.INK["2"] if m == 0 else ds.INK["4"], align=al | Qt.AlignmentFlag.AlignVCenter, elide=False)
        # actions
        by = top + 88
        x = x0
        for key, ico, lbl, secs, name, kind in choices:
            w = ds.text_w(lbl, "label") + 14 + 6 + 28
            r = QRectF(x, by, w, 32)
            ds.pill_button(p, r, lbl, hover=(self._hover_view == f"focus:{key}"), kind=kind, accent=accent,
                           draw_icon=self._ico(ico, 13))
            self._focus_btns.append((r, key, (secs, name)))
            x += w + 8
        if hov:
            end = time.strftime("%H:%M", time.localtime(time.time() + hov[3]))
            ds.text(p, QRectF(x, by, right - x, 32), f"until {end}", "caption", ds.INK["3"],
                    align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    _MEM_COLS = (QColor(167, 139, 250), QColor(56, 189, 248), QColor(244, 114, 182))

    @staticmethod
    def _app_name(n: str) -> str:
        n = (n or "").replace("-bin", "").replace("_", " ").replace("-", " ").strip()
        fixed = {"brave": "Brave", "python": "Python", "gnome shell": "GNOME", "code": "VS Code", "firefox": "Firefox",
                 "chrome": "Chrome", "spotify": "Spotify", "slack": "Slack", "telegram desktop": "Telegram"}
        return fixed.get(n.lower(), n.title()[:16])

    def _paint_vitals(self, p: QPainter, rect: QRectF, accent: QColor):
        """How the computer is doing: a health word, CPU with its last minute, and what's using memory."""
        self._vitals_btns = []
        vi = self._vitals_info or {}
        cpu = float(vi.get("cpu", 0.0))
        used, total = float(vi.get("mem_used", 0.0)), float(vi.get("mem_total", 15.0)) or 15.0
        mem_pct = float(vi.get("mem_pct", 100.0 * used / total))
        x0, right = rect.left() + ds.PAD_X, rect.right() - ds.PAD_X
        top = rect.top() + ds.PAD_Y
        # header: one word for how things are
        if cpu >= 90 or mem_pct >= 92:
            state, col = ("Memory is nearly full" if mem_pct >= 92 else "Working very hard"), ds.DANGER
        elif cpu >= 70 or mem_pct >= 80:
            state, col = ("Memory is getting tight" if mem_pct >= 80 else "Busy"), ds.WARN
        else:
            state, col = "Running smoothly", ds.GOOD
        ds.eyebrow(p, x0, top, 200, "System", dot=col)
        ds.text(p, QRectF(x0 + ds.text_w("SYSTEM", "eyebrow") + 30, top - 2, 220, 18), state, "caption", ds.INK["2"])
        ar = QRectF(right - 96, top - 6, 96, 26)
        ds.pill_button(p, ar, "Activity", hover=(self._hover_view == "vitals:hub"), kind="soft",
                       draw_icon=self._ico("open", 12))
        self._vitals_btns.append((ar, "hub"))
        # two tiles
        ty, th = top + 30, 92.0
        tw = (right - x0 - 10) / 2
        for i, key in enumerate(("cpu", "mem")):
            r = QRectF(x0 + i * (tw + 10), ty, tw, th)
            hov = self._hover_view == f"vitals:{key}"
            p.setPen(QPen(ds.SURFACE["hairline"], 1.0))
            p.setBrush(ds.SURFACE["raised_hover"] if hov else ds.SURFACE["raised"])
            p.drawRoundedRect(r, 14, 14)
            self._vitals_btns.append((r, key))
            ix, iw = r.left() + 12, r.width() - 24
            if key == "cpu":
                c = ds.DANGER if cpu >= 90 else ds.WARN if cpu >= 70 else QColor(56, 189, 248)
                ds.text(p, QRectF(ix, r.top() + 10, iw, 14), "CPU", "eyebrow", ds.INK["3"])
                busiest = self._app_name(vi.get("top", ""))
                if busiest:
                    ds.text(p, QRectF(ix + 34, r.top() + 9, iw - 34, 16), f"{busiest} busiest", "caption", ds.INK["3"],
                            align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                ds.text(p, QRectF(ix, r.top() + 26, iw, 30), f"{int(round(cpu))}%", "numeral_sm", ds.INK["1"], elide=False)
                # last minute as a soft area chart
                hist = self._cpu_hist[-24:]
                cr = QRectF(r.left() + 1, r.bottom() - 30, r.width() - 2, 26)
                if len(hist) >= 2:
                    stp = cr.width() / 23
                    peak = max(30.0, min(100.0, max(hist) * 1.25))      # scale to the last minute's peak
                    x_start = cr.right() - stp * (len(hist) - 1)
                    pts = [QPointF(x_start + k * stp, cr.bottom() - 2 - (cr.height() - 4) * min(1.0, max(0.0, v) / peak))
                           for k, v in enumerate(hist)]
                    line = QPainterPath(pts[0])
                    for k in range(1, len(pts)):           # smooth curve through the samples
                        a_, b_ = pts[k - 1], pts[k]
                        mx = (a_.x() + b_.x()) / 2
                        line.cubicTo(QPointF(mx, a_.y()), QPointF(mx, b_.y()), b_)
                    area = QPainterPath(line)
                    area.lineTo(pts[-1].x(), cr.bottom())
                    area.lineTo(pts[0].x(), cr.bottom())
                    area.closeSubpath()
                    g = QLinearGradient(0, cr.top(), 0, cr.bottom())
                    c1_, c2_ = QColor(c), QColor(c)
                    c1_.setAlpha(80)
                    c2_.setAlpha(0)
                    g.setColorAt(0, c1_)
                    g.setColorAt(1, c2_)
                    p.save()
                    p.setClipPath(ds.rounded(r, 14))
                    p.fillPath(area, QBrush(g))
                    p.restore()
                    p.setPen(QPen(c, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawPath(line)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(c)
                    p.drawEllipse(pts[-1], 2.6, 2.6)
            else:
                ds.text(p, QRectF(ix, r.top() + 10, iw, 14), "Memory", "eyebrow", ds.INK["3"])
                ds.text(p, QRectF(ix + 50, r.top() + 9, iw - 50, 16), f"{int(round(mem_pct))}% used", "caption", ds.INK["3"],
                        align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                num = f"{used:.1f}"
                nw = ds.text_w(num, "numeral_sm")
                ds.text(p, QRectF(ix, r.top() + 26, nw + 4, 30), num, "numeral_sm", ds.INK["1"], elide=False)
                ds.text(p, QRectF(ix + nw + 6, r.top() + 34, iw - nw, 18), f"of {total:.0f} GB", "caption", ds.INK["3"])
                # what's using it: a split bar with the biggest apps
                bar = QRectF(ix, r.top() + 62, iw, 6)
                p.save()
                p.setClipPath(ds.rounded(bar, 3))
                p.fillRect(bar, ds.SURFACE["track"])
                x = bar.left()
                apps = vi.get("top_mem") or []
                acc = 0.0
                for k, a_ in enumerate(apps):
                    w_ = bar.width() * min(1.0, a_.get("mb", 0) / 1024 / total)
                    p.fillRect(QRectF(x, bar.top(), max(0.0, w_ - 1.5), bar.height()), self._MEM_COLS[k % 3])
                    x += w_
                    acc += a_.get("mb", 0) / 1024
                rest = max(0.0, used - acc)
                warn = ds.DANGER if mem_pct >= 92 else ds.WARN if mem_pct >= 80 else QColor(255, 255, 255, 70)
                p.fillRect(QRectF(x, bar.top(), bar.width() * rest / total, bar.height()), warn)
                p.restore()
                # legend: the top two by name
                lx = ix
                for k, a_ in enumerate(apps[:3]):
                    lbl = f"{self._app_name(a_.get('name', '')).split()[0]} {a_.get('mb', 0) / 1024:.1f}G"
                    lw = ds.text_w(lbl, "caption")
                    if lx + 10 + lw > ix + iw - (24 if k < len(apps) - 1 else 0):
                        ds.text(p, QRectF(lx, bar.bottom() + 4, 30, 16), f"+{len(apps) - k}", "caption", ds.INK["3"], elide=False)
                        break
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(self._MEM_COLS[k % 3])
                    p.drawEllipse(QPointF(lx + 3, bar.bottom() + 12), 3, 3)
                    ds.text(p, QRectF(lx + 10, bar.bottom() + 4, lw + 2, 16), lbl, "caption", ds.INK["2"], elide=False)
                    lx += 10 + lw + 12

    def _idle_glance(self, meta="", clip_h=0, drawer=None, q_items=None) -> bool:
        return (self.state == "idle" and "Delilah" in self.text
                and (self.text.startswith("Say") or self.text.startswith("Hey Delilah"))
                and not meta and not clip_h and not drawer and not q_items)

    def _paint_idle_glance(self, p: QPainter, rect: QRectF, cy: float, accent: QColor):
        """At rest: a greeting, the date, the time, and a quiet sign she's listening for her name."""
        h = time.localtime().tm_hour
        greet = "Good morning" if 5 <= h < 12 else "Good afternoon" if h < 17 else "Good evening" if h < 22 else "Still up?"
        x = rect.left() + 90
        clock = time.strftime("%H:%M")
        cw = ds.text_w(clock, "numeral_sm") + 4
        cx = rect.right() - 22 - cw
        ds.text(p, QRectF(cx, cy - 22, cw, 26), clock, "numeral_sm", ds.INK["2"], elide=False)
        ds.text(p, QRectF(x, cy - 21, cx - x - 8, 22), greet, "title", ds.INK["1"])
        # second line: date · listening bars · "Hey Delilah"
        y = cy + 3
        date = time.strftime("%a ") + str(time.localtime().tm_mday) + time.strftime(" %b")
        dw = ds.text_w(date, "caption") + 2
        ds.text(p, QRectF(x, y, dw, 18), date, "caption", ds.INK["3"], elide=False)
        bx = x + dw + 10
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(4):                       # a slow, breathing "ears open" mark
            lv = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(self.phase * 2.2 + i * 0.9))
            bh = 3 + 7 * lv
            c = QColor(accent)
            c.setAlpha(int(110 + 120 * lv))
            p.setBrush(c)
            p.drawRoundedRect(QRectF(bx + i * 4.5, y + 9 - bh / 2, 2.5, bh), 1.25, 1.25)
        hx = bx + 4 * 4.5 + 6
        ds.text(p, QRectF(hx, y, rect.right() - 18 - hx, 18), "Hey Delilah", "caption", ds.INK["2"])

    # ---- voice memos ----------------------------------------------------------
    def _sample_memo(self):
        mi = self._memo_info or {}
        if mi.get("state") != "recording" or mi.get("paused"):
            return
        t = time.monotonic()
        if t - self._memo_last < 0.07:
            return
        self._memo_last = t
        try:
            import memos
            lv = memos.level()
        except Exception:
            lv = 0.0
        self._memo_hist.append((lv, 0.0))
        if len(self._memo_hist) > 160:
            del self._memo_hist[:len(self._memo_hist) - 160]

    def _memo_button(self, p: QPainter, r: QRectF, key: str, ico: str, label: str, kind: str = "soft"):
        hov = self._hover_view == f"memo:{key}"
        if label:
            ds.pill_button(p, r, label, hover=hov, kind=kind, draw_icon=self._ico(ico, 13) if ico else None)
        else:
            ds.icon_button(p, r, self._ico(ico, 15), hover=hov, kind=kind)
        self._memo_btns.append((r, key))

    def _paint_memo(self, p: QPainter, rect: QRectF, accent: QColor):
        """Voice memo: a live waveform and your words while recording, then where it was saved."""
        self._memo_btns = []
        mi = self._memo_info or {}
        st = mi.get("state")
        x0, right = rect.left() + ds.PAD_X, rect.right() - ds.PAD_X
        top = rect.top() + ds.PAD_Y
        pulse = 0.5 + 0.5 * math.sin(self.phase * 3.0)
        memo_c = QColor(255, 99, 132)            # the memo's colour: a warm record-button pink-red
        if st == "recording":
            paused = bool(mi.get("paused"))
            dot = ds.WARN if paused else memo_c
            if not paused:
                g = QColor(dot)
                g.setAlpha(int(90 * pulse))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(g)
                p.drawEllipse(QPointF(x0 + 6, top + 13), 6 + 4 * pulse, 6 + 4 * pulse)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(dot)
            p.drawEllipse(QPointF(x0 + 6, top + 13), 5.5, 5.5)
            el = int(float(mi.get("elapsed", 0)) if paused else time.time() - float(mi.get("started", time.time())))
            clock = self._fmt_clock(el)
            cw = ds.text_w(clock, "numeral_sm") + 6
            ds.text(p, QRectF(x0 + 20, top, cw + 4, 26), clock, "numeral_sm", ds.INK["1"], elide=False)
            hx = x0 + 20 + cw + 10
            ds.text(p, QRectF(hx, top - 1, right - hx, 14), "Paused" if paused else "Voice memo", "eyebrow",
                    QColor(dot) if paused else ds.INK["3"])
            ds.text(p, QRectF(hx, top + 12, right - hx, 16), "Saved to Music › memo with a transcript",
                    "caption", ds.INK["3"])
            wr = QRectF(x0, top + 38, right - x0, 34)
            self._draw_wave(p, wr, paused, True, hist_src=self._memo_hist, you_color=memo_c)
            # your words so far (newest on the right)
            live = (mi.get("live") or "").strip()
            fm = QFontMetricsF(ds.font("label"))
            ly = wr.bottom() + 10
            if live:
                txt = fm.elidedText(live, Qt.TextElideMode.ElideLeft, right - x0)
                ds.text(p, QRectF(x0, ly, right - x0, 19), txt, "label", ds.INK["1"], elide=False)
            else:
                ds.text(p, QRectF(x0, ly, right - x0, 19), "Start talking… your words appear here as you go.",
                        "caption", ds.INK["3"])
            by = rect.top() + 168 - ds.PAD_Y - 32
            self._memo_button(p, QRectF(x0, by, 104, 32), "discard", "trash", "Discard", "soft")
            self._memo_button(p, QRectF(x0 + 112, by, 32, 32), "pause", "play" if paused else "pause", "", "soft")
            self._memo_button(p, QRectF(right - 132, by, 132, 32), "stop", "check", "Save memo", "primary")
            return
        if st == "saving":
            ds.eyebrow(p, x0, top, right - x0, "Saving memo", dot=memo_c, pulse=pulse)
            ds.text(p, QRectF(x0, top + 20, right - x0, 22), mi.get("stage") or "Writing the transcript…", "title")
            bar = QRectF(x0, top + 54, right - x0, 6)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ds.SURFACE["track"])
            p.drawRoundedRect(bar, 3, 3)
            # indeterminate: a soft segment gliding back and forth
            ph = (math.sin(time.monotonic() * 2.2) + 1) / 2
            seg = QRectF(bar.left() + (bar.width() - 90) * ph, bar.top(), 90, bar.height())
            g = QLinearGradient(seg.left(), 0, seg.right(), 0)
            c0 = QColor(memo_c)
            c0.setAlpha(0)
            g.setColorAt(0, c0)
            g.setColorAt(0.5, memo_c)
            g.setColorAt(1, c0)
            p.setBrush(QBrush(g))
            p.drawRoundedRect(seg, 3, 3)
            return
        if st == "saved":
            ds.eyebrow(p, x0, top, right - x0 - 80, "Memo saved", dot=ds.GOOD)
            ds.text(p, QRectF(right - 80, top - 2, 80, 18), self._fmt_clock(int(mi.get("elapsed", 0))), "caption",
                    ds.INK["3"], align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            ds.text(p, QRectF(x0, top + 20, right - x0, 22), mi.get("title") or "Voice memo", "title")
            prev = " ".join((mi.get("preview") or "").split())
            if prev:
                fm = QFontMetricsF(ds.font("caption"))
                ds.text(p, QRectF(x0, top + 44, right - x0, 17),
                        "“" + fm.elidedText(prev, Qt.TextElideMode.ElideRight, right - x0 - 16) + "”",
                        "caption", ds.INK["2"], elide=False)
            ds.text(p, QRectF(x0, top + 62, right - x0, 16), f"Music › memo › {mi.get('title') or ''}", "caption",
                    ds.INK["4"])
            by = rect.top() + 146 - ds.PAD_Y - 32
            self._memo_button(p, QRectF(x0, by, 132, 32), "open", "folder", "Open folder", "primary")
            self._memo_button(p, QRectF(x0 + 140, by, 84, 32), "play", "play", "Play", "soft")
            self._memo_button(p, QRectF(right - 84, by, 84, 32), "dismiss", "", "Close", "soft")
            return
        # failed
        ds.eyebrow(p, x0, top, right - x0, "Memo not saved", dot=ds.DANGER)
        ds.text(p, QRectF(x0, top + 20, right - x0, 22), "Something went wrong while saving.", "title")
        ds.text(p, QRectF(x0, top + 44, right - x0, 16), "The recording was kept in Music › memo.", "caption", ds.INK["3"])
        by = rect.top() + 112 - ds.PAD_Y - 32
        self._memo_button(p, QRectF(right - 84, by, 84, 32), "dismiss", "", "Close", "soft")

    def _paint_news(self, p: QPainter, rect: QRectF):
        """News view: headline cards stacked like notifications. The newest pops in on top with a
        little overshoot; hovering the pill fans the stack out into a list."""
        ni = self._news_info or {}
        reading = bool(ni.get("reading"))
        x0, right = rect.left() + 16.0, rect.right() - 16.0
        now = time.monotonic()

        # header: what edition, and where she is when reading aloud
        top0 = rect.top() + ds.PAD_Y
        pulse = 0.5 + 0.5 * math.sin(self.phase * 3.0)
        title = ni.get("title") or "News"
        ds.eyebrow(p, x0, top0, right - x0 - 110, title, dot=ds.DANGER if reading else QColor(self._accent()),
                   pulse=pulse if reading else 0.0)
        if reading:
            cards = ni.get("cards") or []
            idx = next((k for k, c in enumerate(cards) if c.get("key") == ni.get("current")), None)
            tx_ = x0 + ds.text_w(title.upper(), "eyebrow") + 30
            if idx is not None and cards:
                ds.text(p, QRectF(tx_, top0 - 2, 140, 18), f"Reading  ·  {idx + 1} of {len(cards)}", "caption", ds.INK["3"])
        aw = 29 + ds.text_w("All news", "caption") + 12
        ar = QRectF(right - aw, top0 - 5, aw, 24)
        self._dark_chip(p, ar, "news", "All news", self._hover_view == "inbox:hub")
        self._inbox_btns.append((ar, "hub", "news"))

        stack = self._news_stack()[:self._news_fit()]
        top = rect.top() + 44.0
        if not stack:
            ds.text(p, QRectF(x0, top, right - x0, 28), ni.get("intro") or "Getting the headlines…", "body", ds.INK["2"])
            return

        # animation state: spread follows hover with dt-invariant exponential ease
        fdt = getattr(self, "_frame_dt", 0.016)
        k_sp = 1.0 - math.exp(-13.0 * fdt)
        k_pos = 1.0 - math.exp(-15.0 * fdt)
        tgt = 1.0 if (self._hovered and len(stack) > 1) else 0.0
        self._news_spread += (tgt - self._news_spread) * k_sp
        if abs(self._news_spread - tgt) < 0.004:
            self._news_spread = tgt
        sp = self._news_spread
        keys = {c["key"] for c in stack}
        for i, c in enumerate(stack):
            k = c["key"]
            if k not in self._news_born:
                self._news_born[k] = now if (reading and i == 0) else now - 5.0
                self._news_pos[k] = -1.0 if (reading and i == 0) else float(i)
            cur = self._news_pos.get(k, float(i))
            cur += (i - cur) * k_pos
            self._news_pos[k] = i if abs(i - cur) < 0.005 else cur
        for k in list(self._news_born):
            if k not in keys:
                self._news_born.pop(k, None)
                self._news_pos.pop(k, None)

        CH, RH, PK = self._NEWS_CARD_H, self._NEWS_ROW_H, self._NEWS_PEEK
        full_w = right - x0
        cur_key = ni.get("current")
        bold = QFont(self._font)
        bold.setWeight(QFont.Weight.DemiBold)
        fmb, fmm, fmr = QFontMetrics(bold), QFontMetrics(self._meta_font), QFontMetrics(self._row_font)

        def ease_back(t):                       # overshoot then settle
            c1 = 1.70158
            t -= 1.0
            return 1 + (c1 + 1) * t ** 3 + c1 * t ** 2

        for i in reversed(range(len(stack))):   # back to front
            c = stack[i]
            pos = self._news_pos.get(c["key"], float(i))
            depth = max(0.0, pos)
            age = now - self._news_born.get(c["key"], now - 5)
            pop = min(1.0, max(0.0, age / 0.45))
            e = ease_back(pop) if pop < 1 else 1.0
            # stacked geometry: cards behind peek out below, a little narrower and dimmer
            st_w = full_w - min(depth, 3.0) * 16.0
            st_y = top + min(depth, 3.0) * PK
            st_h = CH
            # fanned out: one row each
            sp_y = top + pos * (RH + 6.0)
            w = st_w + (full_w - st_w) * sp
            h = st_h + (RH - st_h) * sp
            y = st_y + (sp_y - st_y) * sp
            if pos < 0:                         # arriving: drop in from above
                y -= 14.0 * (1.0 - e)
            scale = 0.86 + 0.14 * e
            hidden = depth > 3.4 and sp < 0.05
            if hidden:
                continue
            alpha = (1.0 - min(depth, 3.0) * 0.24) * (1.0 - sp) + 1.0 * sp
            alpha *= min(1.0, 0.25 + pop * 2.2)
            cx = x0 + full_w / 2
            r = QRectF(cx - w * scale / 2, y + h * (1 - scale) / 2, w * scale, h * scale)
            p.save()
            p.setOpacity(max(0.0, min(1.0, alpha)))
            col = QColor(c.get("color") or "#94a3b8")
            path = QPainterPath()
            path.addRoundedRect(r, 14, 14)
            is_cur = c["key"] == cur_key
            hov = self._hover_view == f"inbox:n:{c['key']}"
            front = i == 0 or sp > 0.5
            d3 = min(depth, 3.0)
            # glass card: opaque enough that cards behind don't show through
            shade = 0 if front else int(8 * d3)
            p.fillPath(path, QColor(17 + shade, 23 + shade, 36 + shade, 252))
            p.fillPath(path, ds.SURFACE["raised_hover"] if hov else ds.SURFACE["raised"])
            if front:                               # the topic's colour washes in from the left
                wash = QLinearGradient(r.left(), 0, r.left() + r.width() * 0.6, 0)
                w0 = QColor(col)
                w0.setAlpha(60 if is_cur else 34)
                w1 = QColor(col)
                w1.setAlpha(0)
                wash.setColorAt(0, w0)
                wash.setColorAt(1, w1)
                p.fillPath(path, QBrush(wash))
            edge = QColor(col) if is_cur else QColor(255, 255, 255, 22 if front else 30)
            if is_cur:
                edge.setAlpha(int(150 + (80 * pulse if reading else 0)))
            p.setPen(QPen(edge, 1.2 if is_cur else 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
            show_text = sp > 0.35 or i == 0
            if show_text and r.height() > 30:
                tx = r.left() + 14
                tw = r.right() - 14 - tx
                # meta: ● TOPIC  source ................ when / speaking bars
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(col)
                p.drawEllipse(QPointF(tx + 3, r.top() + 16), 3, 3)
                lbl = (c.get("label") or "").upper()
                lw = ds.text_w(lbl, "eyebrow") + 2
                ds.text(p, QRectF(tx + 11, r.top() + 8, lw, 16), lbl, "eyebrow", col, elide=False)
                when = c.get("when") or ""
                ww = ds.text_w(when, "caption") + 4
                ds.text(p, QRectF(tx + 11 + lw + 6, r.top() + 7, max(10, tw - lw - ww - 30), 17),
                        c.get("source") or "", "caption", ds.INK["3"])
                if is_cur and reading:              # she's reading this one
                    bx = r.right() - 14 - 16
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(col)
                    for k in range(4):
                        lv = 0.5 + 0.5 * math.sin(self.phase * 6.0 + k * 1.3)
                        bh = 3 + 8 * lv
                        p.drawRoundedRect(QRectF(bx + k * 4.2, r.top() + 15.5 - bh / 2, 2.4, bh), 1.2, 1.2)
                else:
                    ds.text(p, QRectF(r.right() - 14 - ww, r.top() + 7, ww, 17), when, "caption", ds.INK["4"],
                            align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, elide=False)
                # headline: two lines on the front card, one when fanned out
                title_ = c.get("title") or ""
                if sp > 0.5:
                    ds.text(p, QRectF(tx, r.top() + 25, tw, r.height() - 29), title_, "label", ds.INK["1"])
                else:
                    fmt = QFontMetricsF(ds.font("title"))
                    words, l1 = title_.split(), ""
                    while words and fmt.horizontalAdvance((l1 + " " + words[0]).strip()) <= tw:
                        l1 = (l1 + " " + words.pop(0)).strip()
                    l2 = fmt.elidedText(" ".join(words), Qt.TextElideMode.ElideRight, tw)
                    ds.text(p, QRectF(tx, r.top() + 25, tw, 19), l1, "title", ds.INK["1"], elide=False)
                    if l2:
                        ds.text(p, QRectF(tx, r.top() + 44, tw, 19), l2, "title", ds.INK["1"], elide=False)
            p.restore()
            if depth < 0.5 or sp > 0.5:
                self._inbox_btns.append((r, f"n:{c['key']}", c.get("url")))

        # how many are tucked behind the front card
        if sp < 0.5 and len(stack) > 1:
            ds.text(p, QRectF(x0, top + CH + PK * min(3, len(stack) - 1) + 4, full_w, 15),
                    f"{len(stack)} stories  ·  hover to see them all", "caption", ds.INK["4"],
                    align=Qt.AlignmentFlag.AlignCenter, elide=False)

    # ---- Nocturne views ------------------------------------------------------
    def _ico(self, name: str, size: int = 14):
        """A drawing callback for ds controls: paints icon `name` centred in a rect."""
        return lambda p, r, c: _draw_icon_text(p, r, name, "", c, size)

    _TIMER_C = QColor(255, 159, 10)              # the timer's own colour: warm amber, like a kitchen timer

    @staticmethod
    def _edge_path(r: QRectF, rr: float) -> QPainterPath:
        """The pill's outline as one stroke, starting at the top centre and running clockwise."""
        l, t, rt, b = r.left(), r.top(), r.right(), r.bottom()
        d = 2 * rr
        path = QPainterPath(QPointF(r.center().x(), t))
        path.lineTo(rt - rr, t)
        path.arcTo(QRectF(rt - d, t, d, d), 90, -90)
        path.lineTo(rt, b - rr)
        path.arcTo(QRectF(rt - d, b - d, d, d), 0, -90)
        path.lineTo(l + rr, b)
        path.arcTo(QRectF(l, b - d, d, d), 270, -90)
        path.lineTo(l, t + rr)
        path.arcTo(QRectF(l, t, d, d), 180, -90)
        path.lineTo(r.center().x(), t)
        return path

    def _paint_timer(self, p: QPainter, rect: QRectF, accent: QColor):
        """Time left in big numerals between Pause and Cancel; the pill's own edge is the progress bar."""
        ti = self._timer_info
        paused = bool(ti.get("paused"))
        rem = max(0, int(ti.get("remaining", 0)))
        total = max(1.0, float(ti.get("total") or rem or 1))
        exact = rem if paused else max(0.0, float(ti.get("fire_at") or 0) - time.time())
        frac = max(0.0, min(1.0, (exact if exact > 0 else rem) / total))
        urgent = rem <= 10 and not paused
        pulse = 0.5 + 0.5 * math.sin(self.phase * 5) if urgent else 0.0
        col = QColor(ds.DANGER) if urgent else QColor(self._TIMER_C)
        # progress around the edge: faint track, bright remaining part, a glowing head
        edge = self._edge_path(rect.adjusted(1.5, 1.5, -1.5, -1.5), min(ds.R_SHELL, rect.height() / 2) - 1.5)
        L = edge.length()
        trk = QColor(col)
        trk.setAlpha(34)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(trk, 3.0))
        p.drawPath(edge)
        if frac > 0.002:
            w = 3.0
            c = QColor(col)
            c.setAlpha(120 if paused else 255)
            pen = QPen(c, w, Qt.PenStyle.CustomDashLine, Qt.PenCapStyle.RoundCap)
            pen.setDashPattern([max(0.01, L * frac / w), L / w + 10])
            p.setPen(pen)
            p.drawPath(edge)
            if not paused:
                head = edge.pointAtPercent(edge.percentAtLength(L * frac))
                g = QRadialGradient(head, 10 + 4 * pulse)
                gc = QColor(col)
                gc.setAlpha(150)
                g.setColorAt(0, gc)
                g.setColorAt(1, QColor(col.red(), col.green(), col.blue(), 0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(g))
                p.drawEllipse(head, 10 + 4 * pulse, 10 + 4 * pulse)
                p.setBrush(QColor(255, 236, 200))
                p.drawEllipse(head, 2.2, 2.2)
        # layout: [pause]   ends · TIME · label   [cancel]
        top = rect.top() + ds.PAD_Y
        cy = top + 42.0
        d = 46.0
        pr = QRectF(rect.left() + ds.PAD_X + 4, cy - d / 2, d, d)
        hov = self._hover_view == "timer_pause"
        p.setPen(Qt.PenStyle.NoPen)
        if paused:
            bg = QColor(self._TIMER_C)
            bg.setAlpha(235 if hov else 205)
        else:
            bg = QColor(255, 255, 255, 46 if hov else 30)
        p.setBrush(bg)
        p.drawEllipse(pr)
        _draw_icon_text(p, pr, "play" if paused else "pause", "", QColor(20, 14, 4) if paused else ds.INK["1"], 18)
        self._hit_timer_pause = pr
        cr = QRectF(rect.right() - ds.PAD_X - 4 - d, cy - d / 2, d, d)
        hov = self._hover_view == "timer_cancel"
        red = QColor(ds.DANGER)
        red.setAlpha(200 if hov else 70)
        p.setBrush(red)
        p.drawEllipse(cr)
        _draw_icon_text(p, cr, "close", "", QColor(255, 255, 255) if hov else QColor(255, 120, 135), 18)
        self._hit_timer_cancel = cr
        # centre column
        cx0, cx1 = pr.right() + 8, cr.left() - 8
        cw = cx1 - cx0
        ends = time.strftime("%H:%M", time.localtime(float(ti.get("fire_at") or time.time() + rem)))
        top_lbl = "Paused" if paused else f"ends {ends}"
        tw_ = ds.text_w(top_lbl, "caption")
        ix = cx0 + (cw - tw_ - 18) / 2
        _draw_icon_text(p, QRectF(ix, top, 13, 16), "pause" if paused else "bell", "",
                        QColor(self._TIMER_C) if paused else ds.INK["3"], 12)
        ds.text(p, QRectF(ix + 18, top, tw_ + 4, 16), top_lbl, "caption",
                QColor(self._TIMER_C) if paused else ds.INK["3"], elide=False)
        cur = getattr(self, "_tm_cur", "") or self._fmt_clock(rem)
        prev = getattr(self, "_tm_prev", cur)
        prog = min(1.0, (time.monotonic() - getattr(self, "_tm_t0", 0.0)) / 0.32)
        ink = QColor(255, 226, 226) if urgent else (ds.INK["2"] if paused else ds.INK["1"])
        if paused:                                 # paused numerals breathe gently
            ink.setAlpha(int(150 + 90 * (0.5 + 0.5 * math.sin(self.phase * 2.0))))
        ds.rolling_digits(p, QRectF(cx0, top + 17, cw, 48), cur, prev, prog, "numeral", ink, align_center=True)
        label = (ti.get("label") or "Timer").replace(" timer", "").strip() or "Timer"
        ds.text(p, QRectF(cx0, top + 66, cw, 16), label, "caption", ds.INK["3"],
                align=Qt.AlignmentFlag.AlignCenter)

    def _paint_media(self, p: QPainter, rect: QRectF, accent: QColor, rad: float):
        mi = self._media_info
        is_play = mi.get("status") == "Playing"
        is_video = mi.get("kind") == "video"
        title = mi.get("title") or "Untitled"
        art = self._art_pixmap(mi.get("art") or "")
        key = (mi.get("art") or "", title)
        if getattr(self, "_amb_key", None) != key:
            self._amb_key, self._amb = key, ds.dominant_color(art, title)
        amb = QColor(self._amb)
        # the artwork's colour washes softly into the glass
        p.save()
        p.setClipPath(ds.squircle(rect, rad))
        wash = QRadialGradient(QPointF(rect.left() + 40, rect.top() + 40), rect.width() * 0.75)
        a0 = QColor(amb)
        a0.setAlpha(95 if is_play else 55)
        a1 = QColor(amb)
        a1.setAlpha(0)
        wash.setColorAt(0, a0)
        wash.setColorAt(1, a1)
        p.fillRect(rect, wash)
        p.restore()

        top = rect.top() + ds.PAD_Y
        art_sz = 56.0
        ar = (QRectF(rect.left() + ds.PAD_X, top + 6, 84.0, 47.0) if is_video
              else QRectF(rect.left() + ds.PAD_X, top, art_sz, art_sz))
        ds.art_tile(p, ar, art, title, 10.0 if is_video else 12.0, self._ico("video" if is_video else "media", 22))
        if is_play and not is_video:                      # tiny live equaliser on the cover
            bx, by = ar.right() - 17, ar.bottom() - 7
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 120))
            p.drawRoundedRect(QRectF(bx - 4, by - 13, 18, 16), 5, 5)
            p.setBrush(QColor(255, 255, 255, 235))
            for i in range(3):
                h = 4 + 7 * (0.5 + 0.5 * math.sin(self.phase * (3.1 + i) + i * 1.7))
                p.drawRoundedRect(QRectF(bx + i * 4, by - h, 2.4, h), 1.2, 1.2)

        # controls on the right, vertically centred on the cover
        cy = ar.center().y()
        bx = rect.right() - ds.PAD_X - 36.0
        ctrl = [("next", "skip_next", 30.0, "ghost"), ("play_pause", "pause" if is_play else "play", 38.0, "primary"),
                ("previous", "skip_prev", 30.0, "ghost")]
        x = rect.right() - ds.PAD_X
        for k, ic, d, kind in ctrl:
            br = QRectF(x - d, cy - d / 2, d, d)
            ds.icon_button(p, br, self._ico(ic, 16 if kind == "primary" else 15),
                           hover=(self._hover_view == f"media:{k}"), kind=kind)
            self._media_btns.append((br, k))
            x -= d + 4
        ctrl_left = x - 4

        tx = ar.right() + 12.0
        tw = max(60.0, ctrl_left - tx - 4)
        src_r = QRectF(rect.left() + 8, top - 6, ctrl_left - rect.left() - 4, ar.height() + 12)
        src_hov = self._hover_view == "media:source"
        if src_hov:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ds.SURFACE["raised"])
            p.drawRoundedRect(src_r, 14, 14)
        self._media_btns.insert(0, (src_r, "source"))
        player = mi.get("player") or "Media"
        head = f"Open {player}  ↗" if src_hov else (f"{'Watching' if is_video else 'Playing'} on {player}"
                                                    if is_play else f"Paused  ·  {player}")
        ty0 = ar.center().y() - 25
        ds.eyebrow(p, tx, ty0, tw, head, dot=ds.GOOD if is_play else ds.INK["4"],
                   pulse=(0.5 + 0.5 * math.sin(self.phase * 2)) if is_play else 0.0)
        ds.marquee(p, QRectF(tx, ty0 + 15, tw, 21), title, "title", ds.INK["1"],
                   time.monotonic() - self._t_start, run=is_play or self._hovered)
        sub = mi.get("artist") or ("Video" if is_video else "")
        if sub:
            ds.text(p, QRectF(tx, ty0 + 36, tw, 16), sub, "caption", ds.INK["3"])

        length = float(mi.get("length") or 0)
        if length > 0:
            pos = self._media_position(mi)
            py = ar.bottom() + 12.0
            def mmss(sec):
                sec = int(max(0, sec))
                return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"
            lw = 44.0
            ds.text(p, QRectF(rect.left() + ds.PAD_X, py, lw, 14), mmss(pos), "caption", ds.INK["3"])
            ds.text(p, QRectF(rect.right() - ds.PAD_X - lw, py, lw, 14), "-" + mmss(length - pos), "caption",
                    ds.INK["3"], align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            ds.scrubber(p, QRectF(rect.left() + ds.PAD_X + lw, py, rect.width() - 2 * ds.PAD_X - 2 * lw, 14),
                        pos / length, amb.lighter(140))

    # ---- Smart Widgets -------------------------------------------------------
    def _sbtn(self, p: QPainter, r: QRectF, wkey: str, akey: str, label: str, *,
              ico: str = "", kind: str = "soft", accent: QColor | None = None, payload: object = None):
        hov = self._hover_view == f"smart:{wkey}:{akey}"
        ds.pill_button(
            p, r, label, hover=hov, kind=kind, accent=accent,
            draw_icon=self._ico(ico, 13) if ico else None,
        )
        self._smart_btns.append((r, wkey, akey, payload))

    def _paint_smart_widget(self, p: QPainter, rect: QRectF, accent: QColor):
        self._smart_btns = []
        dispatch = {
            "clip": self._paint_clip,
            "shelf": self._paint_shelf,
            "reader": self._paint_reader,
            "lens": self._paint_lens,
            "money": self._paint_money,
            "power": self._paint_power,
            "predict": self._paint_predict,
            "sound": self._paint_sound,
            "net": self._paint_net,
        }
        fn = dispatch.get(self._pill_view)
        if fn:
            fn(p, rect, accent)

    def _paint_clip(self, p: QPainter, rect: QRectF, accent: QColor):
        x0, right = rect.left() + ds.PAD_X, rect.right() - ds.PAD_X
        top = rect.top() + ds.PAD_Y
        items = self._clip_ring.get("items") or []
        total = int(self._clip_ring.get("count") or len(items))
        ds.eyebrow(p, x0, top, right - x0 - 64, f"Clipboard · {total} saved", dot=accent)
        if items:
            cr = QRectF(right - 54, top - 3, 54, 22)
            self._sbtn(p, cr, "clip", "clear", "Clear", kind="ghost")
        if self._shelf_drag_over:
            dz_w = (right - x0 - 12.0) / 3.0
            zones = (
                ("shelf", "Stash to Shelf", "shelf"),
                ("reader" if self._drag_kind in ("book", "text") else "summarize",
                 "Read in Reader" if self._drag_kind in ("book", "text") else "Summarize", "reader"),
                ("vision" if self._drag_kind == "image" else "read_aloud",
                 "Ask Vision" if self._drag_kind == "image" else "Read Aloud", "speak"),
            )
            for zi, (zk, zlbl, zico) in enumerate(zones):
                zr = QRectF(x0 + zi * (dz_w + 6.0), top + 22, dz_w, 58)
                hot = (self._drag_zone == zk)
                p.setPen(QPen(ds.GOOD if hot else QColor(255, 255, 255, 48), 1.4 if hot else 1.0, Qt.PenStyle.DashLine))
                p.setBrush(QColor(52, 211, 153, 42) if hot else ds.SURFACE["track"])
                p.drawRoundedRect(zr, 11, 11)
                _draw_icon_text(p, QRectF(zr.left(), zr.top() + 10, zr.width(), 18), zico, "", ds.GOOD if hot else ds.INK["2"], 15)
                ds.text(p, QRectF(zr.left() + 4, zr.top() + 31, zr.width() - 8, 20), zlbl, "caption", ds.INK["1"] if hot else ds.INK["2"], align=Qt.AlignmentFlag.AlignCenter)
            return
        if not items:
            ds.text(p, QRectF(x0, top + 28, right - x0, 22), "Copy any link, error, amount or text", "title")
            ds.text(p, QRectF(x0, top + 52, right - x0, 18), "Delilah classifies it and keeps a 1-tap history ring.", "caption", ds.INK["3"])
            return
        cur = items[0]
        kind = cur.get("kind", "text")
        hint = cur.get("hint") or kind.upper()
        badge_col = {"url": QColor("#38bdf8"), "error": ds.DANGER, "money": ds.GOOD, "code": QColor("#a78bfa")}.get(kind, accent)
        ds.text(p, QRectF(x0, top + 19, right - x0 - 96, 20), cur.get("preview", ""), "label", ds.INK["1"])
        ds.text(p, QRectF(right - 92, top + 19, 92, 20), hint, "caption", badge_col,
                align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if kind == "url":
            acts = [("open_url", "open", "Open", "accent", cur["text"]), ("summarize", "spark", "Summarize", "soft", None), ("save_kb", "note", "Save KB", "soft", None)]
        elif kind in ("error", "code"):
            acts = [("explain", "bolt", "Explain / Fix", "accent", None), ("read_aloud", "speak", "Read", "soft", None), ("save_kb", "note", "Save KB", "soft", None)]
        elif kind == "money":
            acts = [("copy_fx", "copy", f"Copy {hint.replace('≈ ', '')}", "accent", hint.replace("≈ ", "")), ("open_money", "wallet", "Money Hub", "soft", None)]
        else:
            acts = [("summarize", "spark", "Summarize", "accent", None), ("read_aloud", "speak", "Read", "soft", None), ("save_kb", "note", "Save KB", "soft", None)]
        x = x0
        by = top + 45
        for akey, ico, lbl, bkind, pay in acts:
            w = min(158.0, ds.text_w(lbl, "caption") + 38)
            if x + w > right:
                break
            self._sbtn(p, QRectF(x, by, w, 26), "clip", akey, lbl, ico=ico, kind=bkind, accent=accent, payload=pay)
            x += w + 6
        ry = top + 79
        kind_col = {"url": QColor("#38bdf8"), "error": ds.DANGER, "money": ds.GOOD, "code": QColor("#a78bfa")}
        for idx, it in enumerate(items[1:9], start=1):
            rr = QRectF(x0 - 4, ry, right - x0 + 8, 22)
            rk = f"pick_{idx}"
            hov = self._hover_view == f"smart:clip:{rk}"
            if hov:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(ds.SURFACE["raised"])
                p.drawRoundedRect(rr, 8, 8)
            dc = QColor(kind_col.get(it.get("kind"), ds.INK["4"]))
            if it.get("source") == "iphone":
                dc = QColor("#f472b6")
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(dc)
            p.drawEllipse(QPointF(x0 + 4, ry + 11), 2.6, 2.6)
            ds.text(p, QRectF(x0 + 14, ry, right - x0 - 96, 22), it.get("preview", ""), "caption", ds.INK["1"] if hov else ds.INK["2"])
            ds.text(p, QRectF(right - 82, ry, 80, 22), "Copy" if hov else (it.get("hint") or ""), "caption",
                    accent if hov else ds.INK["4"], align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self._smart_btns.append((rr, "clip", rk, it.get("text", "")))
            ry += 24
        if len(items) > 1:
            more = max(0, total - len(items))
            lbl = f"See all {total} in Hub" if more else "Open in Hub"
            w = ds.text_w(lbl, "caption") + 34
            self._sbtn(p, QRectF(x0, ry + 2, w, 22), "clip", "open_hub", lbl, ico="open", kind="ghost", accent=accent)

    def _paint_shelf(self, p: QPainter, rect: QRectF, accent: QColor):
        x0, right = rect.left() + ds.PAD_X, rect.right() - ds.PAD_X
        top = rect.top() + ds.PAD_Y
        items = self._shelf_info.get("items") or []
        pulse = (0.5 + 0.5 * math.sin(self.phase * 4.0)) if self._shelf_drag_over else 0.0
        head = "Release to stash on Drop Shelf" if self._shelf_drag_over else f"Drop Shelf · {len(items)} stashed"
        head_r_pad = 138 if len(items) > 1 else 60
        ds.eyebrow(p, x0, top, right - x0 - head_r_pad, head, dot=ds.GOOD if self._shelf_drag_over else accent, pulse=pulse)
        if items:
            self._sbtn(p, QRectF(right - 54, top - 3, 54, 22), "shelf", "clear", "Clear", kind="ghost")
            if len(items) > 1:
                saw = ds.text_w("Send all", "caption") + 32
                self._sbtn(p, QRectF(right - 58 - saw, top - 3, saw, 22), "shelf", "send_all", "Send all",
                           ico="phone", kind="ghost", accent=accent, payload=list(items))
        if self._shelf_drag_over:
            dz_w = (right - x0 - 12.0) / 3.0
            if self._drag_kind == "file":
                zones = (
                    ("shelf", "Stash to Shelf", "shelf"),
                    ("send_device", "Send to Device", "phone"),
                    ("summarize", "Summarize", "reader"),
                )
            else:
                zones = (
                    ("shelf", "Stash to Shelf", "shelf"),
                    ("reader" if self._drag_kind in ("book", "text") else "summarize",
                     "Read in Reader" if self._drag_kind in ("book", "text") else "Summarize", "reader"),
                    ("vision" if self._drag_kind == "image" else "read_aloud",
                     "Ask Vision" if self._drag_kind == "image" else "Read Aloud", "speak"),
                )
            for zi, (zk, zlbl, zico) in enumerate(zones):
                zr = QRectF(x0 + zi * (dz_w + 6.0), top + 22, dz_w, 58)
                hot = (self._drag_zone == zk)
                p.setPen(QPen(ds.GOOD if hot else QColor(255, 255, 255, 48), 1.4 if hot else 1.0, Qt.PenStyle.DashLine))
                p.setBrush(QColor(52, 211, 153, 42) if hot else ds.SURFACE["track"])
                p.drawRoundedRect(zr, 11, 11)
                _draw_icon_text(p, QRectF(zr.left(), zr.top() + 10, zr.width(), 18), zico, "", ds.GOOD if hot else ds.INK["2"], 15)
                ds.text(p, QRectF(zr.left() + 4, zr.top() + 31, zr.width() - 8, 20), zlbl, "caption", ds.INK["1"] if hot else ds.INK["2"], align=Qt.AlignmentFlag.AlignCenter)
            return
        if not items:
            dz = QRectF(x0, top + 22, right - x0, 58)
            pen = QPen(ds.GOOD if self._shelf_drag_over else QColor(255, 255, 255, 42), 1.2, Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.setBrush(QColor(52, 211, 153, 28) if self._shelf_drag_over else ds.SURFACE["track"])
            p.drawRoundedRect(dz, 12, 12)
            ds.text(p, QRectF(dz.left() + 12, dz.top() + 10, dz.width() - 24, 20),
                    "Drag video, PDF, image, file or text onto top pill", "label", ds.INK["1"], align=Qt.AlignmentFlag.AlignCenter)
            ds.text(p, QRectF(dz.left() + 12, dz.top() + 31, dz.width() - 24, 16),
                    "Send to Phone or Device · Read Aloud · Vision OCR · Copy", "caption", ds.INK["3"], align=Qt.AlignmentFlag.AlignCenter)
            return
        ry = top + 24
        for idx, it in enumerate(items[:3]):
            rr = QRectF(x0, ry, right - x0, 28)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ds.SURFACE["track"])
            p.drawRoundedRect(rr, 9, 9)
            ext = (it.get("ext") or "FILE")[:4]
            ds.text(p, QRectF(x0 + 8, ry, 36, 28), ext, "caption", accent)
            kind = it.get("kind", "file")
            act_lbl, act_ico = ("Read", "book") if kind == "book" else (("OCR", "camera") if kind == "image" else ("Copy", "copy"))
            aw = ds.text_w(act_lbl, "caption") + 30
            ar = QRectF(right - 26 - aw, ry + 2, aw, 24)
            self._sbtn(p, ar, "shelf", f"act_{idx}", act_lbl, ico=act_ico, kind="soft", accent=accent, payload=it)
            sw = ds.text_w("Send", "caption") + 32
            sr = QRectF(ar.left() - 5 - sw, ry + 2, sw, 24)
            self._sbtn(p, sr, "shelf", f"send_{idx}", "Send", ico="phone", kind="accent" if idx == 0 else "soft",
                       accent=accent, payload=it)
            xr = QRectF(right - 23, ry + 3, 21, 22)
            ds.icon_button(p, xr, self._ico("close", 11), hover=(self._hover_view == f"smart:shelf:rm_{idx}"), kind="ghost")
            self._smart_btns.append((xr, "shelf", f"rm_{idx}", it.get("id")))
            ds.text(p, QRectF(x0 + 46, ry, max(40.0, sr.left() - (x0 + 52)), 28), it.get("name", ""), "caption", ds.INK["1"])
            ry += 32

    def _paint_reader(self, p: QPainter, rect: QRectF, accent: QColor):
        x0, right = rect.left() + ds.PAD_X, rect.right() - ds.PAD_X
        top = rect.top() + ds.PAD_Y
        ri = self._reader_info
        playing = bool(ri.get("playing"))
        has_book = bool(ri.get("has_book"))
        sub_h = f"Book Reader · p.{ri.get('page', 0)}/{ri.get('total_pages', 0)} ({ri.get('pct', 0)}%)" if has_book else "Book & Doc Reader"
        ds.eyebrow(p, x0, top, right - x0 - 64, sub_h, dot=ds.GOOD if playing else accent,
                   pulse=(0.5 + 0.5 * math.sin(self.phase * 3.0)) if playing else 0.0)
        spd = f"{float(ri.get('speed', 1.0)):.1f}×"
        self._sbtn(p, QRectF(right - 52, top - 3, 52, 22), "reader", "speed", spd, kind="soft", accent=accent)
        ds.text(p, QRectF(x0, top + 19, right - x0, 22), ri.get("title") or "No book open", "title")
        ds.text(p, QRectF(x0, top + 42, right - x0, 17), ri.get("sentence") or "", "caption", ds.INK["2" if playing else "3"])
        ds.scrubber(p, QRectF(x0, top + 64, right - x0, 10), float(ri.get("pct", 0)) / 100.0, ds.GOOD if playing else accent)
        by = top + 84
        if has_book:
            self._sbtn(p, QRectF(x0, by, 34, 30), "reader", "prev", "", ico="back", kind="soft")
            pw = 88.0
            self._sbtn(p, QRectF(x0 + 40, by, pw, 30), "reader", "toggle", "Pause" if playing else "Play",
                       ico="pause" if playing else "play", kind="accent", accent=ds.GOOD if playing else accent)
            self._sbtn(p, QRectF(x0 + 46 + pw, by, 34, 30), "reader", "next", "", ico="forward", kind="soft")
            hw = 104.0
            self._sbtn(p, QRectF(right - hw, by, hw, 30), "reader", "hub", "FlipBook", ico="book", kind="soft")
        else:
            self._sbtn(p, QRectF(x0, by, 138, 30), "reader", "hub", "Open Reader", ico="book", kind="accent", accent=accent)

    def _paint_lens(self, p: QPainter, rect: QRectF, accent: QColor):
        x0, right = rect.left() + ds.PAD_X, rect.right() - ds.PAD_X
        top = rect.top() + ds.PAD_Y
        li = self._lens_info
        busy = bool(li.get("busy"))
        ds.eyebrow(p, x0, top, right - x0 - 64, "Screen Lens · Snap, OCR & Explain",
                   dot=ds.WARN if busy else accent, pulse=(0.5 + 0.5 * math.sin(self.phase * 4.0)) if busy else 0.0)
        if li.get("has_snap") and not busy:
            self._sbtn(p, QRectF(right - 56, top - 3, 56, 22), "lens", "copy", "Copy", kind="ghost")
        res = li.get("result") or "Snap any region to extract text or fix errors."
        p.save()
        p.setFont(ds.font("caption"))
        p.setPen(ds.INK["1"] if li.get("has_snap") else ds.INK["3"])
        p.drawText(QRectF(x0, top + 20, right - x0, 52), Qt.TextFlag.TextWordWrap, res[:150])
        p.restore()
        by = top + 82
        x = x0
        for akey, ico, lbl, bkind in (
            ("snap_ocr", "camera", "Snap + OCR", "accent"),
            ("snap_explain", "bolt", "Snap + Explain", "soft"),
            ("full_explain", "eye", "Full Screen", "soft"),
        ):
            w = ds.text_w(lbl, "caption") + 36
            if x + w <= right + 2:
                self._sbtn(p, QRectF(x, by, w, 28), "lens", akey, lbl, ico=ico, kind=bkind, accent=accent)
                x += w + 6

    def _paint_money(self, p: QPainter, rect: QRectF, accent: QColor):
        x0, right = rect.left() + ds.PAD_X, rect.right() - ds.PAD_X
        top = rect.top() + ds.PAD_Y
        mi = self._money_info
        rate = mi.get("usd_ngn") or 1600
        ds.eyebrow(p, x0, top, right - x0 - 70, f"Money Pulse · $1 ≈ ₦{rate:,}", dot=ds.GOOD)
        self._sbtn(p, QRectF(right - 58, top - 3, 58, 22), "money", "sync", "Sync", kind="ghost")
        frac = float(mi.get("frac") or 0.0)
        bar_col = ds.DANGER if frac >= 1.0 else (ds.WARN if frac >= 0.75 else ds.GOOD)
        ds.text(p, QRectF(x0, top + 19, 220, 24), f"Today: {mi.get('today_str', '₦0')}", "title")
        ds.text(p, QRectF(right - 165, top + 22, 165, 18), f"Daily cap: {mi.get('cap_str', 'No cap')}",
                "caption", ds.INK["3"], align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        ds.scrubber(p, QRectF(x0, top + 49, right - x0, 10), min(1.0, max(0.03, frac)), bar_col)
        due_n = int(mi.get("due_count") or 0)
        due_txt = f"{due_n} bill{'s' if due_n != 1 else ''} due ({mi.get('due_next')[:12]})" if due_n else "No bills due 7d"
        ds.text(p, QRectF(x0, top + 64, right - x0, 16),
                f"Month: {mi.get('month_str', '₦0')}  ·  {due_txt}", "caption", ds.INK["2"])
        if mi.get("has_goals"):
            met = bool(mi.get("week_met"))
            wt = float(mi.get("week_target") or 0.0)
            wpct = float(mi.get("week_pct") or 0.0)
            g_col = ds.GOOD if (met or wt <= 0) else ds.WARN
            ds.text(
                p, QRectF(x0, top + 84, right - x0 - 92, 16),
                f"Make: {mi.get('need_day_str', '₦0')}/d · {mi.get('need_week_str', '₦0')}/wk · {mi.get('need_month_str', '₦0')}/mo",
                "caption", ds.INK["1"],
            )
            badge_t = "✓ Week met" if (met or wt <= 0) else f"{int(round(wpct * 100))}% of wk"
            ds.text(p, QRectF(right - 90, top + 84, 90, 16), badge_t, "caption", g_col,
                    align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            ds.scrubber(p, QRectF(x0, top + 104, right - x0, 6),
                        1.0 if wt <= 0 else min(1.0, max(0.03, wpct)), g_col)
            wk_line = (
                f"Week: {mi.get('week_prog_str', '₦0')} / {mi.get('week_target_str', '₦0')} · Goal met!"
                if met else (
                    "All target-date goals reached!" if wt <= 0 else
                    f"Week: {mi.get('week_prog_str', '₦0')} / {mi.get('week_target_str', '₦0')} · {mi.get('week_left_str', '₦0')} left"
                )
            )
            ds.text(p, QRectF(x0, top + 114, right - x0, 16), wk_line, "caption", ds.INK["2"])
            by = top + 136
            self._sbtn(p, QRectF(x0, by, 118, 28), "money", "hub", "Finance Hub", ico="wallet", kind="accent", accent=accent)
            self._sbtn(p, QRectF(x0 + 124, by, 114, 28), "money", "goal_check", "Week check", ico="bell", kind="soft")
            self._sbtn(p, QRectF(x0 + 244, by, 120, 28), "money", "ask", "Spend report", ico="spark", kind="soft")
        else:
            by = top + 86
            self._sbtn(p, QRectF(x0, by, 118, 28), "money", "hub", "Finance Hub", ico="wallet", kind="accent", accent=accent)
            self._sbtn(p, QRectF(x0 + 124, by, 122, 28), "money", "hub", "+ Saving plan", ico="plus", kind="soft")
            self._sbtn(p, QRectF(x0 + 252, by, 114, 28), "money", "ask", "Spend report", ico="spark", kind="soft")

    def _paint_power(self, p: QPainter, rect: QRectF, accent: QColor):
        x0, right = rect.left() + ds.PAD_X, rect.right() - ds.PAD_X
        top = rect.top() + ds.PAD_Y
        pw = self._power_info
        has_bat = bool(pw.get("has_battery"))
        pct = int(pw.get("percent") or 100)
        plugged = bool(pw.get("plugged"))
        col = ds.DANGER if (has_bat and not plugged and pct <= 20) else (ds.WARN if (has_bat and not plugged and pct <= 35) else ds.GOOD)
        head = (f"Battery · {'Charging' if pw.get('state') == 'charging' else ('Plugged in' if plugged else 'On battery')}"
                if has_bat else "Power & Thermal Guard")
        ds.eyebrow(p, x0, top, right - x0 - 70, head, dot=col)
        watts = pw.get("watts")
        if watts:
            ds.text(p, QRectF(right - 68, top - 1, 68, 16), f"{watts} W", "caption", ds.INK["2"],
                    align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        main_t = f"{pct}%  ·  {pw.get('eta', 'AC')}" if has_bat else f"Mode: {(pw.get('profile') or 'balanced').title()}"
        ds.text(p, QRectF(x0, top + 19, right - x0, 24), main_t, "title")
        ds.scrubber(p, QRectF(x0, top + 48, right - x0, 10), pct / 100.0 if has_bat else 1.0, col)
        hog = pw.get("top_hog") or "Idle"
        hlth = f"Health {pw['health']}%  ·  " if pw.get("health") else ""
        ds.text(p, QRectF(x0, top + 63, right - x0, 16), f"{hlth}Top CPU: {self._app_name(hog)}", "caption", ds.INK["3"])
        cur_prof = pw.get("profile") or "balanced"
        offered = set(pw.get("profiles") or [])
        by = top + 85
        x = x0
        for pk, pl in (("power-saver", "Saver"), ("balanced", "Balanced"), ("performance", "Performance")):
            if offered and pk not in offered:
                continue                       # e.g. MacBook Air: no High Power Mode
            w = ds.text_w(pl, "caption") + 28
            self._sbtn(p, QRectF(x, by, w, 28), "power", f"prof_{pk}", pl,
                       kind="accent" if cur_prof == pk else "soft", accent=col if cur_prof == pk else accent, payload=pk)
            x += w + 6

    def _paint_predict(self, p: QPainter, rect: QRectF, accent: QColor):
        x0, right = rect.left() + ds.PAD_X, rect.right() - ds.PAD_X
        top = rect.top() + ds.PAD_Y
        pr = self._predict_info
        ds.eyebrow(p, x0, top, right - x0, f"Context Predictor · {pr.get('context', 'Desktop')}", dot=accent)
        sub = pr.get("title") or "One-tap actions matched to your active window & time"
        ds.text(p, QRectF(x0, top + 20, right - x0, 20), sub, "label", ds.INK["1"])
        ds.text(p, QRectF(x0, top + 41, right - x0, 16), "Predicted next actions:", "caption", ds.INK["3"])
        by = top + 68
        x = x0
        for idx, act in enumerate((pr.get("actions") or [])[:3]):
            lbl = act.get("label", "Run")
            w = min(132.0, ds.text_w(lbl, "caption") + 36)
            if x + w > right + 4:
                break
            self._sbtn(p, QRectF(x, by, w, 30), "predict", f"run_{idx}", lbl,
                       ico=act.get("icon", "spark"), kind="accent" if idx == 0 else "soft",
                       accent=accent, payload=act.get("cmd", ""))
            x += w + 6

    def _paint_sound(self, p: QPainter, rect: QRectF, accent: QColor):
        x0, right = rect.left() + ds.PAD_X, rect.right() - ds.PAD_X
        top = rect.top() + ds.PAD_Y
        si = self._sound_info
        playing = bool(si.get("playing"))
        st = "Playing" if playing else "Ready"
        ds.eyebrow(p, x0, top, right - x0 - 76, f"Focus Soundscape · {st}",
                   dot=ds.GOOD if playing else accent, pulse=(0.5 + 0.5 * math.sin(self.phase * 3.0)) if playing else 0.0)
        self._sbtn(p, QRectF(right - 72, top - 3, 72, 22), "sound", "level", f"Vol: {si.get('level_label', 'Med')}", kind="soft")
        cur_m = si.get("mode", "brown")
        mx = x0
        my = top + 26
        for mk, ml in (("brown", "Brown noise"), ("rain", "Warm rain"), ("drone", "Deep drone")):
            w = ds.text_w(ml, "caption") + 24
            self._sbtn(p, QRectF(mx, my, w, 26), "sound", f"mode_{mk}", ml,
                       kind="accent" if cur_m == mk else "soft", accent=accent, payload=mk)
            mx += w + 6
        by = top + 72
        self._sbtn(p, QRectF(x0, by, 102, 30), "sound", "toggle", "Stop" if playing else "Play",
                   ico="pause" if playing else "play", kind="accent", accent=ds.GOOD if playing else accent)
        sync_on = bool(si.get("sync_focus", True))
        self._sbtn(p, QRectF(x0 + 110, by, 168, 30), "sound", "sync",
                   "Focus sync: On" if sync_on else "Focus sync: Off",
                   ico="check" if sync_on else "focus", kind="soft", accent=accent)

    def _paint_net(self, p: QPainter, rect: QRectF, accent: QColor):
        x0, right = rect.left() + ds.PAD_X, rect.right() - ds.PAD_X
        top = rect.top() + ds.PAD_Y
        ni = self._net_info
        qual = ni.get("quality", "good")
        dot = {"good": ds.GOOD, "warn": ds.WARN, "bad": ds.DANGER}.get(qual, accent)
        ds.eyebrow(p, x0, top, right - x0 - 64, f"Link & AI Health · {ni.get('net_label', 'Online')}", dot=dot)
        self._sbtn(p, QRectF(right - 56, top - 3, 56, 22), "net", "ping", "Ping", kind="ghost")
        ds.text(p, QRectF(x0, top + 20, right - x0, 22), f"AI: {ni.get('ai_label', 'Ready')}", "title")
        ds.text(p, QRectF(x0, top + 44, right - x0, 18),
                f"Mic: {ni.get('mic_status', 'Ready')}  ·  Local LLM: {'Ready' if ni.get('ollama') else 'Off'}",
                "caption", ds.INK["2"])
        by = top + 74
        self._sbtn(p, QRectF(x0, by, 118, 28), "net", "test_voice", "Test Voice", ico="speak", kind="accent", accent=accent)
        self._sbtn(p, QRectF(x0 + 126, by, 126, 28), "net", "toggle_mic",
                   "Resume Mic" if self.paused else "Pause Mic", ico="mic" if self.paused else "mic_off", kind="soft")

    def _draw_switcher_bar(self, p: QPainter, rect: QRectF, views: list[tuple[str, str]], y: float):
        """The dock: one quiet row of views. The current one sits in a capsule that glides to
        whichever view you pick; Pin and Command live on the right."""
        p.save()
        p.resetTransform()
        p.setOpacity(getattr(self, "_dock_alpha", 1.0))
        accent = QColor(getattr(self, "_accent_c1", QColor(56, 189, 248)))
        p.setPen(QPen(QColor(255, 255, 255, 16), 1.0))
        p.drawLine(QPointF(rect.left() + ds.PAD_X, y + 0.5), QPointF(rect.right() - ds.PAD_X, y + 0.5))
        ih = 22.0
        iy = y + 8.0                                  # 10px clear below the capsule
        x = rect.left() + ds.PAD_X - 2
        hub_w = 24 + 13 + 6 + ds.text_w("Hub", "caption") + 4
        # Reserve space on right for: Hub + optional Pin + optional Mic + DND + Widgets grid launcher
        max_x = rect.right() - ds.PAD_X - hub_w - (30.0 if self._pinned_view else 0.0) \
            - (0.0 if self._memo_info else 30.0) - 30.0 - 28.0 - 6
        f = ds.font("caption")
        fm = QFontMetricsF(f)
        # Keep dock tabs in fixed order whenever the active tab fits inside max_x so the spring
        # capsule glides smoothly between tabs; only promote an overflowed active tab if needed.
        ordered_views = list(views)
        cur_idx = next((i for i, (vk, _) in enumerate(ordered_views) if vk == self._pill_view), 0)
        probe_x = x
        cur_fits = True
        for i, (_vk, vlabel) in enumerate(ordered_views):
            lbl_p = vlabel if len(vlabel) <= 14 else vlabel[:13].rstrip() + "…"
            bw_p = 10 + 13 + 6 + fm.horizontalAdvance(lbl_p) + 10
            if probe_x + bw_p > max_x:
                if i <= cur_idx:
                    cur_fits = False
                break
            probe_x += bw_p + 2
        if not cur_fits and cur_idx > 1:
            picked = ordered_views.pop(cur_idx)
            ordered_views.insert(1, picked)
        items = []
        for vkey, vlabel in ordered_views:
            iname = "calendar" if (vkey == "focus" and self._meeting_info is not None) else \
                "video" if (vkey == "media" and (self._media_info or {}).get("kind") == "video") else \
                "battery_charging" if (vkey == "power" and self._power_info.get("plugged") and self._power_info.get("has_battery")) else \
                "wifi_off" if (vkey == "net" and not self._net_info.get("online", True)) else _VIEW_ICONS.get(vkey, "spark")
            label = vlabel if len(vlabel) <= 14 else vlabel[:13].rstrip() + "…"
            bw = 10 + 13 + 6 + fm.horizontalAdvance(label) + 10
            if x + bw > max_x:
                break
            is_cur = (vkey == self._pill_view) or (vkey in ("tasks", "drafts") and self._show_drawer and self._pill_view == vkey)
            items.append((QRectF(x, iy, bw, ih), vkey, label, iname, is_cur))
            x += bw + 2
        cur = next((it for it in items if it[4]), None)
        if cur is not None:
            cr = cur[0]
            off = cr.left() - rect.left()             # relative: the pill itself may be resizing
            if not self._dock_ready:
                self._dock_x.snap(off)
                self._dock_w.snap(cr.width())
                self._dock_ready = True
            self._dock_x.target, self._dock_w.target = off, cr.width()
            ind = QRectF(rect.left() + self._dock_x.x, iy, self._dock_w.x, ih)
            fill = QColor(accent)
            fill.setAlpha(52)
            edge = QColor(accent)
            edge.setAlpha(110)
            p.setBrush(fill)
            p.setPen(QPen(edge, 1.0))
            p.drawRoundedRect(ind, ih / 2, ih / 2)
        for r, vkey, label, iname, is_cur in items:
            hov = self._hover_view == vkey
            if hov and not is_cur:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(ds.SURFACE["raised"])
                p.drawRoundedRect(r, ih / 2, ih / 2)
            fg = ds.INK["1"] if (is_cur or hov) else ds.INK["3"]
            _draw_icon_text(p, QRectF(r.left() + 10, r.top() + (ih - 13) / 2, 13, 13), iname, "", fg, 13)
            ds.text(p, QRectF(r.left() + 10 + 13 + 6, r.top(), r.width() - 29, ih), label, "caption", fg, elide=False)
            self._hit_view_btns.append((r, vkey))
        # right side: the Hub. (Pin and Type a command live in the right-click menu; while a view is
        # pinned, a small pin shows here so you can unpin it in one click.)
        hr = QRectF(rect.right() - ds.PAD_X - hub_w, iy, hub_w, ih)
        self._dark_chip(p, hr, "overview", "Hub", self._hover_view == "hub")
        self._hit_hub_btn = hr
        self._hit_cmd_btn = None
        self._hit_pin_btn = None
        lx = hr.left()
        if self._pinned_view:
            br = QRectF(lx - 30, iy - 1, 24.0, 24.0)
            ds.icon_button(p, br, self._ico("pin", 13), hover=(self._hover_view == "pin"), kind="soft", accent=accent)
            self._hit_pin_btn = br
            lx = br.left()
        if not self._memo_info:                   # one tap to start a voice memo
            mr = QRectF(lx - 30, iy - 1, 24.0, 24.0)
            hov_m = self._hover_view == "memo_start"
            ds.icon_button(p, mr, self._ico("mic", 13), hover=hov_m, kind="ghost", accent=accent)
            if hov_m:
                tw_ = ds.text_w("Voice memo", "caption") + 16
                tip = QRectF(mr.center().x() - tw_ / 2, mr.top() - 26, tw_, 20)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(0, 0, 0, 220))
                p.drawRoundedRect(tip, 10, 10)
                ds.text(p, tip, "Voice memo", "caption", ds.INK["1"], align=Qt.AlignmentFlag.AlignCenter, elide=False)
            self._hit_memo_btn = mr
            lx = mr.left()
        # focus mode: one tap holds back everything that isn't urgent, until you tap again
        try:
            import quiet
            dnd = quiet.focus_mode_on()
        except Exception:
            dnd = False
        dr = QRectF(lx - 30, iy - 1, 24.0, 24.0)
        hov_d = self._hover_view == "dnd"
        amber = QColor(255, 176, 32)
        ds.icon_button(p, dr, self._ico("bell_off", 13), hover=hov_d, kind="soft" if dnd else "ghost", accent=amber)
        if dnd:                                    # a small lit dot: it's on
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(amber)
            p.drawEllipse(QPointF(dr.right() - 3.5, dr.top() + 3.5), 3.0, 3.0)
        if hov_d:
            tip_t = "Focus mode on · tap to end" if dnd else "Focus mode: only urgent things"
            tw_ = ds.text_w(tip_t, "caption") + 16
            tip = QRectF(dr.center().x() - tw_ / 2, dr.top() - 26, tw_, 20)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 220))
            p.drawRoundedRect(tip, 10, 10)
            ds.text(p, tip, tip_t, "caption", ds.INK["1"], align=Qt.AlignmentFlag.AlignCenter, elide=False)
        self._hit_dnd_btn = dr
        wr = QRectF(dr.left() - 28, iy - 1, 24.0, 24.0)
        hov_w = self._hover_view == "more_views"
        ds.icon_button(p, wr, self._ico("widgets", 13), hover=hov_w, kind="ghost", accent=accent)
        if hov_w:
            tip_w = "Smart widgets"
            tw_ = ds.text_w(tip_w, "caption") + 16
            tip = QRectF(wr.center().x() - tw_ / 2, wr.top() - 26, tw_, 20)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 220))
            p.drawRoundedRect(tip, 10, 10)
            ds.text(p, tip, tip_w, "caption", ds.INK["1"], align=Qt.AlignmentFlag.AlignCenter, elide=False)
        self._hit_more_views = wr
        p.restore()

    # ---- interaction -------------------------------------------------------
    def _can_stop(self) -> bool:
        """Something is under way that Stop can end: a task, or Delilah listening, transcribing, thinking or talking."""
        return bool(self._running_tasks) or self.state in ("listening", "searching", "thinking", "speaking", "warming")

    def _stop_target(self, pos):
        """'all', a task id, or None for a point over one of the red stop controls."""
        if self._hit_stop_all is not None and self._can_stop() and self._hit_stop_all.adjusted(-3, -3, 3, 3).contains(pos):
            return "all"
        if self._show_drawer:
            for r, tid in self._hit_stop_rows:
                if r.adjusted(-3, -3, 3, 3).contains(pos):
                    return tid
        return None

    def enterEvent(self, e):
        super().enterEvent(e)
        self._hovered = True
        self.tuck_timer.stop()
        self._peek_leave_timer.stop()
        if self.anim.interval() > 16:
            self.anim.setInterval(16)
        self.update()
        if (
            self.tucked
            and not self.paused
            and not self._draft_queue
            and time.monotonic() >= getattr(self, "_peek_cooldown_until", 0.0)
        ):
            self._peek_timer.start(160)
        if self._pill_view == "news":
            self._measure_target_size()
            self.update()
        # Hovering reveals pending urgent draft + buttons (even if previously tucked or cleared)
        if self._draft_queue and self.state not in ACTIVE:
            if self._draft_offer is None:
                self._select_draft(self._draft_queue[-1], expand=True)
            elif self.tucked:
                self.set_tucked(False, auto=True)
            else:
                self._measure_target_size()
                self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and not self.tucked:
            self._pressed = True
            self._press_t0 = time.monotonic()
            if self.anim.interval() != 16:
                self.anim.setInterval(16)
            self.update()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        self._cursor_pos = e.position()
        if not self.tucked:
            tgt = self._stop_target(e.position())
            if tgt != self._hover_stop:
                self._hover_stop = tgt
                self.setCursor(Qt.CursorShape.PointingHandCursor if tgt is not None else Qt.CursorShape.ArrowCursor)
                self.setToolTip("Stop all running tasks" if tgt == "all" else ("Stop this task" if tgt is not None else self.text))
                self.update()
            chip_hov = None
            for br, key, _lbl in (self._draft_btns if self._draft_offer else (self._clip_btns if self._clip_offer else (self._notif_btns if self._notif_offer else self._reply_btns))):
                if br.adjusted(-2, -2, 2, 2).contains(e.position()):
                    chip_hov = f"notif:{key}" if self._notif_offer and not self._draft_offer and not self._clip_offer else key
                    break
            self.update()
            draft_hov = None
            if chip_hov is None and self._show_drawer:
                for rr, item in self._hit_draft_rows:
                    if rr.contains(e.position()):
                        draft_hov = item.get("id")
                        break
            view_hov = None
            if self._hit_timer_cancel is not None and self._hit_timer_cancel.adjusted(-2, -2, 2, 2).contains(e.position()):
                view_hov = "timer_cancel"
            elif self._hit_timer_pause is not None and self._hit_timer_pause.adjusted(-2, -2, 2, 2).contains(e.position()):
                view_hov = "timer_pause"
            elif self._hit_pin_btn is not None and self._hit_pin_btn.adjusted(-2, -2, 2, 2).contains(e.position()):
                view_hov = "pin"
            elif self._hit_cmd_btn is not None and self._hit_cmd_btn.adjusted(-2, -2, 2, 2).contains(e.position()):
                view_hov = "cmd"
            elif self._hit_hub_btn is not None and self._hit_hub_btn.adjusted(-2, -2, 2, 2).contains(e.position()):
                view_hov = "hub"
            else:
                for mr, mkey in self._media_btns:
                    if mr.adjusted(-2, -2, 2, 2).contains(e.position()):
                        view_hov = f"media:{mkey}"
                        break
                if view_hov is None:
                    for fr, fkey, _ in self._focus_btns:
                        if fr.adjusted(-2, -2, 2, 2).contains(e.position()):
                            view_hov = f"focus:{fkey}"
                            break
                if view_hov is None:
                    for rr, rkey in self._rec_btns:
                        if rr.contains(e.position()):
                            view_hov = f"rec:{rkey}"
                            break
                if view_hov is None:
                    for rr, rkey in self._memo_btns:
                        if rr.contains(e.position()):
                            view_hov = f"memo:{rkey}"
                            break
                if view_hov is None and self._hit_dnd_btn is not None \
                        and self._hit_dnd_btn.adjusted(-2, -2, 2, 2).contains(e.position()):
                    view_hov = "dnd"
                if view_hov is None and self._hit_memo_btn is not None \
                        and self._hit_memo_btn.adjusted(-2, -2, 2, 2).contains(e.position()):
                    view_hov = "memo_start"
                if view_hov is None and self._hit_more_views is not None \
                        and self._hit_more_views.adjusted(-2, -2, 2, 2).contains(e.position()):
                    view_hov = "more_views"
                if view_hov is None:
                    for sr, swk, sak, _ in self._smart_btns:
                        if sr.adjusted(-1, -1, 1, 1).contains(e.position()):
                            view_hov = f"smart:{swk}:{sak}"
                            break
                if view_hov is None:
                    for ir, ikey, _ in self._inbox_btns:
                        if ir.contains(e.position()):
                            view_hov = f"inbox:{ikey}"
                            break
                if view_hov is None:
                    for vr, vkey in self._vitals_btns:
                        if vr.adjusted(-2, -2, 2, 2).contains(e.position()):
                            view_hov = f"vitals:{vkey}"
                            break
                if view_hov is None:
                    for vr, vkey in self._hit_view_btns:
                        if vr.adjusted(-2, -2, 2, 2).contains(e.position()):
                            view_hov = vkey
                            break
            if chip_hov != self._hover_chip or draft_hov != self._hover_draft_id or view_hov != self._hover_view:
                self._hover_chip = chip_hov
                self._hover_draft_id = draft_hov
                self._hover_view = view_hov
                if tgt is None:
                    self.setCursor(
                        Qt.CursorShape.PointingHandCursor
                        if (chip_hov is not None or draft_hov is not None or view_hov is not None)
                        else Qt.CursorShape.ArrowCursor
                    )
                self.update()
            rect = self._current_rect()
            hov = (e.position().x() > rect.right() - 44 and e.position().y() < rect.top() + 50)
            if hov != self._hover_tuck:
                self._hover_tuck = hov
                self.update()

    def _check_post_resize_leave(self):
        if time.monotonic() < getattr(self, "_resize_guard_until", 0.0):
            QTimer.singleShot(80, self._check_post_resize_leave)
            return
        if self._hovered and not self.underMouse():
            self._handle_mouse_left()

    def leaveEvent(self, _):
        # X11 fires synthetic LeaveNotify when _resize_for_canvas expands 116x34 -> 640x440 under a stationary cursor
        if time.monotonic() < getattr(self, "_resize_guard_until", 0.0):
            QTimer.singleShot(250, self._check_post_resize_leave)
            return
        self._handle_mouse_left()

    def _handle_mouse_left(self):
        self._hovered = False
        self._pressed = False
        self._cursor_pos = QPointF(-1.0, -1.0)
        self._peek_timer.stop()
        if self.anim.interval() != 16:
            self.anim.setInterval(16)
        if self._peek_mode:
            self._peek_leave_timer.start(3000)
        if self._pill_view == "news":
            self._measure_target_size()
            self.update()
        if self._hover_stop is not None:
            self._hover_stop = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        if self._hover_tuck:
            self._hover_tuck = False
            self.update()
        if self._hover_chip is not None or self._hover_draft_id is not None or self._hover_view is not None:
            self._hover_chip = None
            self._hover_draft_id = None
            self._hover_view = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        if not self.tucked and not self._peek_mode and not self._running_tasks and not self._show_drawer and self.state not in ACTIVE and not self._pinned_view and not self._cmd_bar_open and not (self._timer_info and self._pill_view == "timer"):
            delay = 12000 if self._draft_offer else ((config.AUTO_TUCK_AFTER_SEC or 3) * 1000 if config.AUTO_TUCK_AFTER_SEC else 0)
            if delay:
                self.tuck_timer.start(delay)

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        self._pressed = False
        if self._peek_mode:
            self._peek_mode = False
            self._peek_leave_timer.stop()
            self._view_t0 = time.monotonic()
            self._measure_target_size()
            if self.anim.interval() != 16:
                self.anim.setInterval(16)
            self.update()
            return
        if self.tucked:
            self._peek_timer.stop()
            self.tuck_timer.stop()
            self.set_tucked(False)
            return
        tgt = self._stop_target(e.position())
        if tgt == "all":
            self.stop_all_requested.emit()
            return
        if tgt is not None:
            self.stop_task_requested.emit(int(tgt))
            return
        if self._hit_timer_cancel is not None and self._hit_timer_cancel.adjusted(-2, -2, 2, 2).contains(e.position()):
            if self._timer_info is not None:
                self.cancel_timer_requested.emit(int(self._timer_info["id"]))
            return
        if self._hit_timer_pause is not None and self._hit_timer_pause.adjusted(-2, -2, 2, 2).contains(e.position()):
            if self._timer_info is not None:
                self.pause_timer_requested.emit(int(self._timer_info["id"]), not self._timer_info.get("paused"))
            return
        if self._hit_pin_btn is not None and self._hit_pin_btn.adjusted(-2, -2, 2, 2).contains(e.position()):
            self.toggle_pin_view()
            return
        if self._hit_cmd_btn is not None and self._hit_cmd_btn.adjusted(-2, -2, 2, 2).contains(e.position()):
            self.toggle_command_bar()
            return
        if self._hit_hub_btn is not None and self._hit_hub_btn.adjusted(-2, -2, 2, 2).contains(e.position()):
            self.hub_requested.emit()
            return
        for mr, mkey in self._media_btns:
            if mr.adjusted(-2, -2, 2, 2).contains(e.position()):
                self.media_action.emit(mkey)
                return
        for fr, fkey, payload in self._focus_btns:
            if fr.adjusted(-2, -2, 2, 2).contains(e.position()):
                if fkey == "join" and isinstance(payload, str):
                    self.meeting_join_requested.emit(payload)
                elif fkey == "join_rec" and isinstance(payload, str):
                    self.meeting_join_requested.emit(payload)
                    self.meeting_action.emit("start")
                elif isinstance(payload, tuple):
                    self.focus_timer_requested.emit(int(payload[0]), str(payload[1]))
                return
        if self._hit_more_views is not None and self._hit_more_views.adjusted(-2, -2, 2, 2).contains(e.position()):
            self._open_widgets_menu(self.mapToGlobal(e.position().toPoint()))
            return
        for sr, swk, sak, payload in self._smart_btns:
            if sr.adjusted(-1, -1, 1, 1).contains(e.position()):
                if swk == "shelf" and (sak == "send_all" or sak.startswith("send_")):
                    items_arg = payload if isinstance(payload, list) else ([payload] if isinstance(payload, dict) else [])
                    anchor = self.mapToGlobal(QPoint(int(sr.left()), int(sr.bottom()) + 6))
                    self._open_shelf_send_menu(anchor, items_arg)
                    return
                self.widget_action.emit(swk, sak, payload)
                return
        for vr, vkey in self._vitals_btns:
            if vr.adjusted(-2, -2, 2, 2).contains(e.position()):
                # straight to the Hub's System Performance page. (This used to send the spoken
                # command "open work", which matched the Upwork app.)
                self.inbox_action.emit("hub", "storage")
                return
        for rr, rkey in self._rec_btns:
            if rr.contains(e.position()):
                self.meeting_action.emit(rkey)
                return
        for rr, rkey in self._memo_btns:
            if rr.contains(e.position()):
                self.memo_action.emit(rkey)
                return
        if self._hit_memo_btn is not None and self._hit_memo_btn.adjusted(-2, -2, 2, 2).contains(e.position()):
            self.memo_action.emit("start")
            return
        if self._hit_dnd_btn is not None and self._hit_dnd_btn.adjusted(-2, -2, 2, 2).contains(e.position()):
            self._toggle_focus_mode()
            return
        for ir, ikey, payload in self._inbox_btns:
            if ir.contains(e.position()):
                if ikey == "hub" or not payload:      # chat messages have no link: show them in the Hub
                    self.inbox_action.emit("hub", payload if ikey == "hub" else
                                           ("news" if ikey.startswith("n:") else None))
                else:
                    self.inbox_action.emit("open", payload)
                return
        for vr, vkey in self._hit_view_btns:
            if vr.adjusted(-2, -2, 2, 2).contains(e.position()):
                self._switch_view(vkey)
                return
        if self._notif_offer and self._notif_btns:
            for br, key, _lbl in self._notif_btns:
                if br.adjusted(-2, -2, 2, 2).contains(e.position()):
                    info = self._notif_offer
                    self._notif_offer = self._pop_notice()
                    if key != "dismiss":
                        self.notif_quick_action.emit(key, info)
                    if key in ("open_source", "open_link", "dismiss") and self._notif_offer is None and not self._pinned_view:
                        self.set_tucked(True)
                    else:
                        self._measure_target_size()
                        self.update()
                    return
        if self._draft_offer and self._draft_btns:
            for br, key, _lbl in self._draft_btns:
                if br.adjusted(-2, -2, 2, 2).contains(e.position()):
                    acted = self._draft_offer
                    self._hover_chip = None
                    self.setCursor(Qt.CursorShape.ArrowCursor)
                    self.tuck_timer.stop()
                    if key == "regen":
                        # Keep in queue while regenerating a fresher draft
                        self.state = "thinking"
                        self.text = f"Regenerating draft for {acted.get('recipient', 'sender')}…"
                        self.draft_action.emit("regen", acted)
                        self._measure_target_size()
                        self.update()
                        return
                    self._draft_queue = [d for d in self._draft_queue if d.get("id") != acted.get("id")]
                    self._draft_offer = None
                    self.draft_action.emit(key, acted)
                    if self._draft_queue:
                        self._select_draft(self._draft_queue[-1], expand=False)
                    elif key == "dismiss":
                        self.set_tucked(True)
                    self._measure_target_size()
                    self.update()
                    return
        if self._show_drawer and self._hit_draft_rows:
            for rr, item in self._hit_draft_rows:
                if rr.contains(e.position()):
                    self._select_draft(item, expand=False)
                    return
        if self._clip_offer and self._clip_btns:
            for br, key, _lbl in self._clip_btns:
                if br.adjusted(-2, -2, 2, 2).contains(e.position()):
                    self._clip_offer = ""
                    if key == "dismiss":
                        self.set_tucked(True)
                    else:
                        self.tuck_timer.stop()
                        self.clipboard_action.emit(key)
                    self._measure_target_size()
                    self.update()
                    return
        if self._reply_btns:
            for br, key, _lbl in self._reply_btns:
                if br.adjusted(-2, -2, 2, 2).contains(e.position()):
                    if key == "copy_reply" and self.text:
                        QApplication.clipboard().setText(self.text)
                        self.setToolTip("Copied reply to clipboard")
                    elif key == "replay_reply" and self.text:
                        self.reply_replay_requested.emit(self.text)
                    self.update()
                    return
        if self._hit_orb is not None and self._hit_orb.contains(e.position()) and self._pill_view == "assistant":
            self.orb_tapped.emit()
            return
        rect = self._current_rect()
        if e.position().x() > rect.right() - 44 and e.position().y() < rect.top() + 50:
            self.tuck_timer.stop()
            self.set_tucked(True)
        elif self._recent_tasks or self._draft_queue:
            self._show_drawer = not self._show_drawer
            if self._show_drawer:
                self.tuck_timer.stop()
            self._measure_target_size()
            self.update()

    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        dx = e.angleDelta().x()
        if self._peek_mode:
            if dy < 0:
                self._peek_mode = False
                self._measure_target_size()
                self.update()
            return
        if self.tucked:
            if dy < 0:
                self.tuck_timer.stop()
                self.set_tucked(False)
            return
        rect = self._current_rect()
        in_dock = e.position().y() >= rect.bottom() - ds.DOCK_H - 6
        if not in_dock and abs(dy) >= abs(dx) and dy != 0:
            step = 1 if dy > 0 else -1
            if self._pill_view == "timer" and self._timer_info is not None:
                self.timer_adjust_requested.emit(int(self._timer_info["id"]), step * 60)
                return
            if self._pill_view == "media":
                self.media_action.emit("vol_up" if step > 0 else "vol_down")
                return
            if self._pill_view == "assistant" and len(self.text) > 120:
                self._scroll_y = max(0.0, min(180.0, self._scroll_y - step * 24.0))
                self.update()
                return
        views = [k for k, _ in self._available_views()]
        if len(views) <= 1:
            return
        delta = dx if abs(dx) > abs(dy) else dy
        if delta == 0:
            return
        now = time.monotonic()
        if now - self._wheel_last > 0.6 or (delta > 0) != (self._wheel_acc > 0):
            self._wheel_acc = 0.0                 # a fresh gesture, or a change of direction
        self._wheel_last = now
        self._wheel_acc += delta
        if abs(self._wheel_acc) < 300:           # 2.5 wheel notches (or a firm swipe) per view
            return
        if now - getattr(self, "_wheel_switched", 0.0) < 0.25:
            return
        self._wheel_switched = now
        self._wheel_acc = 0.0
        cur = self._pill_view if self._pill_view in views else "assistant"
        step = -1 if delta > 0 else 1
        nxt = views[(views.index(cur) + step) % len(views)]
        self._switch_view(nxt)

    def contextMenuEvent(self, e):
        m = _menu(self)

        def item(menu, ico, label, cb, color=_MENU_INK):
            a = QAction(QIcon(_icon_pix(ico, color, 16)), label, menu)
            a.triggered.connect(cb)
            menu.addAction(a)
            return a

        item(m, "overview", "Open Delilah Hub", self.hub_requested.emit)
        m_sw = _menu(m)
        m_sw.setTitle("Smart widgets")
        m_sw.setIcon(QIcon(_icon_pix("widgets", _MENU_INK, 16)))
        self._populate_widgets_menu(m_sw)
        m.addMenu(m_sw)
        p_pos = e.globalPos()
        item(m, "settings", "Customize pill widgets…", lambda: self._open_widgets_menu(p_pos, start_edit=True))
        m.addSeparator()
        item(m, "keyboard", "Type a command", lambda: self.toggle_command_bar(True))
        item(m, "mic" if self.paused else "mic_off", "Resume listening" if self.paused else "Pause listening",
             self._toggle_pause)
        m.addSeparator()
        item(m, "pin_off" if self._pinned_view else "pin", "Unpin view" if self._pinned_view else "Pin this view",
             self.toggle_pin_view)
        item(m, "expand" if self.tucked else "tuck", "Expand" if self.tucked else "Tuck away",
             lambda: self.set_tucked(not self.tucked))
        item(m, "mic", "Record a voice memo", lambda: self.memo_action.emit("start"))
        item(m, "broom", "Clear finished tasks", self.clear_tasks_requested.emit)
        m.addSeparator()
        m_av = _menu(m)
        m_av.setTitle("Avatar")
        m_av.setIcon(QIcon(_icon_pix("avatar", _MENU_INK, 16)))
        cur_av = getattr(config, "AVATAR_MODE", "both")
        blank = QPixmap(16, 16)
        blank.fill(Qt.GlobalColor.transparent)
        for key, lbl in (("both", "Floating + pill"), ("floating", "Floating head only"),
                         ("pill", "Inside pill only"), ("orb", "Classic orb only")):
            on = cur_av == key
            a = QAction(QIcon(_icon_pix("check", ui_kit.C["accent"], 16) if on else blank), lbl, m_av)
            if on:
                f = a.font()
                f.setBold(True)
                a.setFont(f)
            a.triggered.connect(lambda _=False, k=key: self.avatar_mode_changed.emit(k))
            m_av.addAction(a)
        m.addMenu(m_av)
        m.addSeparator()
        item(m, "power", "Quit Delilah", self.quit_requested.emit, color=_MENU_DANGER)
        m.exec(e.globalPos())

    def _toggle_pause(self):
        self.paused = not self.paused
        self.pause_toggled.emit(self.paused)

    def _widget_entries(self) -> list[tuple[str, str, str]]:
        """(key, title, live status) for every widget the pill can show right now."""
        ri, pw = self._reader_info, self._power_info
        info = {
            "assistant": ("Delilah Voice", "Talk & answers"),
            "focus": ("Meetings", None),
            "predict": ("Smart Routine", self._predict_info.get("context", "Ready")),
            "clip": ("Clipboard", f"{self._clip_ring.get('count', 0)} saved"),
            "shelf": ("Drop Shelf", f"{self._shelf_info.get('count', 0)} stashed"),
            "reader": ("Reader", f"{ri.get('pct', 0)}% read" if ri.get("has_book") else "Books & docs"),
            "lens": ("Screen Lens", "Snap & read text"),
            "money": ("Money Pulse", f"{self._money_info.get('today_str', '₦0')} today"),
            "power": ("Battery", f"{pw.get('percent', 100)}%" + (" · charging" if pw.get("plugged") else ""))
            if pw.get("has_battery") else ("Power Guard", "Plugged in"),
            "sound": ("Soundscape", "Playing" if self._sound_info.get("playing") else "Off"),
            "vitals": ("System", f"{int(round((self._vitals_info or {}).get('cpu', 0)))}% CPU"),
            "media": ("Now Playing", None), "timer": ("Timer", None), "inbox": ("Inbox", None),
            "tasks": ("Tasks", None), "news": ("News", None),
            "meeting": ("Meeting", None), "memo": ("Voice Memo", None), "builder": ("Builder", None),
        }
        out, seen = [], set()
        for vkey, vlbl in self._available_views():
            if vkey in seen:
                continue
            seen.add(vkey)
            title, status = info.get(vkey, (vlbl, ""))
            if status is None:                              # live label from the pill (song, countdown, count…)
                status = vlbl.strip()
                if status.lower().startswith(title.lower()):    # "Inbox 4" -> "4 new"
                    rest = status[len(title):].strip()
                    status = f"{rest} new" if rest.isdigit() else rest
            out.append((vkey, title, status))
        return out

    def _widget_grid(self, on_done=None, start_edit: bool = False,
                     on_resize=None, on_enter_edit=None) -> QWidget:
        """The widget picker as a tidy 3-column grid with explicit geometry (never collapses inside popups)."""
        box = QWidget()
        box.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        v = QVBoxLayout(box)
        v.setContentsMargins(8, 8, 8, 8)
        v.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.setContentsMargins(4, 2, 2, 2)
        hdr.setSpacing(6)
        head = QLabel("Widgets")
        head.setStyleSheet(
            "color: rgba(230,230,238,165); font-size: 11.5px; font-weight: 600; "
            "background: transparent; border: none;"
        )
        hdr.addWidget(head, 1)

        btn_css_ghost = (
            "QPushButton { background: rgba(255,255,255,14); color: rgba(230,230,238,215); "
            "border: 1px solid rgba(255,255,255,24); border-radius: 9px; font-size: 10.5px; "
            "font-weight: 600; padding: 3px 10px; min-height: 22px; }"
            "QPushButton:hover { background: rgba(255,255,255,28); color: #ffffff; }"
        )
        btn_css_active = (
            "QPushButton { background: rgba(56,189,248,42); color: #38bdf8; "
            "border: 1px solid rgba(56,189,248,135); border-radius: 9px; font-size: 10.5px; "
            "font-weight: 700; padding: 3px 10px; min-height: 22px; }"
            "QPushButton:hover { background: rgba(56,189,248,68); color: #ffffff; }"
        )
        show_all_btn = QPushButton("Show all")
        show_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        show_all_btn.setStyleSheet(btn_css_ghost)
        hdr.addWidget(show_all_btn)

        edit_btn = QPushButton("Customize")
        edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        hdr.addWidget(edit_btn)
        v.addLayout(hdr)

        g = QGridLayout()
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(6)
        g.setVerticalSpacing(6)
        v.addLayout(g)

        state = {"edit": bool(start_edit)}

        def pick(k: str):
            self._switch_view(k)
            if on_done:
                on_done()

        def toggle_widget(k: str):
            hidden_now = ds.hidden_pill_widgets()
            ds.set_pill_widget_hidden(k, k not in hidden_now)
            self._sync_hidden_views()
            if on_enter_edit is not None and not state["edit"]:
                if on_done:
                    on_done()
                return
            rebuild()

        def restore_all():
            ds.reset_pill_widgets()
            self._sync_hidden_views()
            rebuild()

        def toggle_edit():
            if on_enter_edit is not None:
                on_enter_edit()
                return
            state["edit"] = not state["edit"]
            rebuild()

        def rebuild():
            while g.count():
                it = g.takeAt(0)
                w_old = it.widget() if it else None
                if w_old is not None:
                    w_old.hide()
                    w_old.setParent(None)
                    w_old.deleteLater()
            hidden = ds.hidden_pill_widgets()
            is_edit = state["edit"]
            show_all_btn.setVisible(bool(hidden) and is_edit)
            edit_btn.setText("Done" if is_edit else "Customize")
            edit_btn.setStyleSheet(btn_css_active if is_edit else btn_css_ghost)
            if is_edit:
                n_on = len(ds.PILL_WIDGETS) - len(hidden & ds.PILL_WIDGET_KEYS)
                head.setText(f"Select pill widgets ({n_on}/{len(ds.PILL_WIDGETS)} shown)")
                catalog = [("assistant", "Delilah Voice", "Always on")] + list(ds.PILL_WIDGETS)
                count = len(catalog)
                for i, (k, title, desc) in enumerate(catalog):
                    locked = k in ds.PILL_LOCKED_WIDGETS
                    tile = _WidgetTile(
                        k, title, desc, False, pick,
                        edit_mode=True, enabled=(k not in hidden), locked=locked,
                        on_toggle=toggle_widget,
                    )
                    g.addWidget(tile, i // 3, i % 3)
            else:
                head.setText(f"Widgets · {len(hidden)} hidden" if hidden else "Widgets")
                entries = self._widget_entries()
                count = len(entries)
                for i, (k, title, status) in enumerate(entries):
                    locked = k in ds.PILL_LOCKED_WIDGETS
                    tile = _WidgetTile(
                        k, title, status, k == self._pill_view, pick,
                        edit_mode=False, enabled=True, locked=locked,
                        on_toggle=toggle_widget,
                    )
                    g.addWidget(tile, i // 3, i % 3)

            cols = 3 if count >= 3 else max(1, count)
            rows = max(1, (count + 2) // 3)
            grid_w = cols * _WidgetTile.W + max(0, cols - 1) * 6
            grid_h = rows * _WidgetTile.H + max(0, rows - 1) * 6
            box_w = max(340, grid_w + 16)
            box_h = 30 + 8 + grid_h + 16
            box.setFixedSize(box_w, box_h)
            if on_resize is not None:
                on_resize(box_w, box_h)

        show_all_btn.clicked.connect(restore_all)
        edit_btn.clicked.connect(toggle_edit)
        rebuild()
        return box

    def _populate_widgets_menu(self, menu: QMenu, start_edit: bool = False):
        def close_all():
            w = QApplication.activePopupWidget()
            while w is not None:
                w.close()
                nxt = QApplication.activePopupWidget()
                w = None if nxt is w else nxt

        def open_customize():
            pos = menu.pos()
            close_all()
            QTimer.singleShot(0, lambda: self._open_widgets_menu(pos, start_edit=True))

        wa = QWidgetAction(menu)
        wa.setDefaultWidget(self._widget_grid(close_all, start_edit=start_edit, on_enter_edit=open_customize))
        menu.addAction(wa)

    def _open_widgets_menu(self, global_pos, start_edit: bool = False):
        """Open a dedicated frameless dark-glass popup for picking or customizing pill widgets."""
        prev = getattr(self, "_widgets_popup", None)
        if prev is not None:
            try:
                prev.close()
            except Exception:
                pass
        pop = QFrame(self, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint)
        pop.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        pop.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        pop.setStyleSheet(
            "QToolTip { background: #000000; color: #e6e6ee; border: 1px solid rgba(255,255,255,40); "
            "border-radius: 6px; padding: 4px 8px; font-size: 11px; }"
        )
        outer = QVBoxLayout(pop)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame(pop)
        card.setObjectName("widgets_card")
        card.setStyleSheet(
            "QFrame#widgets_card { background: rgba(0, 0, 0, 254); "
            "border: 1px solid rgba(255,255,255,26); border-radius: 14px; }"
        )
        cv = QVBoxLayout(card)
        cv.setContentsMargins(6, 6, 6, 6)
        outer.addWidget(card)

        def on_resize(bw: int, bh: int):
            w, h = bw + 14, bh + 14
            card.setFixedSize(w, h)
            pop.setFixedSize(w, h)
            pop.move(self._below_pill(pop.size(), global_pos))

        grid_w = self._widget_grid(on_done=pop.close, start_edit=start_edit, on_resize=on_resize)
        cv.addWidget(grid_w)
        on_resize(grid_w.width(), grid_w.height())
        self._widgets_popup = pop
        self.tuck_timer.stop()
        pop.show()
        pop.raise_()

    def _below_pill(self, size, fallback):
        """Where a popup of this size sits centred under the pill (above it if there's no room below)."""
        try:
            r = self._current_rect()
            top_left = self.mapToGlobal(QPointF(r.center().x(), r.bottom()).toPoint())
            above = self.mapToGlobal(QPointF(r.center().x(), r.top()).toPoint())
            scr = (QApplication.screenAt(top_left) or self.screen()).availableGeometry()
            x = top_left.x() - size.width() // 2
            y = top_left.y() + 8
            if y + size.height() > scr.bottom():
                y = above.y() - 8 - size.height()
            x = max(scr.left() + 8, min(x, scr.right() - 8 - size.width()))
            y = max(scr.top() + 8, y)
            return QPoint(x, y)
        except Exception:
            return fallback

    # ---- Top-edge Drag & Drop (Drop Shelf) -----------------------------------
    def _open_shelf_send_menu(self, global_pos: QPoint, items: list[dict]):
        """Dark-glass popup menu on the Drop Shelf to send file(s) or text to a phone or other device."""
        if not items:
            return
        self.tuck_timer.stop()
        import device_share
        targets = device_share.list_targets()
        m = _menu(self)
        m.setMinimumWidth(268)

        title_lbl = items[0].get("name", "item") if len(items) == 1 else f"{len(items)} stashed items"
        hdr = QAction(f"Send {title_lbl[:32]}", m)
        hdr.setEnabled(False)
        m.addAction(hdr)
        m.addSeparator()

        last_sec = None
        for tgt in targets:
            sec = tgt.get("section", "direct")
            if last_sec is not None and sec != last_sec:
                m.addSeparator()
            last_sec = sec
            ico_name = tgt.get("icon", "phone")
            act = QAction(QIcon(_icon_pix(ico_name, _MENU_INK, 16)), tgt["label"], m)
            tid = tgt["id"]
            act.triggered.connect(
                lambda _=False, t=tid, its=list(items): self.widget_action.emit(
                    "shelf", "send_target", {"target_id": t, "items": its}
                )
            )
            m.addAction(act)

        m.addSeparator()
        manage = QAction(QIcon(_icon_pix("settings", _MENU_INK, 16)), "Pair or manage devices in Hub…", m)
        manage.triggered.connect(lambda: self.widget_action.emit("shelf", "open_devices", None))
        m.addAction(manage)
        m.exec(global_pos)

    def _classify_drag(self, md) -> str:
        if md and md.hasUrls():
            for u in md.urls():
                lf = (u.toLocalFile() or "").lower()
                if lf.endswith((".pdf", ".epub", ".txt", ".md", ".docx")):
                    return "book"
                if lf.endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp")):
                    return "image"
            return "file"
        return "text"

    def _zone_for_x(self, x: float) -> str:
        rect = self._current_rect()
        x0, right = rect.left() + ds.PAD_X, rect.right() - ds.PAD_X
        w = max(1.0, right - x0)
        frac = (x - x0) / w
        if frac < 0.33:
            return "shelf"
        if self._drag_kind == "file":
            return "send_device" if frac < 0.66 else "summarize"
        if frac < 0.66:
            return "reader" if self._drag_kind in ("book", "text") else "summarize"
        return "vision" if self._drag_kind == "image" else "read_aloud"

    def dragEnterEvent(self, e):
        md = e.mimeData()
        if md and (md.hasUrls() or md.hasText()) and not self._widget_hidden("shelf"):
            e.acceptProposedAction()
            self._peek_mode = False
            self._drag_kind = self._classify_drag(md)
            self._drag_zone = self._zone_for_x(e.position().x())
            self._shelf_drag_over = True
            self.tuck_timer.stop()
            if self.tucked:
                self.set_tucked(False, auto=True)
            self._pill_view = "shelf"
            self._measure_target_size()
            self.update()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        if self._shelf_drag_over:
            z = self._zone_for_x(e.position().x())
            if z != self._drag_zone:
                self._drag_zone = z
                self.update()
            e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self._shelf_drag_over = False
        self._measure_target_size()
        self.update()
        super().dragLeaveEvent(e)

    def dropEvent(self, e):
        self._shelf_drag_over = False
        zone = self._zone_for_x(e.position().x())
        md = e.mimeData()
        items: list[dict] = []
        if md:
            if md.hasUrls():
                for u in md.urls():
                    lf = u.toLocalFile()
                    if lf:
                        items.append({"kind": "path", "value": lf})
                    elif u.toString():
                        items.append({"kind": "text", "value": u.toString()})
            elif md.hasText() and md.text().strip():
                items.append({"kind": "text", "value": md.text().strip()})
        if items:
            e.acceptProposedAction()
            self._pill_view = "shelf"
            self.shelf_dropped.emit(items)
            self.shelf_zone_dropped.emit(items, zone)
        self._measure_target_size()
        self.update()
