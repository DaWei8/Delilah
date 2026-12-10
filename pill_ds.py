"""Delilah "Nocturne" design system for the floating pill.

One place for the brand: type scale, spacing, colours, motion, and the drawing primitives every
pill view uses, so all views look like one product.

Brand signatures
- Ink glass: a deep blue-black surface with grain, smooth "squircle" corners (not plain arcs).
- Voiceprint: faint contour lines that ripple out from Delilah's orb, like a sound wave seen from
  above; they breathe while she listens or talks.
- Halo: a comet of light that travels round the rim while she's busy (instead of a full ring).
- Numerals: large, light, tabular digits that roll like an odometer when they change.

Spacing is on a 4 px grid. Type sizes are in pixels so the pill looks the same on every screen.
"""
from __future__ import annotations

import math
import time
from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (QBrush, QColor, QConicalGradient, QFont, QFontDatabase, QFontMetricsF,
                         QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient)

# ---------------------------------------------------------------------------------------- tokens
SP = {"xxs": 2, "xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 20, "xxl": 24}
PAD_X, PAD_Y = 16.0, 14.0             # shell padding
R_SHELL, R_CARD, R_CTRL = 13.0, 14.0, 10.0
CTRL_H = 32.0                         # buttons / icon buttons
DOCK_H = 40.0                         # the view switcher strip at the bottom (incl. 10px bottom margin)

INK = {                               # text on the dark glass
    "1": QColor(246, 248, 252),       # primary
    "2": QColor(246, 248, 252, 190),  # secondary
    "3": QColor(246, 248, 252, 128),  # tertiary / captions
    "4": QColor(246, 248, 252, 70),   # disabled / hairlines on text
}
SURFACE = {
    "base": QColor(10, 1, 28),
    "raised": QColor(255, 255, 255, 14),
    "raised_hover": QColor(255, 255, 255, 26),
    "hairline": QColor(255, 255, 255, 22),
    "track": QColor(255, 255, 255, 30),
}
DANGER = QColor(242, 99, 126)
WARN = QColor(251, 191, 36)
GOOD = QColor(52, 211, 153)

# --------------------------------------------------------------------------------------- type
_FAMILY = None


def family() -> str:
    """Outfit (the Hub's brand face), registered on first use; Inter if it's missing."""
    global _FAMILY
    if _FAMILY is None:
        _FAMILY = "Inter"
        d = Path(__file__).resolve().parent / "assets" / "fonts"
        fams = set()
        for f in sorted(d.glob("Outfit-*.ttf")):
            fid = QFontDatabase.addApplicationFont(str(f))
            if fid >= 0:
                fams.update(QFontDatabase.applicationFontFamilies(fid))
        if "Outfit" in fams or "Outfit" in QFontDatabase.families():
            _FAMILY = "Outfit"
    return _FAMILY


_TYPE = {   # role: (px, weight, letter-spacing %, caps)
    "eyebrow": (10.5, QFont.Weight.DemiBold, 108, True),
    "caption": (11.5, QFont.Weight.Normal, 100, False),
    "label": (12.5, QFont.Weight.Medium, 100, False),
    "body": (14.0, QFont.Weight.Medium, 100, False),
    "title": (15.5, QFont.Weight.DemiBold, 99, False),
    "numeral": (40.0, QFont.Weight.Light, 100, False),
    "numeral_sm": (24.0, QFont.Weight.Normal, 100, False),
}
_FONT_CACHE: dict[str, QFont] = {}


def font(role: str) -> QFont:
    f = _FONT_CACHE.get(role)
    if f is None:
        px, w, ls, _caps = _TYPE[role]
        f = QFont(family())
        f.setPixelSize(int(round(px)))
        f.setWeight(w)
        f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, ls)
        f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        _FONT_CACHE[role] = f
    return f


def text(p: QPainter, r: QRectF, s: str, role: str = "body", color: QColor | None = None,
         align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elide: bool = True) -> float:
    """Draw one line of text in a type role; returns the width used."""
    f = font(role)
    if _TYPE[role][3]:
        s = s.upper()
    p.setFont(f)
    p.setPen(color or INK["1"])
    fm = QFontMetricsF(f)
    if elide:
        s = fm.elidedText(s, Qt.TextElideMode.ElideRight, r.width())
    p.drawText(r, int(align), s)
    return fm.horizontalAdvance(s)


def text_w(s: str, role: str) -> float:
    if _TYPE[role][3]:
        s = s.upper()
    return QFontMetricsF(font(role)).horizontalAdvance(s)


# ------------------------------------------------------------------------------------- motion
class Spring:
    """Critically-damped-ish spring: natural, interruptible motion for sizes and positions."""
    __slots__ = ("x", "v", "target", "k", "c")

    def __init__(self, x: float = 0.0, stiffness: float = 260.0, damping: float = 26.0):
        self.x = self.target = float(x)
        self.v = 0.0
        self.k, self.c = stiffness, damping

    def step(self, dt: float) -> bool:
        """Advance; returns True while still moving."""
        dt = min(dt, 1 / 20)
        for _ in range(2):                         # two half steps: stable at 30 fps
            h = dt / 2
            a = self.k * (self.target - self.x) - self.c * self.v
            self.v += a * h
            self.x += self.v * h
        if abs(self.target - self.x) < 0.15 and abs(self.v) < 2.0:
            self.x, self.v = self.target, 0.0
            return False
        return True

    def snap(self, x: float):
        self.x = self.target = float(x)
        self.v = 0.0


def ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def ease_in_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


# -------------------------------------------------------------------------------------- shapes
def squircle(r: QRectF, radius: float, smooth: float = 0.6) -> QPainterPath:
    """Rounded rect with continuous ("squircle") corners: the curve starts earlier and eases in,
    so corners look soft rather than stamped. smooth 0 = plain arc, ~0.6 = iOS-like."""
    rad = min(radius, r.width() / 2, r.height() / 2)
    ext = min(rad * (1 + smooth), r.width() / 2, r.height() / 2)
    k = 0.5523 * (1 - 0.35 * smooth)
    x0, y0, x1, y1 = r.left(), r.top(), r.right(), r.bottom()
    path = QPainterPath()
    path.moveTo(x0 + ext, y0)
    path.lineTo(x1 - ext, y0)
    path.cubicTo(x1 - ext + ext * (1 - k * 0.6), y0, x1, y0 + ext - ext * (1 - k * 0.6), x1, y0 + ext)
    path.lineTo(x1, y1 - ext)
    path.cubicTo(x1, y1 - ext + ext * (1 - k * 0.6), x1 - ext + ext * (1 - k * 0.6), y1, x1 - ext, y1)
    path.lineTo(x0 + ext, y1)
    path.cubicTo(x0 + ext - ext * (1 - k * 0.6), y1, x0, y1 - ext + ext * (1 - k * 0.6), x0, y1 - ext)
    path.lineTo(x0, y0 + ext)
    path.cubicTo(x0, y0 + ext - ext * (1 - k * 0.6), x0 + ext - ext * (1 - k * 0.6), y0, x0 + ext, y0)
    path.closeSubpath()
    return path


def rounded(r: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(r, radius, radius)
    return path


# -------------------------------------------------------------------------------- brand surfaces
_VOICEPRINT: dict = {}


def voiceprint(w: int, h: int, accent: QColor, origin: QPointF, phase: float, energy: float) -> QPixmap:
    """Delilah's signature texture: faint wavy contour rings spreading from the orb. Cached by
    size/colour; 'phase' and 'energy' animate it (rings drift outwards and wobble with her voice)."""
    step = int(phase * 6) % 24 if energy > 0.01 else 0
    key = (w, h, accent.rgb(), int(origin.x()), int(origin.y()), step, round(energy, 1))
    pm = _VOICEPRINT.get(key)
    if pm is not None:
        return pm
    if len(_VOICEPRINT) > 64:
        _VOICEPRINT.clear()
    pm = QPixmap(max(1, w), max(1, h))
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    reach = math.hypot(max(origin.x(), w - origin.x()), max(origin.y(), h - origin.y()))
    gap = 11.0
    drift = (step / 24.0) * gap
    n = int(reach / gap) + 2
    for i in range(1, n):
        base_r = i * gap + drift
        fade = max(0.0, 1.0 - base_r / reach)
        a = int(11 * fade ** 1.4)
        if a <= 1:
            continue
        c = QColor(accent)
        c.setAlpha(a)
        p.setPen(QPen(c, 0.8))
        path = QPainterPath()
        segs = 72
        amp = 1.2 + energy * 3.0 * fade
        for s in range(segs + 1):
            t = s / segs * 2 * math.pi
            rr = base_r + amp * math.sin(t * 5 + i * 0.9 + step * 0.26)
            pt = QPointF(origin.x() + rr * math.cos(t), origin.y() + rr * math.sin(t) * 0.82)
            path.moveTo(pt) if s == 0 else path.lineTo(pt)
        p.drawPath(path)
    p.end()
    _VOICEPRINT[key] = pm
    return pm


def halo(p: QPainter, path: QPainterPath, rect: QRectF, colors: tuple[QColor, QColor, QColor],
         phase: float, strength: float):
    """The busy indicator: a bright comet that travels round the rim, with a soft tail."""
    if strength <= 0.01:
        return
    ang = -math.degrees(phase * 1.15) % 360
    g = QConicalGradient(rect.center(), ang)
    c1, c2, c3 = (QColor(c) for c in colors)
    head = QColor(c1).lighter(135)
    head.setAlpha(int(255 * strength))
    c2.setAlpha(int(150 * strength))
    c3.setAlpha(int(60 * strength))
    clear = QColor(c1)
    clear.setAlpha(int(22 * strength))
    g.setColorAt(0.00, head)
    g.setColorAt(0.06, c2)
    g.setColorAt(0.22, c3)
    g.setColorAt(0.45, clear)
    g.setColorAt(0.94, clear)
    g.setColorAt(1.00, head)
    p.setPen(QPen(QBrush(g), 1.6))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)


# ----------------------------------------------------------------------------------- controls
def icon_button(p: QPainter, r: QRectF, draw_icon, hover: bool = False, kind: str = "ghost",
                accent: QColor | None = None):
    """Round button. kind: ghost (no fill until hover), soft (tinted), primary (solid light),
    danger (red on hover only - destructive actions stay quiet until you mean it)."""
    if kind == "primary":
        bg = QColor(255, 255, 255, 245 if hover else 230)
        fg = QColor(12, 14, 22)
    elif kind == "soft":
        a = QColor(accent or INK["1"])
        a.setAlpha(70 if hover else 42)
        bg, fg = a, INK["1"]
    elif kind == "danger":
        bg = QColor(DANGER.red(), DANGER.green(), DANGER.blue(), 210) if hover else SURFACE["raised"]
        fg = INK["1"] if hover else INK["2"]
    else:
        bg = SURFACE["raised_hover"] if hover else QColor(0, 0, 0, 0)
        fg = INK["1"] if hover else INK["2"]
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(bg)
    p.drawEllipse(r)
    draw_icon(p, r, fg)


def pill_button(p: QPainter, r: QRectF, label: str, hover: bool = False, kind: str = "soft",
                accent: QColor | None = None, draw_icon=None):
    if kind == "primary":
        bg = QColor(255, 255, 255, 245 if hover else 228)
        fg = QColor(12, 14, 22)
    elif kind == "danger":
        bg = QColor(DANGER.red(), DANGER.green(), DANGER.blue(), 220 if hover else 160)
        fg = INK["1"]
    elif kind == "accent":
        a = QColor(accent or INK["1"])
        a.setAlpha(235 if hover else 205)
        bg, fg = a, QColor(8, 10, 16)
    else:
        bg = SURFACE["raised_hover"] if hover else SURFACE["raised"]
        fg = INK["1"]
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(bg)
    p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
    f = font("label")
    fm = QFontMetricsF(f)
    tw = fm.horizontalAdvance(label)
    iw = 14.0 if draw_icon else 0.0
    gap = 6.0 if draw_icon else 0.0
    x = r.center().x() - (tw + iw + gap) / 2
    if draw_icon:
        draw_icon(p, QRectF(x, r.center().y() - 7, 14, 14), fg)
    p.setFont(f)
    p.setPen(fg)
    p.drawText(QRectF(x + iw + gap, r.top(), tw + 2, r.height()),
               int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), label)


def progress_ring(p: QPainter, c: QPointF, radius: float, frac: float, accent: QColor,
                  width: float = 3.5, track: QColor | None = None, glow: float = 0.0):
    r = QRectF(c.x() - radius, c.y() - radius, radius * 2, radius * 2)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(track or SURFACE["track"], width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawEllipse(r)
    frac = max(0.0, min(1.0, frac))
    if frac <= 0.001:
        return
    if glow > 0:
        gc = QColor(accent)
        gc.setAlpha(int(70 * glow))
        p.setPen(QPen(gc, width + 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(r, 90 * 16, -int(frac * 360 * 16))
    g = QConicalGradient(c, 90)
    hi = QColor(accent).lighter(130)
    g.setColorAt(0.0, hi)
    g.setColorAt(1.0 - frac * 0.999, accent)
    g.setColorAt(1.0, hi)
    p.setPen(QPen(QBrush(accent), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawArc(r, 90 * 16, -int(frac * 360 * 16))


def scrubber(p: QPainter, r: QRectF, frac: float, accent: QColor, hover: bool = False):
    """Thin progress track that thickens and shows a knob on hover."""
    h = 5.0 if hover else 3.0
    y = r.center().y() - h / 2
    track = QRectF(r.left(), y, r.width(), h)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(SURFACE["track"])
    p.drawRoundedRect(track, h / 2, h / 2)
    frac = max(0.0, min(1.0, frac))
    fill = QRectF(r.left(), y, max(h, r.width() * frac), h)
    g = QLinearGradient(fill.topLeft(), fill.topRight())
    g.setColorAt(0, QColor(accent).lighter(115))
    g.setColorAt(1, QColor(255, 255, 255, 235))
    p.setBrush(QBrush(g))
    p.drawRoundedRect(fill, h / 2, h / 2)
    if hover:
        p.setBrush(QColor(255, 255, 255))
        p.drawEllipse(QPointF(fill.right(), track.center().y()), 6, 6)


def eyebrow(p: QPainter, x: float, y: float, w: float, label: str, dot: QColor | None = None,
            pulse: float = 0.0) -> float:
    """Small caps section label, optionally led by a status dot. Returns the right edge."""
    if dot is not None:
        c = QColor(dot)
        if pulse:
            halo_c = QColor(dot)
            halo_c.setAlpha(int(90 * pulse))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo_c)
            p.drawEllipse(QPointF(x + 3, y + 7), 3 + 3 * pulse, 3 + 3 * pulse)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawEllipse(QPointF(x + 3, y + 7), 3, 3)
        x += 12
    used = text(p, QRectF(x, y, w, 14), label, "eyebrow", INK["3"])
    return x + used


def marquee(p: QPainter, r: QRectF, s: str, role: str, color: QColor, t: float, run: bool = True):
    """Text that scrolls gently when it doesn't fit (pausing at the start), fading at the edges."""
    f = font(role)
    fm = QFontMetricsF(f)
    tw = fm.horizontalAdvance(s)
    p.setFont(f)
    if tw <= r.width() or not run:
        text(p, r, s, role, color)
        return
    gap = 40.0
    cycle = (tw + gap) / 28.0 + 2.5            # 28 px/s, 2.5 s rest at the start
    k = t % cycle
    off = 0.0 if k < 2.5 else (k - 2.5) * 28.0
    p.save()
    p.setClipRect(r)
    p.setPen(color)
    for dx in (0.0, tw + gap):
        p.drawText(QRectF(r.left() - off + dx, r.top(), tw + 4, r.height()),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), s)
    p.restore()


def rolling_digits(p: QPainter, r: QRectF, cur: str, prev: str, prog: float, role: str,
                   color: QColor, align_center: bool = True):
    """Odometer numerals: each changed character rolls up into place. Fixed-width cells keep the
    number from jittering as digits change."""
    f = font(role)
    fm = QFontMetricsF(f)
    cell = max(fm.horizontalAdvance(d) for d in "0123456789") * 0.98
    colon_w = fm.horizontalAdvance(":") + 2
    widths = [colon_w if ch == ":" else cell for ch in cur]
    total = sum(widths)
    x = r.center().x() - total / 2 if align_center else r.left()
    prev = prev.rjust(len(cur)) if len(prev) != len(cur) else prev
    p.setFont(f)
    p.save()
    p.setClipRect(QRectF(r.left() - 4, r.top(), r.width() + 8, r.height()))
    e = ease_out_cubic(prog)
    for i, ch in enumerate(cur):
        w = widths[i]
        cr = QRectF(x, r.top(), w, r.height())
        old = prev[i] if i < len(prev) else ch
        if ch != old and prog < 1.0 and ch != ":":
            dy = r.height() * 0.55
            c_old = QColor(color)
            c_old.setAlphaF(color.alphaF() * (1 - e))
            p.setPen(c_old)
            p.drawText(cr.translated(0, -dy * e), int(Qt.AlignmentFlag.AlignCenter), old)
            c_new = QColor(color)
            c_new.setAlphaF(color.alphaF() * e)
            p.setPen(c_new)
            p.drawText(cr.translated(0, dy * (1 - e)), int(Qt.AlignmentFlag.AlignCenter), ch)
        else:
            p.setPen(color)
            p.drawText(cr.translated(0, -2 if ch == ":" else 0), int(Qt.AlignmentFlag.AlignCenter), ch)
        x += w
    p.restore()


def art_tile(p: QPainter, r: QRectF, pix: QPixmap | None, seed: str, radius: float = 12.0,
             draw_glyph=None):
    """Album art with soft corners; without art, a generated gradient tile unique to the title."""
    path = rounded(r, radius)
    p.save()
    p.setClipPath(path)
    if pix is not None and not pix.isNull():
        p.drawPixmap(r, pix, QRectF(pix.rect()))
    else:
        a, b = seed_colors(seed)
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0, a)
        g.setColorAt(1, b)
        p.fillRect(r, g)
        sheen = QRadialGradient(QPointF(r.left() + r.width() * 0.3, r.top() + r.height() * 0.25), r.width() * 0.8)
        sheen.setColorAt(0, QColor(255, 255, 255, 70))
        sheen.setColorAt(1, QColor(255, 255, 255, 0))
        p.fillRect(r, sheen)
        if draw_glyph:
            draw_glyph(p, r.adjusted(r.width() * 0.3, r.height() * 0.3, -r.width() * 0.3, -r.height() * 0.3),
                       QColor(255, 255, 255, 220))
    p.restore()
    p.setPen(QPen(QColor(255, 255, 255, 30), 1))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)


def seed_colors(seed: str) -> tuple[QColor, QColor]:
    """Two harmonious colours picked from a string, for artwork placeholders."""
    h = 0
    for ch in seed or "delilah":
        h = (h * 131 + ord(ch)) % 360
    a = QColor.fromHsl(h, 150, 120)
    b = QColor.fromHsl((h + 48) % 360, 170, 70)
    return a, b


def dominant_color(pix: QPixmap | None, seed: str = "") -> QColor:
    """The most vivid average colour of the artwork (for the ambient glow behind it)."""
    if pix is None or pix.isNull():
        return seed_colors(seed)[0]
    img = pix.toImage().scaled(12, 12)
    best, best_s = QColor(120, 140, 200), -1.0
    acc = [0, 0, 0, 0]
    for y in range(img.height()):
        for x in range(img.width()):
            c = img.pixelColor(x, y)
            s = c.hsvSaturationF() * c.valueF()
            acc[0] += c.red() * s
            acc[1] += c.green() * s
            acc[2] += c.blue() * s
            acc[3] += s
            if s > best_s:
                best_s, best = s, c
    if acc[3] > 0.5:
        return QColor(int(acc[0] / acc[3]), int(acc[1] / acc[3]), int(acc[2] / acc[3]))
    return best


def now() -> float:
    return time.monotonic()


# ---------------------------------------------------------------------- customizable pill widgets
PILL_LOCKED_WIDGETS = frozenset({"assistant"})

# (key, title, description) for every widget a user can add to or hide from the pill
PILL_WIDGETS: list[tuple[str, str, str]] = [
    ("media", "Now Playing", "Music & video playback controls when media is active"),
    ("focus", "Meetings", "Upcoming calendar calls & quick focus timer"),
    ("vitals", "System", "Live CPU & memory monitor"),
    ("predict", "Smart Routine", "Context predictor & one-tap actions for your active app"),
    ("clip", "Clipboard", "Recent copied items & instant AI actions"),
    ("shelf", "Drop Shelf", "Drag-and-drop file & text stash on the pill"),
    ("reader", "Reader", "Read books & documents aloud with progress"),
    ("lens", "Screen Lens", "Snap a screen region to read or copy text"),
    ("money", "Money Pulse", "Today's spending tracker"),
    ("power", "Battery", "Battery level & charging guard"),
    ("sound", "Soundscape", "Ambient focus audio controls"),
    ("inbox", "Inbox", "Important & urgent unread emails"),
    ("news", "News", "Daily news briefing cards"),
    ("tasks", "Tasks", "Running & recent background tasks"),
    ("timer", "Timer", "Live countdown timer on the pill"),
    ("memo", "Voice Memo", "Quick voice memo recorder"),
    ("meeting", "Meeting Notes", "Live meeting recording & caption status"),
    ("drafts", "Drafts", "Pending message reply drafts"),
]

PILL_WIDGET_KEYS = frozenset(k for k, _, _ in PILL_WIDGETS)


def hidden_pill_widgets() -> set[str]:
    """Return the set of widget keys currently hidden from the pill."""
    try:
        import store
        raw = store.get_setting("pill_hidden_widgets", "") or ""
    except Exception:
        return set()
    return {
        k.strip()
        for k in raw.split(",")
        if k.strip() and k.strip() not in PILL_LOCKED_WIDGETS
    }


def set_pill_widget_hidden(key: str, hidden: bool) -> set[str]:
    """Hide or restore a widget on the pill and return the updated hidden set."""
    key = (key or "").strip()
    cur = hidden_pill_widgets()
    if not key or key in PILL_LOCKED_WIDGETS:
        return cur
    if hidden:
        cur.add(key)
    else:
        cur.discard(key)
    try:
        import store
        store.set_setting("pill_hidden_widgets", ",".join(sorted(cur)))
    except Exception:
        pass
    return cur


def reset_pill_widgets() -> set[str]:
    """Restore all hidden widgets back onto the pill."""
    try:
        import store
        store.set_setting("pill_hidden_widgets", "")
    except Exception:
        pass
    return set()
